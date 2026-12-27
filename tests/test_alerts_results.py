"""Alert topic and alarm wiring, runtime pins, the run-end monitoring trigger, alert emails and results scoring.

Everything is offline: S3, Step Functions, SNS and CFBD are fakes, and nothing is deployed.
"""

import copy
import csv
from datetime import date, datetime, timedelta, timezone
import fnmatch
import io
import json
from pathlib import Path
import re
import unittest
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

from src.evaluation.metrics import evaluate_probabilities
from src.ingestion.cfbd import GamesResponse
from src.pipeline import alert_notice, cloud_monitoring, cloud_results, results
from src.pipeline.cloud_ingestion import CloudS3Store, capture_run
from src.pipeline.monitor_contract import POLICY
from src.pipeline.run_contract import ContractError, digest, encode
from tests.test_cloud_ingestion import AtomicS3
from tests.test_dataset import game

ROOT = Path(__file__).resolve().parents[1]
V118 = 'arn:aws:lambda:us-east-1::runtime:eaebdc1115476ede1dce9876df554dcaaae527c20c43bd19bfeaa754e9eafb4d'
PIN = {'UpdateRuntimeOn': 'Manual', 'RuntimeVersionArn': V118}
TOPIC = {'Ref': 'AlertTopicArn'}
B = results.BASELINE_HOME_PROBABILITY
BUCKET, PREFIX = 'fictional-course-bucket', 'project'


def template(name):
    return json.loads((ROOT/'infra'/name).read_text())


def statements(role):
    return [s for p in role['Properties']['Policies'] for s in p['PolicyDocument']['Statement']]


def utc(text):
    return datetime.fromisoformat(text.replace('Z', '+00:00'))


class TemplateTests(unittest.TestCase):
    def test_topic_has_required_email_parameter_and_no_kms_key(self):
        t = template('cloud-alerts.yaml')
        email = t['Parameters']['AlertEmail']
        self.assertNotIn('Default', email)
        self.assertIs(email['NoEcho'], True)
        r = t['Resources']
        self.assertEqual({n: v['Type'] for n, v in r.items()},
                         {'AlertTopic': 'AWS::SNS::Topic', 'AlertEmailSubscription': 'AWS::SNS::Subscription',
                          'AlertTopicPolicy': 'AWS::SNS::TopicPolicy'})
        self.assertEqual(r['AlertTopic']['Properties']['TopicName'], 'fbs-pipeline-alerts')
        self.assertNotIn('KmsMasterKeyId', r['AlertTopic']['Properties'])
        sub = r['AlertEmailSubscription']['Properties']
        self.assertEqual((sub['Protocol'], sub['Endpoint'], sub['TopicArn']), ('email', {'Ref': 'AlertEmail'}, {'Ref': 'AlertTopic'}))
        self.assertRegex('reviewer@example.org', r'\A' + email['AllowedPattern'] + r'\Z')
        self.assertNotRegex('not-an-address', r'\A' + email['AllowedPattern'] + r'\Z')

    def test_topic_policy_allows_publish_only_from_account_alarms_and_two_roles(self):
        policy = template('cloud-alerts.yaml')['Resources']['AlertTopicPolicy']['Properties']['PolicyDocument']
        alarms, roles = policy['Statement']
        for s in (alarms, roles):
            self.assertEqual((s['Effect'], s['Action'], s['Resource']), ('Allow', 'sns:Publish', {'Ref': 'AlertTopic'}))
        self.assertEqual(alarms['Principal'], {'Service': 'cloudwatch.amazonaws.com'})
        self.assertEqual(alarms['Condition']['StringEquals'], {'aws:SourceAccount': {'Ref': 'AWS::AccountId'}})
        self.assertEqual(alarms['Condition']['ArnLike']['aws:SourceArn']['Fn::Sub'],
                         'arn:${AWS::Partition}:cloudwatch:${AWS::Region}:${AWS::AccountId}:alarm:fbs-*')
        self.assertEqual(roles['Principal'], {'AWS': {'Fn::Sub': 'arn:${AWS::Partition}:iam::${AWS::AccountId}:root'}})
        allowed = [a['Fn::Sub'].rsplit('/', 1)[1] for a in roles['Condition']['ArnEquals']['aws:PrincipalArn']]
        self.assertEqual(allowed, ['fbs-pipeline-monitoring-execution', 'fbs-results-execution'])
        self.assertEqual(set(roles['Condition']), {'ArnEquals'})
        # The two named roles exist in their stacks and have exactly one publish grant, on the topic parameter.
        monitoring, results_stack = template('cloud-monitoring.yaml')['Resources'], template('cloud-results.yaml')['Resources']
        self.assertEqual(monitoring['MonitorRole']['Properties']['RoleName'], allowed[0])
        self.assertEqual(results_stack['ResultsRole']['Properties']['RoleName'], allowed[1])
        for role in (monitoring['MonitorRole'], results_stack['ResultsRole']):
            sns = [s for s in statements(role) if any(a.startswith('sns:') for a in s['Action'])]
            self.assertEqual(sns, [{'Effect': 'Allow', 'Action': ['sns:Publish'], 'Resource': TOPIC}])
        for name in ('ReviewRole',):
            self.assertFalse(any(a.startswith('sns:') for s in statements(monitoring[name]) for a in s['Action']))

    def test_all_five_existing_alarms_and_the_results_alarm_email_the_topic(self):
        found = {}
        for name in ('cloud-monitoring.yaml', 'cloud-weekly-planner.yaml', 'cloud-results.yaml'):
            t = template(name)
            self.assertEqual(t['Parameters']['AlertTopicArn']['AllowedPattern'],
                             'arn:aws[a-z-]*:sns:[a-z0-9-]+:[0-9]{12}:fbs-pipeline-alerts')
            for resource in t['Resources'].values():
                if resource['Type'] == 'AWS::CloudWatch::Alarm':
                    p = resource['Properties']
                    found[p['AlarmName']] = name
                    self.assertIs(p['ActionsEnabled'], True)
                    self.assertEqual((p['AlarmActions'], p['OKActions'], p['InsufficientDataActions']), ([TOPIC], [TOPIC], []))
                    self.assertTrue(p['AlarmName'].startswith('fbs-'))  # matches the topic policy's alarm:fbs-* condition
        self.assertEqual(found, {'fbs-weekly-execution-failures': 'cloud-monitoring.yaml',
                                 'fbs-weekly-execution-timeouts': 'cloud-monitoring.yaml',
                                 'fbs-monitoring-errors': 'cloud-monitoring.yaml',
                                 'fbs-monitoring-review-errors': 'cloud-monitoring.yaml',
                                 'fbs-weekly-planner-errors': 'cloud-weekly-planner.yaml',
                                 'fbs-results-errors': 'cloud-results.yaml'})
        # No other stack owns an alarm, so the weekly worker's stack is unchanged by this wiring.
        for name in ('cloud-weekly.yaml', 'cloud-ingestion.yaml', 'cloud-modeling.yaml', 'cloud-preparation.yaml', 'cloud-stakeholder.yaml'):
            self.assertFalse(any(r['Type'] == 'AWS::CloudWatch::Alarm' for r in template(name)['Resources'].values()))

    def test_monitoring_and_results_functions_are_pinned_to_v118(self):
        functions = {('cloud-monitoring.yaml', 'Monitor'), ('cloud-monitoring.yaml', 'Review'), ('cloud-results.yaml', 'Results')}
        for name, resource in functions:
            props = template(name)['Resources'][resource]['Properties']
            self.assertEqual(props['Runtime'], 'python3.14')
            self.assertEqual(props['RuntimeManagementConfig'], PIN)
        self.assertRegex(V118, r'\Aarn:aws:lambda:[a-z0-9-]+::runtime:[0-9a-f]{64}\Z')  # no account number
        from importlib.util import module_from_spec, spec_from_file_location
        spec = spec_from_file_location('monitor_packaging', ROOT/'bin/package_cloud_monitoring.py')
        module = module_from_spec(spec); spec.loader.exec_module(module)
        self.assertEqual(module.RUNTIME_PIN, PIN)
        broken = template('cloud-results.yaml')
        broken['Resources']['Results']['Properties']['RuntimeManagementConfig'] = {'UpdateRuntimeOn': 'FunctionUpdate'}
        with patch.object(module.Path, 'read_text', side_effect=lambda *a, **k: json.dumps(broken)):
            with self.assertRaises(AssertionError):
                module.validate_template()

    def test_packager_refuses_a_changed_results_schedule(self):
        from importlib.util import module_from_spec, spec_from_file_location
        spec = spec_from_file_location('monitor_packaging', ROOT/'bin/package_cloud_monitoring.py')
        module = module_from_spec(spec); spec.loader.exec_module(module)
        module.validate_template()
        original = module.Path.read_text
        changes = {'ScheduleExpression': ['cron(0 8 * * ? *)', 'cron(37 12 * * MON *)'],
                   'ScheduleExpressionTimezone': ['UTC'],
                   'StartDate': ['2026-12-18T05:00:00Z', '2026-12-18T05:00:00.000Z', '2026-12-22T05:00:00.000Z'],
                   'EndDate': ['2027-01-26T05:00:00.000Z', '2027-01-27T05:00:00Z'],
                   'FlexibleTimeWindow': [{'Mode': 'FLEXIBLE', 'MaximumWindowInMinutes': 5}]}
        for key, values in changes.items():
            for value in values:
                broken = template('cloud-results.yaml')
                broken['Resources']['ResultsSchedule']['Properties'][key] = value
                def read(path, *a, **k):
                    return json.dumps(broken) if path.name == 'cloud-results.yaml' else original(path, *a, **k)
                with self.subTest(key=key, value=value), patch.object(module.Path, 'read_text', autospec=True, side_effect=read):
                    with self.assertRaisesRegex(AssertionError, 'Results schedule'):
                        module.validate_template()

    def test_run_end_rule_targets_monitoring_for_every_terminal_status(self):
        t = template('cloud-monitoring.yaml')
        self.assertEqual(t['Parameters']['RunEndRuleState'], {'Type': 'String', 'AllowedValues': ['DISABLED', 'ENABLED'],
            'Default': 'DISABLED', 'Description': t['Parameters']['RunEndRuleState']['Description']})
        r = t['Resources']
        rule = r['RunEndRule']['Properties']
        self.assertEqual(rule['Name'], 'fbs-monitoring-after-run')
        self.assertEqual(rule['EventPattern'], {'source': ['aws.states'], 'detail-type': ['Step Functions Execution Status Change'],
            'detail': {'stateMachineArn': [{'Ref': 'WeeklyStateMachineArn'}], 'status': ['SUCCEEDED', 'FAILED', 'TIMED_OUT', 'ABORTED']}})
        self.assertEqual(rule['Targets'], [{'Id': 'Monitor', 'Arn': {'Fn::GetAtt': ['Monitor', 'Arn']},
                                            'RetryPolicy': {'MaximumRetryAttempts': 0, 'MaximumEventAgeInSeconds': 60}}])
        permission = r['RunEndPermission']['Properties']
        self.assertEqual((permission['Principal'], permission['SourceArn']), ('events.amazonaws.com', {'Fn::GetAtt': ['RunEndRule', 'Arn']}))
        self.assertNotIn('FailureRule', r)
        env = r['Monitor']['Properties']['Environment']['Variables']
        self.assertEqual(env['ALERT_TOPIC_ARN'], TOPIC)
        notice = [s for s in statements(r['MonitorRole']) if 's3:PutObject' in s['Action']]
        for s in notice:  # the Allow and the no-overwrite Deny both cover notice markers
            self.assertIn({'Fn::Sub': 'arn:${AWS::Partition}:s3:::${ProjectBucket}/${ProjectPrefix}/monitoring/alerts/*/notice.json'}, s['Resource'])

    def test_results_schedule_fires_daily_at_1237_new_york_from_dec_22_through_jan_26_and_is_disabled(self):
        # Moved from 08:00 on 2026-12-21: on-the-hour morning CFBD fetches took 13-30 s, afternoon ones ~0.5 s.
        # No StartDate (Scheduler refuses one more than 5 minutes in the past on update) and no missed-time
        # firing, so after the December 21 update, made after that day's 12:37, the first firing is Dec 22.
        t = template('cloud-results.yaml')
        self.assertEqual(t['Parameters']['ResultsScheduleState']['Default'], 'DISABLED')
        props = t['Resources']['ResultsSchedule']['Properties']
        self.assertEqual((props['Name'], props['State'], props['ScheduleExpression'], props['ScheduleExpressionTimezone']),
                         ('fbs-results-daily', {'Ref': 'ResultsScheduleState'}, 'cron(37 12 * * ? *)', 'America/New_York'))
        self.assertNotIn('StartDate', props)
        zone = ZoneInfo(props['ScheduleExpressionTimezone'])
        start, end = utc('2026-12-21T17:37:01Z'), utc(props['EndDate'])
        firings, day = [], start.astimezone(zone).date()
        while (local := datetime(day.year, day.month, day.day, 12, 37, tzinfo=zone)) < end:
            if local >= start:
                firings.append(local)
            day += timedelta(days=1)
        self.assertEqual(firings[0], datetime(2026, 12, 22, 12, 37, tzinfo=zone))
        self.assertEqual((firings[0].date(), firings[-1].date(), len(firings)), (date(2026, 12, 22), date(2027, 1, 26), 36))
        self.assertTrue(all(f.astimezone(timezone.utc).strftime('%H:%M') == '17:37' for f in firings))  # EST all the way
        # The last firing is Tuesday Jan 26, the day after the Jan 25 championship, and its date is LAST_DATE.
        self.assertEqual((firings[-1].date(), firings[-1].weekday()), (cloud_results.LAST_DATE, 1))
        # With the 900 s timeout, every run ends before the 13:07 Monday/Thursday planner firing.
        timeout = timedelta(seconds=t['Resources']['Results']['Properties']['Timeout'])
        self.assertTrue(all((f + timeout).time() < datetime(2026, 1, 1, 13, 7).time() for f in firings))
        target = props['Target']
        self.assertEqual(json.loads(target['Input']), {'scheduled_time': '<aws.scheduler.scheduled-time>',
            'schedule_arn': '<aws.scheduler.schedule-arn>', 'execution_id': '<aws.scheduler.execution-id>',
            'attempt': '<aws.scheduler.attempt-number>'})
        self.assertEqual(t['Resources']['ResultsAsync']['Properties']['MaximumRetryAttempts'], 0)

    def test_results_role_writes_only_results_and_alert_records_and_invokes_only_ingestion(self):
        role = template('cloud-results.yaml')['Resources']['ResultsRole']
        allows = [s for s in statements(role) if s['Effect'] == 'Allow']
        actions = {a for s in allows for a in s['Action']}
        self.assertEqual(actions, {'s3:GetBucketPublicAccessBlock', 's3:GetObject', 's3:ListBucket', 's3:PutObject',
                                   'lambda:InvokeFunction', 'sns:Publish', 'logs:CreateLogStream', 'logs:PutLogEvents'})
        invoke, = [s for s in allows if s['Action'] == ['lambda:InvokeFunction']]
        self.assertEqual(invoke['Resource'], {'Ref': 'IngestionFunctionArn'})
        writes, = [s for s in allows if s['Action'] == ['s3:PutObject']]
        deny, = [s for s in statements(role) if s['Effect'] == 'Deny']
        self.assertEqual(deny['Resource'], writes['Resource'])
        self.assertEqual(deny['Condition'], {'StringNotEquals': {'s3:if-none-match': '*'}})
        paths = [w['Fn::Sub'].split('${ProjectPrefix}/')[1] for w in writes['Resource']]
        self.assertEqual(paths, ['results/*', 'monitoring/alerts/*/alert.json', 'monitoring/alerts/*/notice.json'])

    def test_templates_and_new_sources_carry_no_email_or_account_data(self):
        email = re.compile(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}')
        account = re.compile(r'(?<![0-9A-Za-z])[0-9]{12}(?![0-9A-Za-z])')
        files = [*sorted((ROOT/'infra').glob('*.yaml')), ROOT/'docs/weekly-cloud-runbook.md',
                 *(ROOT/'src/pipeline'/f for f in ('alert_notice.py', 'results.py', 'cloud_results.py', 'cloud_monitoring.py'))]
        for path in files:
            text = path.read_text()
            self.assertIsNone(email.search(text), path.name)
            self.assertIsNone(account.search(text), path.name)
            self.assertNotRegex(text, r'arn:aws[a-z-]*:[a-z0-9-]+:[a-z0-9-]*:[0-9]{12}:', path.name)
        for name in ('cloud-alerts.yaml', 'cloud-results.yaml'):
            parameters = json.loads((ROOT/'infra'/name).read_text())['Parameters']
            for key in ('AlertEmail', 'ProjectBucket', 'ProjectPrefix', 'CodeBucket'):
                self.assertNotIn('Default', parameters.get(key, {}), (name, key))


class AlertNoticeTests(unittest.TestCase):
    def setUp(self):
        self.client = AtomicS3()
        self.store = CloudS3Store(self.client, BUCKET, PREFIX)
        self.store._get = lambda key, optional=False: self.client.objects.get(key)
        self.sns = Mock()
        self.reference = {'alert_id': 'c'*64, 'code': 'distribution_change_home_field', 'severity': 'warning'}

    def test_message_is_short_plain_text_with_the_required_fields(self):
        subject, body = alert_notice.message('fbs-sched-2026-p01-20261221', self.reference)
        self.assertEqual(subject, '[fbs-pipeline] warning: distribution_change_home_field')
        for text in ('Run token: fbs-sched-2026-p01-20261221', 'Alert type: distribution_change_home_field',
                     'Severity: warning', 'What to check: ', 'Runbook: docs/weekly-cloud-runbook.md',
                     'Monitoring, alerts and results', 'Nothing was retrained'):
            self.assertIn(text, body)
        self.assertLess(len(body), 800)

    def test_sends_once_and_never_info(self):
        self.assertEqual(alert_notice.notify(self.store, self.sns, 'topic', 'weekly-test-01', self.reference, (BUCKET, PREFIX)), 'sent')
        self.assertEqual(alert_notice.notify(self.store, self.sns, 'topic', 'weekly-test-01', self.reference, (BUCKET, PREFIX)), 'already_sent')
        self.sns.publish.assert_called_once()
        info = dict(self.reference, severity='info', alert_id='d'*64)
        self.assertEqual(alert_notice.notify(self.store, self.sns, 'topic', 'weekly-test-01', info, (BUCKET, PREFIX)), 'not_sent')
        self.sns.publish.assert_called_once()
        message = self.sns.publish.call_args.kwargs['Message']
        self.assertNotIn(BUCKET, message); self.assertNotIn(PREFIX + '/', message)

    def test_refuses_private_values_accounts_arns_and_addresses(self):
        for text in ('see 123456789012', 'arn:aws:sns:x', 'person@example.org', 's3://somewhere', BUCKET):
            with self.assertRaises(ContractError):
                alert_notice.check_private('Run token: x\n' + text, (BUCKET, PREFIX))
        alert_notice.check_private('Run token: fbs-sched-2026-p01-20261221 record ' + 'ab12'*16, (BUCKET, PREFIX))
        with self.assertRaises(ContractError):
            alert_notice.message('Bad Token', self.reference)
        with self.assertRaises(ContractError):
            alert_notice.message('weekly-test-01', dict(self.reference, severity='urgent'))


class MonitoringTriggerTests(unittest.TestCase):
    """after_run on top of the existing synthetic monitoring fixture (model evidence patched, as there)."""
    def setUp(self):
        from tests.test_monitoring import CloudMonitoringTests
        fixture = CloudMonitoringTests(); fixture.setUp(); self.addCleanup(fixture.doCleanups)
        self.fixture, self.store, self.client = fixture, fixture.store, fixture.client
        self.machine = 'arn:aws:states:region:account:stateMachine:fbs-weekly-pipeline'
        self.arn = self.machine.replace(':stateMachine:', ':execution:') + ':weekly-test-01'
        self.states = Mock()
        self.states.get_execution_history.return_value = {'events': []}
        self.sent = []

    def describe(self, status):
        self.states.describe_execution.return_value = {
            'stateMachineArn': self.machine, 'status': status, 'input': json.dumps(self.fixture.fixture.event),
            'stopDate': datetime(2026, 8, 31, 20, 0, tzinfo=timezone.utc)}

    def send(self, run_token, reference):
        self.sent.append((run_token, reference['code'], reference['severity']))
        return 'sent' if reference['severity'] in ('warning', 'critical') else 'not_sent'

    def test_succeeded_run_gets_execution_check_and_report_and_alerts_are_sent(self):
        self.describe('SUCCEEDED')
        result = cloud_monitoring.after_run(self.arn, self.store, self.states, self.machine, self.fixture.event['model_reference'], self.send)
        self.assertEqual((result['state'], result['pipeline_status'], result['report_state']), ('completed', 'SUCCEEDED', 'completed'))
        self.assertEqual(result['run_token'], 'weekly-test-01')
        report_key = next(k for k in self.client.objects if k.endswith('/report.json'))
        report = json.loads(self.client.objects[report_key])
        self.assertEqual(report['request']['run_token'], 'monitor-weekly-test-01')
        self.assertEqual(report['request']['outcome_sources'], [])
        self.assertEqual(report['request']['as_of'], '2026-08-31T20:00:00Z')
        self.assertEqual(report['performance']['state'], 'pending')
        self.assertFalse(report['operational_forecast_approved'])
        self.assertTrue(all(token == 'weekly-test-01' for token, _, _ in self.sent))
        self.assertEqual(len(result['notices']), len(self.sent))

    def test_failed_run_sends_a_critical_alert_and_skips_the_report(self):
        self.describe('FAILED')
        result = cloud_monitoring.after_run(self.arn, self.store, self.states, self.machine, self.fixture.event['model_reference'], self.send)
        self.assertIsNone(result['report_state'])
        self.assertEqual(self.sent, [('weekly-test-01', 'orchestration_failure', 'critical')])
        self.assertFalse(any(k.endswith('/report.json') for k in self.client.objects))

    def test_handler_accepts_only_terminal_events_of_the_weekly_machine_and_emails_once(self):
        env = {'WEEKLY_STATE_MACHINE_ARN': self.machine, 'FBS_S3_BUCKET': BUCKET, 'FBS_S3_PREFIX': PREFIX,
               'APPROVED_MODEL_REFERENCE': json.dumps(self.fixture.event['model_reference']), 'ALERT_TOPIC_ARN': 'topic-under-test'}
        sns = Mock()
        clients = {'s3': self.client, 'stepfunctions': self.states, 'sns': sns}
        self.describe('TIMED_OUT')
        event = {'source': 'aws.states', 'detail-type': 'Step Functions Execution Status Change',
                 'detail': {'stateMachineArn': self.machine, 'executionArn': self.arn, 'status': 'TIMED_OUT'}}
        with patch.dict(cloud_monitoring.os.environ, env), patch.object(cloud_monitoring.boto3, 'client', side_effect=lambda name, **k: clients[name]):
            result = cloud_monitoring.handler(event, None)
            self.assertEqual([n['notice'] for n in result['notices']], ['sent'])
            sns.publish.assert_called_once()
            message = sns.publish.call_args.kwargs
            self.assertEqual(message['TopicArn'], 'topic-under-test')
            self.assertIn('Alert type: orchestration_failure', message['Message'])
            self.assertNotIn(BUCKET, message['Message']); self.assertNotIn(self.arn, message['Message'])
            again = cloud_monitoring.handler(event, None)  # a duplicate delivery sends nothing new
            self.assertEqual([n['notice'] for n in again['notices']], ['already_sent'])
            sns.publish.assert_called_once()
            for bad in (dict(event, detail=dict(event['detail'], status='RUNNING')),
                        dict(event, detail=dict(event['detail'], stateMachineArn=self.machine + '-other'))):
                with self.assertRaises(RuntimeError):
                    cloud_monitoring.handler(bad, None)


HOME, WIN_PCT = 'distribution_change_home_field', 'distribution_change_prior_win_pct_diff'


def drifted(training, scoring):
    """The December 17 shape: both bowl-season features moved past the policy limits."""
    feature = {'reference_n': 2194, 'scoring_n': 36, 'state': 'measured'}
    return {'state': 'measured', 'minimum_rows': 30, 'interpretation': 'Investigation heuristics only.', 'features': {
        'prior_win_pct_diff': dict(feature, kind='numeric', psi=0.34, changed=True, reference_mean=0.02, scoring_mean=-0.05),
        'prior_avg_margin_diff': dict(feature, kind='numeric', psi=0.18, changed=False, reference_mean=1.2, scoring_mean=-2.6),
        'home_field': dict(feature, kind='binary', rate_difference=0.83, changed=True, reference_mean=0.97, scoring_mean=0.14,
                           reference_counts=[75, 2119], scoring_counts=[31, 5])}}


class ReviewedWarningTests(MonitoringTriggerTests):
    """Warnings covered by an approved, unexpired review are recorded and listed but not emailed."""
    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(cloud_monitoring.metrics, 'distributions', side_effect=drifted))
        self.describe('SUCCEEDED')

    def note(self, codes=(HOME, WIN_PCT), expires='2026-09-30T00:00:00Z', severity='warning'):
        return {'schema_version': 1, 'kind': 'reviewed_warning_note', 'covered_codes': list(codes),
                'maximum_severity': severity, 'source_report_sha256': 'ab' * 32, 'alert_ids': [],
                'observed': {}, 'explanation': 'Bowls are mostly neutral-site and pair similar records.',
                'decision': 'Expected. No retraining.', 'investigate_if': 'A performance alert or any new warning appears.',
                'expires_at': expires}

    def close(self, code, note, *, reason='expected_change', simulated=False, steps=3, alert_severity='warning'):
        """Record a genuine alert of code and walk it through the review function; return the last reference."""
        from src.pipeline import cloud_review
        from src.pipeline.monitor_storage import alert
        previous, review_id = None, digest(encode(note))
        evidence = {'reviewed': code, 'note': review_id, 'reason': reason, 'simulated': simulated, 'steps': steps}
        source = alert(self.store, evidence, code, alert_severity, 'Review.', simulated=simulated)
        plan = [('acknowledged', 'investigation_requested'), ('investigating', 'evidence_checked'), ('closed', reason)]
        for sequence, (action, why) in enumerate(plan[:steps], start=1):
            event = {'operation': 'review', 'schema_version': 1, 'transition_token': f'review-{source["alert_id"][:8]}-{sequence:02d}',
                     'alert_id': source['alert_id'], 'alert_sha256': source['sha256'], 'previous_sequence': sequence - 1,
                     'previous_sha256': previous and previous['sha256'], 'action': action, 'reviewer': 'Fictional Reviewer',
                     'timestamp': f'2026-08-31T1{sequence}:00:00Z', 'reason': why,
                     'evidence_hashes': [source['sha256'], review_id], 'simulation': simulated}
            previous = cloud_review.review_run(event, self.store, 'Fictional Reviewer')
            self.assertEqual(previous['state'], 'completed', previous)
        return {'alert_id': source['alert_id'], 'sequence': steps, 'sha256': previous['sha256']}

    def configured(self, note=None, codes=(HOME, WIN_PCT), **close):
        note = note or self.note(codes)
        return json.dumps([{'note': note, 'closing_reviews': [self.close(c, note, **close) for c in codes]}]), digest(encode(note))

    def run_after(self, reviewed):
        self.sent.clear()
        return cloud_monitoring.after_run(self.arn, self.store, self.states, self.machine,
                                          self.fixture.event['model_reference'], self.send, reviewed)

    def report(self):
        return json.loads(self.client.objects[next(k for k in self.client.objects if k.endswith('/report.json'))])

    def emailed(self):
        return {code for _, code, _ in self.sent}

    def test_covered_warnings_are_listed_as_suppressed_with_the_review_id_and_not_emailed(self):
        reviewed, review_id = self.configured()
        result = self.run_after(reviewed)
        notices = {n['code']: n for n in result['notices']}
        for code in (HOME, WIN_PCT):
            self.assertEqual((notices[code]['notice'], notices[code]['review_id']), ('suppressed', review_id))
            self.assertNotIn(code, self.emailed())
        report = self.report()
        listed = {a['code']: a for a in report['alerts']}
        self.assertEqual({listed[c].get('notice') for c in (HOME, WIN_PCT)}, {'suppressed'})
        self.assertEqual({listed[c]['review_id'] for c in (HOME, WIN_PCT)}, {review_id})
        self.assertEqual(report['reviewed_warnings'], [{'review_id': review_id, 'state': 'active',
                         'covered_codes': [HOME, WIN_PCT], 'expires_at': '2026-09-30T00:00:00Z'}])
        # The alert records themselves are unchanged and still reviewable.
        for code in (HOME, WIN_PCT):
            record = json.loads(self.client.objects[listed[code]['key']])
            self.assertEqual((record['code'], record['severity']), (code, 'warning'))
            self.assertNotIn('notice', record)
            self.assertFalse(any(k.endswith(listed[code]['alert_id'] + '/notice.json') for k in self.client.objects))

    def test_without_configuration_every_warning_is_emailed_as_before(self):
        result = self.run_after('[]')
        self.assertTrue({HOME, WIN_PCT} <= self.emailed())
        self.assertFalse(any(n['notice'] == 'suppressed' for n in result['notices']))
        self.assertEqual(self.report()['reviewed_warnings'], [])

    def test_a_code_the_review_does_not_cover_is_still_emailed(self):
        reviewed, review_id = self.configured(codes=(HOME,))
        result = self.run_after(reviewed)
        self.assertIn(WIN_PCT, self.emailed())
        self.assertNotIn(HOME, self.emailed())
        self.assertEqual({n['code']: n['notice'] for n in result['notices']}[WIN_PCT], 'sent')

    def test_a_covered_code_at_a_higher_severity_is_still_emailed(self):
        reviewed, _ = self.configured()
        escalated = {'code': HOME, 'severity': 'critical', 'count': 36}
        original = cloud_monitoring.metrics.quality
        def quality(*args):
            result = original(*args)
            return dict(result, issues=list(result['issues']) + [escalated])
        with patch.object(cloud_monitoring.metrics, 'quality', side_effect=quality):
            result = self.run_after(reviewed)
        self.assertIn((HOME, 'critical'), {(n['code'], n['severity']) for n in result['notices'] if n['notice'] == 'sent'})
        self.assertIn(('weekly-test-01', HOME, 'critical'), self.sent)
        self.assertIn((HOME, 'warning', 'suppressed'), {(n['code'], n['severity'], n['notice']) for n in result['notices']})

    def test_performance_quality_and_results_codes_can_never_be_covered(self):
        for code in ('performance_change_window_0', 'results_performance_change_postseason', 'exclusion_rate',
                     'invalid_probabilities', 'monitoring_processing_failure', 'orchestration_failure'):
            with self.subTest(code=code):
                covered, summary = cloud_monitoring.reviewed_warnings(
                    self.store, json.dumps([{'note': self.note((code,)), 'closing_reviews': []}]), '2026-08-31T20:00:00Z')
                self.assertEqual((covered, summary[0]['state'], summary[0]['reason']), ({}, 'invalid', 'unsupported_codes'))
        covered, summary = cloud_monitoring.reviewed_warnings(
            self.store, json.dumps([{'note': self.note(severity='critical'), 'closing_reviews': []}]), '2026-08-31T20:00:00Z')
        self.assertEqual((covered, summary[0]['reason']), ({}, 'unsupported_severity'))

    def test_quality_and_performance_alerts_in_a_run_are_still_emailed(self):
        reviewed, _ = self.configured()
        extra = [{'code': 'exclusion_rate', 'severity': 'warning', 'count': 9},
                 {'code': 'invalid_probabilities', 'severity': 'critical', 'count': 1}]
        original = cloud_monitoring.metrics.quality
        with patch.object(cloud_monitoring.metrics, 'quality', side_effect=lambda *a: dict(original(*a), issues=list(original(*a)['issues']) + extra)):
            result = self.run_after(reviewed)
        self.assertTrue({'exclusion_rate', 'invalid_probabilities'} <= self.emailed())
        sent = {n['code'] for n in result['notices'] if n['notice'] == 'sent'}
        self.assertTrue({'exclusion_rate', 'invalid_probabilities'} <= sent)

    def test_pipeline_failures_are_still_emailed(self):
        reviewed, _ = self.configured()
        self.describe('FAILED')
        result = self.run_after(reviewed)
        self.assertEqual(self.sent, [('weekly-test-01', 'orchestration_failure', 'critical')])
        self.assertEqual([n['notice'] for n in result['notices']], ['sent'])

    def test_an_expired_review_covers_nothing(self):
        reviewed, review_id = self.configured(note=self.note(expires='2026-08-31T20:00:00Z'))
        self.run_after(reviewed)
        self.assertTrue({HOME, WIN_PCT} <= self.emailed())
        self.assertEqual(self.report()['reviewed_warnings'][0]['state'], 'expired')

    def test_reviews_that_are_not_closed_expected_change_or_genuine_cover_nothing(self):
        for close, reason in (({'steps': 2}, 'review_not_approved'),
                              ({'reason': 'false_positive'}, 'review_not_approved'),
                              ({'reason': 'expected_withholding'}, 'review_not_approved'),
                              ({'reason': 'confirmed_issue'}, 'review_not_approved'),
                              ({'reason': 'followup_needed'}, 'review_not_approved'),
                              ({'simulated': True}, 'review_not_approved')):
            with self.subTest(close=close):
                reviewed, _ = self.configured(note=self.note(), **close)
                covered, summary = cloud_monitoring.reviewed_warnings(self.store, reviewed, '2026-08-31T20:00:00Z')
                self.assertEqual((covered, summary[0]['state'], summary[0]['reason']), ({}, 'invalid', reason))

    def test_a_tampered_hash_a_wrong_code_or_a_bad_configuration_covers_nothing(self):
        reviewed, _ = self.configured()
        entries = json.loads(reviewed)
        tampered = copy.deepcopy(entries); tampered[0]['closing_reviews'][0]['sha256'] = 'cd' * 32
        edited = copy.deepcopy(entries); edited[0]['note']['decision'] = 'Edited after the review.'
        missing = copy.deepcopy(entries); missing[0]['closing_reviews'] = missing[0]['closing_reviews'][:1]
        for value in (tampered, edited, missing):
            covered, summary = cloud_monitoring.reviewed_warnings(self.store, json.dumps(value), '2026-08-31T20:00:00Z')
            self.assertEqual((covered, summary[0]['state']), ({}, 'invalid'))
        # A note that covers only home_field cannot borrow a closing review of a prior_win_pct_diff alert.
        wrong, _ = self.configured(note=self.note((HOME,)), codes=(HOME, WIN_PCT))
        covered, summary = cloud_monitoring.reviewed_warnings(self.store, wrong, '2026-08-31T20:00:00Z')
        self.assertEqual((covered, summary[0]['reason']), ({}, 'reviewed_alert_mismatch'))
        for bad in ('not json', '{}', json.dumps([{'note': {}}])):
            covered, summary = cloud_monitoring.reviewed_warnings(self.store, bad, '2026-08-31T20:00:00Z')
            self.assertEqual((covered, summary[0]['state']), ({}, 'invalid'))
        self.run_after('not json')
        self.assertTrue({HOME, WIN_PCT} <= self.emailed())

    def test_handler_reads_the_reviewed_warnings_parameter(self):
        reviewed, review_id = self.configured()
        env = {'WEEKLY_STATE_MACHINE_ARN': self.machine, 'FBS_S3_BUCKET': BUCKET, 'FBS_S3_PREFIX': PREFIX,
               'APPROVED_MODEL_REFERENCE': json.dumps(self.fixture.event['model_reference']), 'ALERT_TOPIC_ARN': 'topic-under-test',
               'REVIEWED_WARNINGS': reviewed}
        sns = Mock()
        clients = {'s3': self.client, 'stepfunctions': self.states, 'sns': sns}
        event = {'source': 'aws.states', 'detail-type': 'Step Functions Execution Status Change',
                 'detail': {'stateMachineArn': self.machine, 'executionArn': self.arn, 'status': 'SUCCEEDED'}}
        with patch.dict(cloud_monitoring.os.environ, env), patch.object(cloud_monitoring.boto3, 'client', side_effect=lambda name, **k: clients[name]):
            result = cloud_monitoring.handler(event, None)
        notices = {n['code']: n for n in result['notices']}
        self.assertEqual({notices[c]['notice'] for c in (HOME, WIN_PCT)}, {'suppressed'})
        subjects = [c.kwargs['Subject'] for c in sns.publish.call_args_list]
        self.assertFalse(any(HOME in s or WIN_PCT in s for s in subjects))

    def test_template_parameter_defaults_to_no_suppression(self):
        t = template('cloud-monitoring.yaml')
        self.assertEqual(t['Parameters']['ReviewedWarnings']['Default'], '[]')
        self.assertEqual(t['Resources']['Monitor']['Properties']['Environment']['Variables']['REVIEWED_WARNINGS'],
                         {'Ref': 'ReviewedWarnings'})
        self.assertNotIn('REVIEWED_WARNINGS', t['Resources']['Review']['Properties']['Environment']['Variables'])


def forecast(n, kickoff, p, week='14', stored='2026-11-30T17:01:00Z', run='fbs-sched-2026-w14', window='week14'):
    return {'game_id': str(202600 + n), 'season': '2026', 'week': week, 'home_id': str(100 + n), 'away_id': str(200 + n),
            'home_team': f'Home {n}', 'away_team': f'Away {n}', 'cutoff': kickoff, 'home_win_probability': str(p),
            'away_win_probability': str(1 - p), 'stored_at': stored, 'run_token': run, 'window': window}


def outcome(n, kickoff, home, away, week=14, completed=True, observed='2026-12-18T13:01:00Z'):
    return {'game_id': str(202600 + n), 'season': 2026, 'week': week, 'home_id': 100 + n, 'away_id': 200 + n,
            'start_date': kickoff, 'completed': completed, 'home_points': home, 'away_points': away, 'observed_at': observed}


HOLDOUT = {'brier_score': 0.22, 'log_loss': 0.63}
AS_OF = '2026-12-18T13:05:00Z'


class MatchingAndMetricsTests(unittest.TestCase):
    def test_latest_forecast_stored_before_kickoff_is_selected(self):
        early = forecast(1, '2026-12-05T17:00:00Z', .7)
        later = forecast(1, '2026-12-05T17:00:00Z', .6, stored='2026-12-01T09:00:00Z', run='fbs-sched-2026-w14-r2')
        after_kickoff = forecast(1, '2026-12-05T17:00:00Z', .9, stored='2026-12-05T17:00:00Z', run='late-run')
        selected, unscored = results.select([early, later, after_kickoff])
        self.assertEqual(selected['202601']['run_token'], 'fbs-sched-2026-w14-r2')
        self.assertEqual(unscored, [])
        only_late = forecast(2, '2026-12-05T17:00:00Z', .9, stored='2026-12-05T18:00:00Z')
        selected, unscored = results.select([only_late])
        self.assertEqual((selected, [u['reason'] for u in unscored]), ({}, ['forecast_stored_after_kickoff']))

    def test_simultaneous_different_forecasts_are_ambiguous_but_identical_ones_are_not(self):
        a = forecast(1, '2026-12-05T17:00:00Z', .7)
        b = dict(a, run_token='fbs-sched-2026-w14-r2', home_win_probability='0.6', away_win_probability='0.4')
        selected, unscored = results.select([a, b])
        self.assertEqual((selected, [u['reason'] for u in unscored]), ({}, ['ambiguous_simultaneous_forecasts']))
        selected, unscored = results.select([a, dict(a, run_token='fbs-sched-2026-w14-r2')])
        self.assertEqual((list(selected), unscored), (['202601'], []))
        with self.assertRaises(ContractError):
            results.select([a, dict(a)])  # duplicate game inside one run

    def test_week13_rule_join_reasons_in_order(self):
        k = '2026-12-05T17:00:00Z'
        row = forecast(1, k, .7)
        cases = [(None, 'no_final_record'), (outcome(1, k, None, None, completed=False), 'not_final'),
                 (dict(outcome(1, k, 21, 7), away_id=999), 'matchup_mismatch'),
                 (dict(outcome(1, k, 21, 7), week=15), 'matchup_mismatch'),
                 (outcome(1, k, 21, 7, observed=k), 'observed_before_kickoff'),
                 (outcome(1, '2026-12-05T17:08:00Z', 21, 7), 'kickoff_mismatch'),
                 (outcome(1, k, 14, 14), 'tied_score')]
        for record, reason in cases:
            self.assertEqual(results.join(row, record), (None, reason))
        self.assertEqual(results.join(row, outcome(1, k, 21, 7)), (1, None))
        self.assertEqual(results.join(row, outcome(1, '2026-12-05T12:00:00-05:00', 3, 7)), (0, None))  # same instant

    def test_join_matches_the_existing_performance_evaluator(self):
        from src.pipeline.monitoring_metrics import performance
        k = '2026-12-05T17:00:00Z'
        rows = [forecast(n, k, .3 + n / 100) for n in range(1, 41)]
        finals = [outcome(n, k if n % 7 else '2026-12-05T17:08:00Z', 21 if n % 3 else 3, 10, completed=n % 11 != 0) for n in range(1, 41)]
        scored = results.score(rows, {'week14': finals}, AS_OF, HOLDOUT)
        window = {'start': '2026-12-01T00:00:00Z', 'end': '2026-12-08T00:00:00Z'}
        perf = performance([{k2: v for k2, v in r.items() if k2 not in ('stored_at', 'run_token', 'window')} for r in rows],
                           finals, [window], AS_OF, None)
        self.assertEqual(scored['windows']['week14']['matched'], perf['matched'])
        self.assertEqual(perf['mismatched'] + perf['pending'], len(scored['unscored']))
        expected, _ = evaluate_probabilities([g['home_won'] for g in scored['games']], [g['home_win_probability'] for g in scored['games']])
        self.assertEqual({k2: scored['windows']['week14']['model'][k2] for k2 in expected}, expected)

    def test_metrics_per_window_cumulative_and_constant_baseline(self):
        k14, k15, kp = '2026-12-05T17:00:00Z', '2026-12-12T17:00:00Z', '2026-12-17T23:00:00Z'
        rows = [forecast(1, k14, .8), forecast(2, k14, .4), forecast(3, k14, .6),
                forecast(4, k15, .55, week='15', run='fbs-sched-2026-w15', window='week15'),
                forecast(5, kp, .3, week='1', run='fbs-sched-2026-p01-20261217', window='postseason')]
        finals = {'week14': [outcome(1, k14, 30, 10), outcome(2, k14, 30, 10), outcome(3, k14, None, None, completed=False)],
                  'week15': [outcome(4, k15, 3, 17, week=15)], 'postseason': [outcome(5, kp, 7, 24, week=1)]}
        scored = results.score(rows, finals, AS_OF, HOLDOUT)
        w14 = scored['windows']['week14']
        self.assertEqual((w14['forecasts'], w14['matched'], w14['coverage']), (3, 2, 2 / 3))
        self.assertEqual(w14['model']['correct_picks'], 1)
        self.assertAlmostEqual(w14['model']['brier_score'], ((.8 - 1) ** 2 + (.4 - 1) ** 2) / 2)
        self.assertEqual(w14['baseline']['correct_picks'], 2)  # always picks home
        self.assertAlmostEqual(w14['baseline']['brier_score'], (B - 1) ** 2)
        cumulative = scored['cumulative']
        self.assertEqual((cumulative['forecasts'], cumulative['matched'], cumulative['model']['correct_picks']), (5, 4, 2))
        labels, probabilities = [1, 1, 0, 0], [.8, .4, .55, .3]
        expected, _ = evaluate_probabilities(labels, probabilities)
        for name in ('brier_score', 'log_loss', 'accuracy'):
            self.assertAlmostEqual(cumulative['model'][name], expected[name])
        base, _ = evaluate_probabilities(labels, [B] * 4)
        self.assertAlmostEqual(cumulative['baseline']['log_loss'], base['log_loss'])
        game = scored['games'][0]
        self.assertEqual(set(game), {'game_id', 'window', 'matchup', 'kickoff', 'home_win_probability', 'forecast_run_token',
                                     'forecast_stored_at', 'final_score', 'home_won', 'picked_home', 'correct',
                                     'brier_contribution', 'baseline_brier_contribution', 'observed_at'})
        self.assertAlmostEqual(game['brier_contribution'], (.8 - 1) ** 2)
        empty = results.summarize(0, [])
        self.assertEqual((empty['coverage'], empty['model'], empty['baseline']), (None, None, None))

    def test_pending_capture_window_is_unscored_not_joined(self):
        rows = [forecast(5, '2026-12-20T17:00:00Z', .3, week='1', run='fbs-sched-2026-p01-20261217', window='postseason')]
        scored = results.score(rows, {}, AS_OF, HOLDOUT, pending_windows=('postseason',))
        self.assertEqual([u['reason'] for u in scored['unscored']], ['outcome_capture_pending'])
        self.assertEqual(scored['windows']['postseason']['coverage'], 0)

    def test_outcomes_after_as_of_and_conflicting_observations_are_refused(self):
        k = '2026-12-05T17:00:00Z'
        with self.assertRaises(ContractError):
            results.latest_outcomes([outcome(1, k, 21, 7, observed='2026-12-19T00:00:00Z')], AS_OF)
        with self.assertRaises(ContractError):
            results.latest_outcomes([outcome(1, k, 21, 7), outcome(1, k, 7, 21)], AS_OF)

    def summary(self, matched, coverage, brier, loss):
        return {'matched': matched, 'coverage': coverage, 'model': {'brier_score': brier, 'log_loss': loss}}

    def test_performance_alert_uses_the_existing_policy_thresholds(self):
        h = HOLDOUT
        self.assertEqual((POLICY['minimum_labels'], POLICY['minimum_outcome_coverage'], POLICY['brier_increase'],
                          POLICY['log_loss_increase']), (30, 0.8, 0.05, 0.10))
        bad_brier = h['brier_score'] + 0.0501
        self.assertIsNone(results.performance_issue('postseason', self.summary(29, 1.0, bad_brier, h['log_loss']), h))
        self.assertIsNone(results.performance_issue('postseason', self.summary(30, 0.79, bad_brier, h['log_loss']), h))
        issue = results.performance_issue('postseason', self.summary(30, 0.8, bad_brier, h['log_loss']), h)
        self.assertEqual((issue['code'], issue['severity']), ('results_performance_change_postseason', 'warning'))
        self.assertIsNone(results.performance_issue('cumulative', self.summary(40, 1.0, h['brier_score'] + 0.04, h['log_loss'] + 0.09), h))
        self.assertIsNotNone(results.performance_issue('cumulative', self.summary(40, 1.0, h['brier_score'], h['log_loss'] + 0.1001), h))


class ResultsS3(AtomicS3):
    """AtomicS3 plus S3 storage times and the results role's exact list conditions."""
    def __init__(self):
        super().__init__()
        self.stamps, self.now = {}, utc('2026-12-18T13:00:00Z')
        self.patterns = None

    def put_object(self, **kwargs):
        result = super().put_object(**kwargs)
        self.stamps.setdefault(kwargs['Key'], self.now)
        return result

    def list_objects_v2(self, **kwargs):
        with self.lock:
            self.calls.append(('list', kwargs))
            assert kwargs['MaxKeys'] == 1
            if self.patterns is not None and not any(fnmatch.fnmatchcase(kwargs['Prefix'], p) for p in self.patterns):
                from tests.test_s3_storage import error
                raise error('AccessDenied', 403)
            keys = sorted(k for k in self.objects if k.startswith(kwargs['Prefix']))[:1]
            return {'Contents': [{'Key': k, 'LastModified': self.stamps[k]} for k in keys]}


MODEL = {'model_id': 'a'*64, 'training_token_sha256': 'b'*64}


class ResultsJobTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch('requests.sessions.Session.request', side_effect=AssertionError('No HTTP')))
        self.enterContext(patch('botocore.httpsession.URLLib3Session.send', side_effect=AssertionError('No AWS')))
        self.client = ResultsS3()
        self.store = cloud_results.ResultsStore(self.client, BUCKET, PREFIX)
        evaluation = encode({'constant_training_home_win_rate': B, 'model': HOLDOUT})
        receipt = encode({'state': 'completed', 'model_id': MODEL['model_id'], 'artifact_sha256': {'evaluation.json': digest(evaluation)}})
        self.put(f'{PREFIX}/cloud-modeling/models/{MODEL["model_id"]}/evaluation.json', evaluation, '2026-11-01T00:00:00Z')
        self.put(f'{PREFIX}/cloud-modeling/training/{MODEL["training_token_sha256"]}/complete.json', receipt, '2026-11-01T00:00:00Z')
        self.model = dict(MODEL, training_receipt_sha256=digest(receipt))
        self.k14, self.k15 = '2026-12-05T17:00:00Z', '2026-12-12T17:00:00Z'
        self.add_run('fbs-sched-2026-w14', 14, [forecast(1, self.k14, .7), forecast(2, '2026-12-05T20:00:00Z', .45),
                                                forecast(3, self.k14, .6), forecast(4, self.k14, .5),
                                                forecast(6, '2026-11-30T17:00:00Z', .5)],
                     '2026-11-30T17:01:00Z', rejected=[{'game_id': 202607, 'cutoff': self.k14, 'reasons': ['missing_away_history']}])
        self.add_run('fbs-sched-2026-w14-r2', 14, [forecast(1, self.k14, .62, run='fbs-sched-2026-w14-r2')], '2026-11-30T20:01:00Z')
        self.add_run('fbs-sched-2026-w15', 15, [forecast(8, self.k15, .4, week='15', run='fbs-sched-2026-w15', window='week15')],
                     '2026-12-08T12:01:00Z')
        self.add_run('fbs-sched-2026-p01-20261217', 1,
                     [forecast(9, '2026-12-17T23:00:00Z', .66, week='1', run='fbs-sched-2026-p01-20261217', window='postseason'),
                      forecast(10, '2026-12-26T17:00:00Z', .51, week='1', run='fbs-sched-2026-p01-20261217', window='postseason')],
                     '2026-12-17T21:31:00Z', season_type='postseason')
        self.add_run('fbs-sched-2026-p01-20261221', 1,
                     [forecast(10, '2026-12-26T17:00:00Z', .53, week='1', run='fbs-sched-2026-p01-20261221', window='postseason')],
                     '2026-12-21T14:01:00Z', season_type='postseason')
        self.finals = {
            ('regular', 14): [self.final(1, 14, self.k14, 28, 10), self.final(2, 14, '2026-12-05T20:08:00Z', 7, 3),
                              self.final(3, 14, self.k14, None, None, completed=False), self.final(4, 14, self.k14, 17, 17),
                              self.final(6, 14, '2026-11-30T17:00:00Z', 20, 13), self.final(7, 14, self.k14, 3, 0)],
            ('regular', 15): [self.final(8, 15, self.k15, 10, 24)],
            ('postseason', 1): [self.final(9, 1, '2026-12-17T23:00:00Z', 31, 30, season_type='postseason'),
                                self.final(10, 1, '2026-12-26T17:00:00Z', None, None, completed=False, season_type='postseason')]}
        self.fetches, self.fail_postseason, self.sent = [], False, []

    def put(self, key, content, at):
        self.client.objects[key] = content
        self.client.stamps[key] = utc(at)

    def add_run(self, token, week, rows, stored, season_type='regular', rejected=()):
        base = f'{PREFIX}/weekly/runs/{digest(token.encode())}'
        columns = ['game_id', 'season', 'week', 'home_id', 'home_team', 'away_id', 'away_team', 'cutoff',
                   'home_win_probability', 'away_win_probability']
        buffer = io.StringIO(); writer = csv.DictWriter(buffer, columns, extrasaction='ignore', lineterminator='\n')
        writer.writeheader(); writer.writerows(rows)
        predictions, eligibility = buffer.getvalue().encode(), encode({'eligible': len(rows), 'rejected': list(rejected)})
        request = {'run_token': token, 'season': 2026, 'week': week, 'forecast_cutoff': stored, 'model_reference': self.model}
        if season_type == 'postseason':
            request['season_type'] = 'postseason'
        summary = encode({'state': 'withheld', 'workflow_completed': True, 'request': request, 'model_reference': self.model,
                          'artifact_sha256': {base+'/inference/predictions.csv': digest(predictions),
                                              base+'/preparation/eligibility.json': digest(eligibility)}})
        self.put(base+'/inference/predictions.csv', predictions, stored)
        self.put(base+'/preparation/eligibility.json', eligibility, stored)
        self.put(base+'/complete.json', summary, stored)

    def final(self, n, week, kickoff, home, away, completed=True, season_type='regular'):
        return game(2026, n, week=week, seasonType=season_type, startDate=kickoff, completed=completed,
                    homeId=100 + n, awayId=200 + n, homeTeam=f'Home {n}', awayTeam=f'Away {n}', homePoints=home, awayPoints=away,
                    neutralSite=False)

    def fetch(self, season, week, api_key, max_attempts, season_type='regular'):
        self.fetches.append((season_type, week))
        if season_type == 'postseason' and self.fail_postseason:
            raise ConnectionError('synthetic outage')
        params = {'year': season, 'seasonType': season_type, 'classification': 'fbs', 'week': week}
        return GamesResponse(json.dumps(self.finals[(season_type, week)]).encode(), params,
                             self.client.now.isoformat().replace('+00:00', 'Z'), 200)

    def invoke(self, event):
        return capture_run(event, CloudS3Store(self.client, BUCKET, PREFIX), lambda: 'synthetic-key', fetch=self.fetch)

    def send(self, run_token, reference):
        self.sent.append((run_token, reference['code'], reference['severity']))
        return 'sent'

    def run_day(self, day, label=None, clock='2026-12-18T13:05:00Z'):
        return cloud_results.results_run(day, label, self.store, self.invoke, self.model, self.send, clock=lambda: clock)

    def document(self, facts):
        key, = facts['artifact_sha256']
        content = self.client.objects[key]
        self.assertEqual(digest(content), facts['results_sha256'])
        return json.loads(content)

    def test_first_day_captures_scores_and_publishes_one_immutable_object(self):
        facts = self.run_day(date(2026, 12, 18))
        self.assertEqual(facts['state'], 'completed', facts)
        self.assertEqual(sorted(self.fetches), [('postseason', 1), ('regular', 14), ('regular', 15)])
        doc = self.document(facts)
        self.assertEqual(facts['results_token'], 'fbs-results-2026-20261218')
        self.assertEqual(list(facts['artifact_sha256']), [f'{PREFIX}/results/2026/fbs-results-2026-20261218/results.json'])
        unscored = {u['game_id']: u['reason'] for u in doc['unscored']}
        # Ties cannot be scored: normalization quarantines a tied final, so the game has no final record.
        self.assertEqual(unscored, {'202602': 'kickoff_mismatch', '202603': 'not_final', '202604': 'no_final_record',
                                    '202606': 'forecast_stored_after_kickoff', '202610': 'not_final'})
        scored = {g['game_id']: g for g in doc['games']}
        self.assertEqual(set(scored), {'202601', '202608', '202609'})
        self.assertEqual((scored['202601']['forecast_run_token'], scored['202601']['home_win_probability']), ('fbs-sched-2026-w14-r2', .62))
        self.assertEqual(scored['202608']['final_score'], {'away': 24, 'home': 10})
        self.assertEqual(scored['202608']['correct'], True)
        self.assertEqual(scored['202608']['matchup'], {'away_team': 'Away 8', 'home_team': 'Home 8', 'away_id': '208', 'home_id': '108'})
        self.assertEqual([(e['game_id'], e['reasons']) for e in doc['excluded']], [('202607', ['missing_away_history'])])
        self.assertEqual({w: (s['forecasts'], s['matched']) for w, s in doc['windows'].items()},
                         {'week14': (4, 1), 'week15': (1, 1), 'postseason': (2, 1)})
        # Game 7 was excluded and game 6's only forecast came after kickoff: neither has a usable forecast.
        self.assertEqual(doc['windows']['week14']['final_records_without_forecast'], 2)
        self.assertEqual((doc['cumulative']['forecasts'], doc['cumulative']['matched']), (7, 3))
        self.assertEqual({r['run_token'] for r in doc['forecast_runs']},
                         {'fbs-sched-2026-w14', 'fbs-sched-2026-w14-r2', 'fbs-sched-2026-w15', 'fbs-sched-2026-p01-20261217'})
        self.assertEqual(doc['windows']['postseason']['outcome_source']['capture_token'], 'fbs-results-2026-p01-20261218')
        self.assertEqual(doc['windows']['postseason']['outcome_source']['state'], 'completed')
        self.assertEqual((doc['holdout'], doc['baseline_home_probability'], doc['policy']), (HOLDOUT, B, POLICY))
        self.assertFalse(doc['operational_forecast_approved']); self.assertFalse(doc['retraining_authorized'])
        self.assertEqual((doc['issues'], doc['alert_references'], self.sent), ([], [], []))
        text = json.dumps(doc)
        self.assertNotIn(BUCKET, text); self.assertNotIn(PREFIX + '/', text)

    def test_schema_has_every_documented_top_level_field(self):
        doc = self.document(self.run_day(date(2026, 12, 18)))
        self.assertEqual(set(doc), {'schema_version', 'results_token', 'season', 'as_of', 'model_reference', 'holdout',
            'baseline_home_probability', 'policy', 'windows', 'cumulative', 'games', 'unscored', 'excluded',
            'forecast_runs', 'issues', 'alert_references', 'operational_forecast_approved', 'retraining_authorized',
            'limitations', 'dataset_mode', 'historical_availability_verified', 'approved_for_point_in_time_forecasting',
            'approved_for_predictor_use'})
        self.assertEqual(doc['schema_version'], 1)
        self.assertEqual(set(doc['windows']['week14']), {'forecasts', 'matched', 'coverage', 'model', 'baseline',
                                                         'final_records_without_forecast', 'outcome_source'})
        self.assertEqual(set(doc['windows']['week14']['model']), {'correct_picks', 'accuracy', 'brier_score', 'log_loss'})
        self.assertEqual(set(doc['unscored'][0]), {'game_id', 'window', 'kickoff', 'forecast_run_token', 'reason'})
        self.assertTrue(all(u['reason'] in results.UNSCORED_REASONS for u in doc['unscored']))
        self.assertEqual(set(doc['forecast_runs'][0]), {'run_token', 'window', 'summary_sha256', 'predictions_sha256',
                                                        'predictions_stored_at', 'forecast_cutoff', 'forecasts'})
        runbook = (ROOT/'docs/weekly-cloud-runbook.md').read_text()
        for field in set(doc) - {'dataset_mode', 'historical_availability_verified', 'approved_for_point_in_time_forecasting',
                                 'approved_for_predictor_use'}:
            self.assertIn(f'`{field}`', runbook)

    def test_same_day_replays_and_next_day_reuses_regular_captures(self):
        first = self.run_day(date(2026, 12, 18))
        before, puts = dict(self.client.objects), len([c for c in self.client.calls if c[0] == 'put'])
        self.assertEqual(self.run_day(date(2026, 12, 18), clock='2026-12-18T15:00:00Z'), first)
        self.assertEqual(self.client.objects, before)
        self.assertEqual(len([c for c in self.client.calls if c[0] == 'put']), puts)
        self.fetches.clear(); self.client.now = utc('2026-12-22T13:00:00Z')
        second = self.run_day(date(2026, 12, 22), clock='2026-12-22T13:05:00Z')
        self.assertEqual(self.fetches, [('postseason', 1)])  # weeks 14 and 15 reuse the Dec 18 captures
        doc = self.document(second)
        self.assertEqual(doc['windows']['week14']['outcome_source']['capture_token'], 'fbs-results-2026-w14-20261218')
        g10 = next(u for u in doc['unscored'] if u['game_id'] == '202610')
        self.assertEqual(g10['forecast_run_token'], 'fbs-sched-2026-p01-20261221')  # the later pre-kickoff forecast
        self.assertNotEqual(first['results_sha256'], second['results_sha256'])

    def test_failed_capture_leaves_window_pending_and_sends_an_alert(self):
        self.fail_postseason = True
        facts = self.run_day(date(2026, 12, 18))
        self.assertEqual(facts['state'], 'completed', facts)
        doc = self.document(facts)
        self.assertEqual(doc['windows']['postseason']['outcome_source'], {'capture_token': 'fbs-results-2026-p01-20261218', 'state': 'failed'})
        self.assertEqual({u['reason'] for u in doc['unscored'] if u['window'] == 'postseason'}, {'outcome_capture_pending'})
        self.assertEqual(self.sent, [('fbs-results-2026-20261218', 'results_capture_failed', 'warning')])
        alert_key = f"{PREFIX}/monitoring/alerts/{doc['alert_references'][0]['alert_id']}/alert.json"
        record = json.loads(self.client.objects[alert_key])
        self.assertFalse(record['retraining_authorized']); self.assertFalse(record['operational_publication_authorized'])

    def test_empty_postseason_response_counts_as_failed_until_the_next_day(self):
        good = self.finals[('postseason', 1)]
        self.finals[('postseason', 1)] = []
        facts = self.run_day(date(2026, 12, 18))
        doc = self.document(facts)
        self.assertEqual(doc['windows']['postseason']['outcome_source'], {'capture_token': 'fbs-results-2026-p01-20261218', 'state': 'failed'})
        self.assertEqual({u['reason'] for u in doc['unscored'] if u['window'] == 'postseason'}, {'outcome_capture_pending'})
        self.assertEqual((doc['windows']['week14']['matched'], doc['windows']['week15']['matched']), (1, 1))
        self.assertEqual(self.sent, [('fbs-results-2026-20261218', 'results_capture_failed', 'warning')])
        # The capture itself is stored as completed with no records, and its token is never fetched again.
        run = f'{PREFIX}/cloud-ingestion/runs/{digest(b"fbs-results-2026-p01-20261218")}'
        receipt = json.loads(self.client.objects[run + '/complete.json'])
        self.assertEqual((receipt['state'], receipt['record_count']), ('completed', 0))
        self.finals[('postseason', 1)] = good
        self.fetches.clear()
        self.assertEqual(self.run_day(date(2026, 12, 18)), facts)
        self.assertEqual(cloud_results.final_scores(self.store, 'postseason', date(2026, 12, 18), None, self.invoke),
                         ('fbs-results-2026-p01-20261218', 'failed', None))
        self.assertEqual((self.fetches, len(self.sent)), ([], 1))
        self.client.now = utc('2026-12-19T13:00:00Z')
        doc = self.document(self.run_day(date(2026, 12, 19), clock='2026-12-19T13:05:00Z'))
        self.assertEqual((self.fetches, len(self.sent)), ([('postseason', 1)], 1))
        self.assertEqual((doc['windows']['postseason']['outcome_source']['state'], doc['windows']['postseason']['matched']), ('completed', 1))

    def test_empty_regular_week_response_is_never_reused(self):
        for window, stem, week in (('week14', 'w14', 14), ('week15', 'w15', 15)):
            with self.subTest(window):
                self.setUp()
                good, self.finals[('regular', week)] = self.finals[('regular', week)], []
                days = {}
                for day in (18, 19, 20, 21):
                    if day == 20:
                        self.finals[('regular', week)] = good
                    self.fetches.clear(); self.sent.clear()
                    self.client.now = utc(f'2026-12-{day}T13:00:00Z')
                    doc = self.document(self.run_day(date(2026, 12, day), clock=f'2026-12-{day}T13:05:00Z'))
                    source = doc['windows'][window]['outcome_source']
                    days[day] = (source['capture_token'], source['state'], doc['windows'][window]['matched'],
                                 self.fetches.count(('regular', week)), [code for _, code, _ in self.sent])
                token = f'fbs-results-2026-{stem}-202612'
                self.assertEqual(days, {18: (token + '18', 'failed', 0, 1, ['results_capture_failed']),
                                        19: (token + '19', 'failed', 0, 1, ['results_capture_failed']),
                                        20: (token + '20', 'completed', 1, 1, []),
                                        21: (token + '20', 'completed', 1, 0, [])})  # the first capture with games

    def test_response_with_no_finished_games_is_still_completed(self):
        for key, rows in self.finals.items():
            self.finals[key] = [dict(r, completed=False, homePoints=None, awayPoints=None) for r in rows]
        doc = self.document(self.run_day(date(2026, 12, 18)))
        self.assertEqual({w: (s['outcome_source']['state'], s['matched']) for w, s in doc['windows'].items()},
                         {w: ('completed', 0) for w in ('week14', 'week15', 'postseason')})
        self.assertNotIn('outcome_capture_pending', {u['reason'] for u in doc['unscored']})
        self.assertIn('not_final', {u['reason'] for u in doc['unscored']})
        self.assertEqual((doc['alert_references'], self.sent), ([], []))
        self.fetches.clear(); self.client.now = utc('2026-12-19T13:00:00Z')
        doc = self.document(self.run_day(date(2026, 12, 19), clock='2026-12-19T13:05:00Z'))
        self.assertEqual(self.fetches, [('postseason', 1)])  # regular weeks reuse it, as before
        self.assertEqual(doc['windows']['week14']['outcome_source']['capture_token'], 'fbs-results-2026-w14-20261218')

    def test_performance_alert_reaches_the_topic(self):
        with patch.object(cloud_results.results, 'performance_issue',
                          side_effect=lambda scope, s, h: {'code': 'results_performance_change_' + scope, 'severity': 'warning',
                                                           'count': s['matched']} if scope == 'cumulative' else None):
            doc = self.document(self.run_day(date(2026, 12, 18)))
        self.assertEqual([i['code'] for i in doc['issues']], ['results_performance_change_cumulative'])
        self.assertEqual(self.sent, [('fbs-results-2026-20261218', 'results_performance_change_cumulative', 'warning')])

    def test_processing_failure_is_recorded_and_sent_without_a_results_object(self):
        self.client.objects[f'{PREFIX}/cloud-modeling/models/{MODEL["model_id"]}/evaluation.json'] += b' '
        failure = self.run_day(date(2026, 12, 18))
        self.assertEqual((failure['state'], failure['stage'], failure['notice']), ('failed', 'holdout', 'sent'))
        self.assertEqual(self.sent, [('fbs-results-2026-20261218', 'results_processing_failure', 'critical')])
        self.assertFalse(any(k.endswith('/results.json') for k in self.client.objects))

    def test_run_from_another_model_is_refused(self):
        token = 'fbs-sched-2026-w15'
        key = f'{PREFIX}/weekly/runs/{digest(token.encode())}/complete.json'
        summary = json.loads(self.client.objects[key]); summary['model_reference'] = dict(self.model, model_id='e'*64)
        self.client.objects[key] = encode(summary)
        self.assertEqual(self.run_day(date(2026, 12, 18))['stage'], 'forecasts')

    def test_results_role_list_conditions_cover_every_probe(self):
        role = template('cloud-results.yaml')['Resources']['ResultsRole']
        listing, = [s for s in statements(role) if s['Action'] == ['s3:ListBucket']]
        self.client.patterns = [p['Fn::Sub'].replace('${ProjectPrefix}', PREFIX) for p in listing['Condition']['StringLike']['s3:prefix']]
        self.assertEqual(self.run_day(date(2026, 12, 18))['state'], 'completed')
        self.assertFalse(any(fnmatch.fnmatchcase('unrelated/x', p) for p in self.client.patterns))

    def test_event_contract(self):
        now = utc('2026-12-18T13:00:30Z')
        arn = 'arn:aws:scheduler:us-east-1:' + '0' * 12 + ':schedule/default/fbs-results-daily'
        event = {'scheduled_time': '2026-12-18T13:00:00Z', 'schedule_arn': arn, 'execution_id': 'abc', 'attempt': '1'}
        self.assertEqual(cloud_results.read_event(event, now), (date(2026, 12, 18), None))
        self.assertEqual(cloud_results.read_event({'operation': 'manual', 'schema_version': 1, 'label': 'm1'}, now),
                         (date(2026, 12, 18), 'm1'))
        late_evening = utc('2026-12-19T03:00:00Z')  # still December 18 in New York
        self.assertEqual(cloud_results.read_event({'operation': 'manual', 'schema_version': 1, 'label': 'm1'}, late_evening)[0],
                         date(2026, 12, 18))
        for bad in (dict(event, schedule_arn=arn.replace('fbs-results-daily', 'fbs-weekly-planner-tuesday')),
                    dict(event, scheduled_time='2026-12-16T13:00:00Z'), dict(event, scheduled_time='2027-01-27T13:00:00Z'),
                    dict(event, scheduled_time='2026-12-18T14:00:00Z'), dict(event, extra=1),
                    {'operation': 'manual', 'schema_version': 1}, {'operation': 'manual', 'schema_version': 1, 'label': 'Bad!'}):
            with self.assertRaises(ContractError):
                cloud_results.read_event(bad, now)
        self.assertEqual(cloud_results.token('p01', date(2027, 1, 2), 'm1'), 'fbs-results-2026-p01-20270102-m1')
        # A 12:37 New York firing (17:37Z) takes that day's date; the next day's firing takes a new token.
        for scheduled, day in (('2026-12-22T17:37:00Z', date(2026, 12, 22)), ('2027-01-26T17:37:00Z', date(2027, 1, 26))):
            fired = dict(event, scheduled_time=scheduled)
            self.assertEqual(cloud_results.read_event(fired, utc(scheduled) + timedelta(seconds=5)), (day, None))
        self.assertEqual(cloud_results.token('p01', date(2027, 1, 26)), 'fbs-results-2026-p01-20270126')
        # The Jan 26 run looks up every dated planner run through the Jan 25 championship forecast.
        self.assertEqual(cloud_results.run_tokens('postseason', date(2027, 1, 26))[-2:],
                         ('fbs-sched-2026-p01-20270125', 'fbs-sched-2026-p01-20270125-r2'))
        self.assertEqual(cloud_results.capture_event('postseason', 'fbs-results-2026-p01-20261218'),
                         {'schema_version': 1, 'season': 2026, 'week': 1, 'idempotency_token': 'fbs-results-2026-p01-20261218',
                          'season_type': 'postseason'})
        self.assertEqual(cloud_results.capture_event('week14', 'fbs-results-2026-w14-20261218'),
                         {'schema_version': 1, 'season': 2026, 'week': 14, 'idempotency_token': 'fbs-results-2026-w14-20261218'})

    def test_handler_hides_configuration_in_errors(self):
        with self.assertRaises(RuntimeError) as caught:
            cloud_results.handler({'operation': 'manual', 'schema_version': 1, 'label': 'm1'}, None)
        self.assertNotIn(BUCKET, str(caught.exception))


if __name__ == '__main__':
    unittest.main()
