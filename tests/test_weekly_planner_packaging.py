"""Offline planner stack structure, schedule firings, IAM boundaries, deterministic package and protected-file guard."""

from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
import importlib.util
import io
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
import zipfile
from zoneinfo import ZoneInfo

from src.pipeline import weekly_planner as planner
from tests import test_weekly_planner as planner_tests

ROOT = Path(__file__).resolve().parents[1]
POSTSEASON_SCHEDULES = {'PostseasonFirstSchedule', 'PostseasonRecurringSchedule'}
BASE_COMMIT = 'c1fdc3ec1b340fe69868c80033439b786302d00e'
# Postseason support deliberately changed weekly_contract.py, cloud_weekly.py, run_contract.py,
# model_contract.py, cloud_ingestion.py and cfbd.py. Their model and preparation identities are
# covered by the reviewed records checked in tests/test_model_bridge.py; these stay untouched.
# infra/cloud-weekly.yaml left this list when its runtime pin moved into the template; its reviewed
# contents are checked against the original in tests/test_weekly_packaging.py.
PROTECTED = ('src/evaluation/week13.py',)
NEW_YORK = ZoneInfo('America/New_York')
RESOURCES = {
    'PlannerLogs': 'AWS::Logs::LogGroup', 'PlannerRole': 'AWS::IAM::Role', 'Planner': 'AWS::Lambda::Function',
    'PlannerAsync': 'AWS::Lambda::EventInvokeConfig', 'ScheduleRole': 'AWS::IAM::Role',
    'PostseasonFirstSchedule': 'AWS::Scheduler::Schedule',
    'PostseasonRecurringSchedule': 'AWS::Scheduler::Schedule', 'PlannerErrorsAlarm': 'AWS::CloudWatch::Alarm',
}
PLACEHOLDERS = {'scheduled_time': '<aws.scheduler.scheduled-time>', 'schedule_arn': '<aws.scheduler.schedule-arn>',
                'execution_id': '<aws.scheduler.execution-id>', 'attempt': '<aws.scheduler.attempt-number>'}
DAYS = ('MON', 'TUE', 'WED', 'THU', 'FRI', 'SAT', 'SUN')


def load_packager():
    spec = importlib.util.spec_from_file_location('planner_packager', ROOT/'bin/package_cloud_weekly_planner.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def utc(text):
    return datetime.fromisoformat(text)


def cron_firings(expression, zone, start, end):
    """Enumerate a Scheduler cron(minute hour ? * DAY *) expression in local wall time within [start, end)."""
    match = re.fullmatch(r'cron\(([0-9]+) ([0-9]+) \? \* ([A-Z]{3}(?:,[A-Z]{3})*) \*\)', expression)
    minute, hour, weekdays = int(match[1]), int(match[2]), {DAYS.index(d) for d in match[3].split(',')}
    day, firings = start.astimezone(zone).date() - timedelta(days=1), []
    while True:
        local = datetime(day.year, day.month, day.day, hour, minute, tzinfo=zone)
        if local >= end:
            return firings
        if day.weekday() in weekdays and local >= start:
            firings.append(local.astimezone(timezone.utc))
        day += timedelta(days=1)


def at_firing(expression, zone):
    match = re.fullmatch(r'at\(([0-9T:-]+)\)', expression)
    return datetime.fromisoformat(match[1]).replace(tzinfo=zone).astimezone(timezone.utc)


def statements(role):
    return [s for p in role['Properties']['Policies'] for s in p['PolicyDocument']['Statement']]


class PlannerTemplateTests(unittest.TestCase):
    def setUp(self):
        self.template = json.loads((ROOT/'infra/cloud-weekly-planner.yaml').read_text())
        self.resources = self.template['Resources']
        self.schedules = {n: r['Properties'] for n, r in self.resources.items() if r['Type'] == 'AWS::Scheduler::Schedule'}

    def test_template_parses_with_exactly_nine_named_resources(self):
        self.assertEqual({n: r['Type'] for n, r in self.resources.items()}, RESOURCES)
        self.assertEqual(set(self.template['Parameters']), {'CodeBucket', 'CodeKey', 'PinnedRequest', 'StateMachineArn', 'AlertTopicArn',
                                                            'PostseasonFirstRunTime', 'PostseasonFirstRunState',
                                                            'PostseasonRecurringState'})
        load_packager().validate_template()
        text = (ROOT/'infra/cloud-weekly-planner.yaml').read_text()
        self.assertEqual(text, json.dumps(self.template, indent=2)+'\n')  # same JSON style as the other stacks
        # The existing disabled fbs-weekly-pipeline schedule is neither redefined nor referenced.
        self.assertNotIn('fbs-weekly-pipeline', {p['Name'] for p in self.schedules.values()})
        self.assertNotIn('"Schedule"', text)

    def test_only_the_postseason_schedules_remain_with_new_york_time_and_defaults(self):
        self.assertEqual(set(self.schedules), POSTSEASON_SCHEDULES)
        names = {p['Name'] for p in self.schedules.values()}
        for retired in ('fbs-weekly-planner-week14-proof', 'fbs-weekly-planner-week14-backup', 'fbs-weekly-planner-tuesday'):
            self.assertNotIn(retired, names)
        for name, props in self.schedules.items():
            with self.subTest(schedule=name):
                self.assertEqual(props['ScheduleExpressionTimezone'], 'America/New_York')
                self.assertEqual(props['FlexibleTimeWindow'], {'Mode': 'OFF'})
                self.assertNotIn('ActionAfterCompletion', props)
                self.assertNotIn('GroupName', props)
        self.assertNotIn('StartDate', self.schedules['PostseasonFirstSchedule'])
        self.assertNotIn('EndDate', self.schedules['PostseasonFirstSchedule'])

    def test_packager_refuses_a_retired_schedule(self):
        packager = load_packager()
        broken = json.loads(json.dumps(self.template))
        broken['Resources']['TuesdaySchedule'] = json.loads(json.dumps(self.template['Resources']['PostseasonRecurringSchedule']))
        with patch.object(Path, 'read_text', return_value=json.dumps(broken)):
            with self.assertRaisesRegex(ValueError, 'eight resources'):
                packager.validate_template()

    def test_packager_refuses_the_old_morning_recurring_expression(self):
        packager = load_packager()
        for expression in ('cron(0 9 ? * MON,THU *)', 'cron(0 13 ? * MON,THU *)', 'cron(7 13 ? * MON *)'):
            broken = json.loads(json.dumps(self.template))
            broken['Resources']['PostseasonRecurringSchedule']['Properties']['ScheduleExpression'] = expression
            with self.subTest(expression=expression), patch.object(Path, 'read_text', return_value=json.dumps(broken)):
                with self.assertRaisesRegex(ValueError, 'identity, expression or state changed'):
                    packager.validate_template()

    def test_every_schedule_date_bound_uses_the_scheduler_millisecond_format(self):
        # EventBridge Scheduler rejects bounds without milliseconds; the 2026-11-28 create rolled back on ...00Z.
        pattern = r'^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$'
        bounds = [(n, k, p[k]) for n, p in self.schedules.items() for k in ('StartDate', 'EndDate') if k in p]
        self.assertEqual(bounds, [('PostseasonRecurringSchedule', 'EndDate', '2027-01-26T05:00:00.000Z')])
        for name, key, value in bounds:
            with self.subTest(schedule=name, key=key):
                self.assertIsNotNone(re.fullmatch(pattern, value), value)
        packager = load_packager()
        for key, value in (('StartDate', '2026-12-21T05:00:00Z'), ('StartDate', '2026-12-21T05:00:00.000Z'),
                           ('StartDate', '2026-12-24T05:00:00.000Z'), ('EndDate', '2027-01-26T05:00:00Z')):
            broken = json.loads(json.dumps(self.template))
            broken['Resources']['PostseasonRecurringSchedule']['Properties'][key] = value
            with self.subTest(key=key, value=value), patch.object(Path, 'read_text', return_value=json.dumps(broken)):
                with self.assertRaisesRegex(ValueError, 'date bounds'):
                    packager.validate_template()

    def test_recurring_schedule_has_no_start_date(self):
        # Scheduler refuses an update whose StartDate is more than 5 minutes in the past (the 2026-12-21 update
        # rolled back on the fixed 2026-12-21T05:00Z), so the schedule is bounded only by its EndDate.
        self.assertNotIn('StartDate', self.schedules['PostseasonRecurringSchedule'])

    def test_target_inputs_carry_only_context_placeholders_and_season_type(self):
        for name, props in self.schedules.items():
            with self.subTest(schedule=name):
                target = props['Target']
                self.assertEqual(target['Arn'], {'Fn::GetAtt': ['Planner', 'Arn']})
                self.assertEqual(target['RoleArn'], {'Fn::GetAtt': ['ScheduleRole', 'Arn']})
                self.assertEqual(json.loads(target['Input']), dict(PLACEHOLDERS, season_type='postseason'))

    def test_retry_policies_async_retries_concurrency_and_runtime(self):
        for name, props in self.schedules.items():
            self.assertEqual(props['Target']['RetryPolicy'], {'MaximumRetryAttempts': 2, 'MaximumEventAgeInSeconds': 300})
        invoke = self.resources['PlannerAsync']['Properties']
        self.assertEqual((invoke['FunctionName'], invoke['Qualifier']), ({'Ref': 'Planner'}, '$LATEST'))
        self.assertEqual((invoke['MaximumRetryAttempts'], invoke['MaximumEventAgeInSeconds']), (0, 300))
        fn = self.resources['Planner']['Properties']
        self.assertEqual((fn['Runtime'], fn['MemorySize'], fn['Timeout'], fn['ReservedConcurrentExecutions']),
                         ('python3.14', 128, 30, 1))
        self.assertEqual(fn['Handler'], 'src.pipeline.weekly_planner.handler')
        self.assertEqual(fn['Environment']['Variables'], {'PINNED_REQUEST': {'Ref': 'PinnedRequest'},
                                                          'STATE_MACHINE_ARN': {'Ref': 'StateMachineArn'}})
        logs = self.resources['PlannerLogs']['Properties']
        self.assertEqual((logs['LogGroupName'], logs['RetentionInDays']), ('/aws/lambda/fbs-weekly-planner', 14))
        pattern = self.template['Parameters']['StateMachineArn']['AllowedPattern']
        self.assertRegex(planner_tests.MACHINE, r'\A' + pattern + r'\Z')

    def test_alarm_emails_only_the_alert_topic(self):
        alarm = self.resources['PlannerErrorsAlarm']['Properties']
        self.assertIs(alarm['ActionsEnabled'], True)
        topic = {'Ref': 'AlertTopicArn'}
        self.assertEqual((alarm['AlarmActions'], alarm['OKActions'], alarm['InsufficientDataActions']), ([topic], [topic], []))
        self.assertEqual((alarm['Namespace'], alarm['MetricName']), ('AWS/Lambda', 'Errors'))
        self.assertEqual(alarm['Dimensions'], [{'Name': 'FunctionName', 'Value': {'Ref': 'Planner'}}])

    def test_retired_week14_and_week15_firings_still_plan_their_recorded_tokens(self):
        # The schedules are gone from the template; the planner's fixed table still maps their recorded firings.
        expected = {'fbs-weekly-planner-week14-proof': ('2026-11-30T17:00:00Z', None, 14, 'fbs-sched-2026-w14', '2026-11-30T17:45:00Z'),
                    'fbs-weekly-planner-week14-backup': ('2026-11-30T20:00:00Z', 'r2', 14, 'fbs-sched-2026-w14-r2', '2026-11-30T20:45:00Z'),
                    'fbs-weekly-planner-tuesday': ('2026-12-08T12:00:00Z', None, 15, 'fbs-sched-2026-w15', '2026-12-08T12:45:00Z')}
        for name, (moment, label, week, token, cutoff) in expected.items():
            with self.subTest(schedule=name):
                event = dict(PLACEHOLDERS, scheduled_time=moment, execution_id='d32c5kddcf5bb8c3', attempt='1',
                             schedule_arn='arn:aws:scheduler:us-east-1:000000000000:schedule/default/' + name,
                             **({'label': label} if label else {}))
                client = planner_tests.StubStates()
                result = planner.run(event, planner_tests.environ(), utc(moment), lambda: client, lambda line: None,
                                     registry_factory=planner_tests.StubRegistry)
                self.assertEqual((result['week'], result['run_token']), (week, token))
                request = json.loads(client.calls[0]['input'])
                self.assertEqual((request['forecast_cutoff'], request['scoring_source']['capture_token']), (cutoff, token+'-capture'))


class PostseasonScheduleTests(unittest.TestCase):
    def setUp(self):
        self.template = json.loads((ROOT/'infra/cloud-weekly-planner.yaml').read_text())
        self.schedules = {n: r['Properties'] for n, r in self.template['Resources'].items()
                          if r['Type'] == 'AWS::Scheduler::Schedule'}

    def plan(self, props, moment):
        arn = 'arn:aws:scheduler:us-east-1:000000000000:schedule/default/' + props['Name']
        rendered = props['Target']['Input'].replace('<aws.scheduler.scheduled-time>', utc_text(moment)).replace(
            '<aws.scheduler.schedule-arn>', arn).replace('<aws.scheduler.execution-id>', 'd32c5kddcf5bb8c3').replace(
            '<aws.scheduler.attempt-number>', '1')
        client = planner_tests.StubStates()
        result = planner.run(json.loads(rendered), planner_tests.environ(), moment, lambda: client, lambda line: None,
                             registry_factory=planner_tests.StubRegistry)
        return result, json.loads(client.calls[0]['input'])

    def test_postseason_schedules_default_to_disabled_and_need_an_explicit_first_time(self):
        parameters = self.template['Parameters']
        for name in ('PostseasonFirstRunState', 'PostseasonRecurringState'):
            self.assertEqual((parameters[name]['Default'], parameters[name]['AllowedValues']), ('DISABLED', ['DISABLED', 'ENABLED']))
        self.assertNotIn('Default', parameters['PostseasonFirstRunTime'])
        first, recurring = self.schedules['PostseasonFirstSchedule'], self.schedules['PostseasonRecurringSchedule']
        self.assertEqual((first['Name'], first['ScheduleExpression'], first['State']),
                         ('fbs-weekly-planner-postseason-first', {'Fn::Sub': 'at(${PostseasonFirstRunTime})'},
                          {'Ref': 'PostseasonFirstRunState'}))
        self.assertEqual((recurring['Name'], recurring['ScheduleExpression'], recurring['State']),
                         ('fbs-weekly-planner-postseason-monthu', 'cron(7 13 ? * MON,THU *)', {'Ref': 'PostseasonRecurringState'}))
        for props in (first, recurring):
            self.assertEqual((props['ScheduleExpressionTimezone'], props['FlexibleTimeWindow']), ('America/New_York', {'Mode': 'OFF'}))
            self.assertRegex(props['Name'], planner.SCHEDULE_ARN.rsplit('/', 1)[1])
        pattern = parameters['PostseasonFirstRunTime']['AllowedPattern']
        for value, allowed in (('2026-12-17T19:15:00', True), ('2027-01-25T20:00:00', True),
                               ('2026-12-17T19:15', False), ('2026-12-17 19:15:00', False), ('2027-02-01T09:00:00', False)):
            self.assertEqual(re.fullmatch(pattern, value) is not None, allowed, value)

    def test_recurring_schedule_fires_monday_and_thursday_1307_december_24_through_january_25(self):
        # Moved from 09:00 on 2026-12-21: on-the-hour morning CFBD fetches took 13-30 s, afternoon ones ~0.5 s.
        # With no StartDate the first firing is the next cron time after the update, which is deployed after the
        # Monday, December 21 13:07 time has passed (that day's 09:00 run used the 20261221 token).
        props = self.schedules['PostseasonRecurringSchedule']
        zone = ZoneInfo(props['ScheduleExpressionTimezone'])
        updated = utc('2026-12-21T18:07:00+00:00')
        first = utc('2026-12-24T18:07:00+00:00')
        self.assertEqual(cron_firings(props['ScheduleExpression'], zone, updated + timedelta(seconds=1), first), [])
        firings = cron_firings(props['ScheduleExpression'], zone, updated + timedelta(seconds=1), utc(props['EndDate']))
        local = [f.astimezone(zone) for f in firings]
        self.assertEqual(firings[0], first)
        self.assertEqual((local[0].date().isoformat(), local[-1].date().isoformat()), ('2026-12-24', '2027-01-25'))
        self.assertEqual(len(firings), 10)
        self.assertTrue(all(d.weekday() in (0, 3) and (d.hour, d.minute) == (13, 7) for d in local))
        self.assertTrue(all(d.utcoffset() == timedelta(hours=-5) for d in local))
        self.assertEqual([utc_text(f) for f in firings[-2:]], ['2027-01-21T18:07:00Z', '2027-01-25T18:07:00Z'])
        self.assertLess(firings[-1] + timedelta(minutes=45), utc(props['EndDate']))
        self.assertLess(firings[-1] + timedelta(minutes=45), planner.POSTSEASON_WINDOW[1])
        tokens = set()
        for fired in firings:
            with self.subTest(fired=fired):
                result, request = self.plan(props, fired)
                date = fired.astimezone(zone).strftime('%Y%m%d')
                self.assertEqual((result['week'], result['run_token']), (1, 'fbs-sched-2026-p01-' + date))
                self.assertEqual(request['season_type'], 'postseason')
                self.assertEqual(request['forecast_cutoff'], utc_text(fired + timedelta(minutes=45)))
                tokens.add(result['run_token'])
        self.assertEqual(len(tokens), len(firings))

    def test_first_run_at_a_parameter_time_plans_tonights_token(self):
        props = self.schedules['PostseasonFirstSchedule']
        moment = at_firing('at(2026-12-17T19:15:00)', ZoneInfo(props['ScheduleExpressionTimezone']))
        result, request = self.plan(props, moment)
        self.assertEqual(result['run_token'], 'fbs-sched-2026-p01-20261217')
        self.assertEqual(request['forecast_cutoff'], '2026-12-18T01:00:00Z')
        self.assertEqual(request['scoring_source'], {'mode': 'capture', 'capture_token': 'fbs-sched-2026-p01-20261217-capture'})


def utc_text(moment):
    return moment.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')


class PlannerIamTests(unittest.TestCase):
    def setUp(self):
        self.resources = json.loads((ROOT/'infra/cloud-weekly-planner.yaml').read_text())['Resources']

    def test_each_role_allows_only_its_actions_on_its_resources(self):
        planner_role = statements(self.resources['PlannerRole'])
        self.assertEqual([(s['Effect'], s['Action'], s['Resource']) for s in planner_role], [
            ('Allow', ['states:StartExecution'], {'Ref': 'StateMachineArn'}),
            ('Allow', ['sagemaker:ListModelPackages'], '*'),
            ('Allow', ['sagemaker:DescribeModelPackage'], {'Fn::Sub':
                'arn:${AWS::Partition}:sagemaker:${AWS::Region}:${AWS::AccountId}:model-package/fbs-win-probability/*'}),
            ('Allow', ['logs:CreateLogStream', 'logs:PutLogEvents'], {'Fn::Sub':
                'arn:${AWS::Partition}:logs:${AWS::Region}:${AWS::AccountId}:log-group:/aws/lambda/fbs-weekly-planner:*'}),
        ])
        schedule_role = statements(self.resources['ScheduleRole'])
        self.assertEqual([(s['Effect'], s['Action'], s['Resource']) for s in schedule_role],
                         [('Allow', ['lambda:InvokeFunction'], {'Fn::GetAtt': ['Planner', 'Arn']})])

    def test_no_data_secret_query_iam_or_wildcard_permissions(self):
        for role in ('PlannerRole', 'ScheduleRole'):
            props = self.resources[role]['Properties']
            self.assertNotIn('ManagedPolicyArns', props)
            self.assertNotIn('PermissionsBoundary', props)
            for statement in statements(self.resources[role]):
                self.assertEqual(set(statement), {'Effect', 'Action', 'Resource'})
                registry_read = statement['Action'] in (['sagemaker:ListModelPackages'], ['sagemaker:DescribeModelPackage'])
                for action in statement['Action']:
                    self.assertNotIn('*', action)
                    self.assertFalse(action.startswith(('s3:', 'secretsmanager:', 'athena:', 'iam:', 'glue:')))
                    if action.startswith('sagemaker:'):
                        self.assertTrue(registry_read and role == 'PlannerRole', action)
                    if action.startswith('lambda:'):
                        self.assertEqual((role, action), ('ScheduleRole', 'lambda:InvokeFunction'))
                resource = json.dumps(statement['Resource'])
                if statement['Action'] == ['sagemaker:ListModelPackages']:
                    # No resource-level scope exists for this list action; the planner filters by group name.
                    self.assertEqual(statement['Resource'], '*')
                elif '*' in resource:
                    self.assertTrue(statement['Action'][0].startswith(('logs:', 'sagemaker:DescribeModelPackage')), resource)
                    self.assertTrue(resource.endswith(('/aws/lambda/fbs-weekly-planner:*"}',
                                                       ':model-package/fbs-win-probability/*"}')), resource)
                    self.assertNotEqual(statement['Resource'], '*')

    def test_trust_policies_name_one_service_and_bind_the_scheduler_to_this_account(self):
        lambda_trust, = self.resources['PlannerRole']['Properties']['AssumeRolePolicyDocument']['Statement']
        self.assertEqual(lambda_trust, {'Effect': 'Allow', 'Principal': {'Service': 'lambda.amazonaws.com'},
                                        'Action': 'sts:AssumeRole'})
        schedule_trust, = self.resources['ScheduleRole']['Properties']['AssumeRolePolicyDocument']['Statement']
        self.assertEqual(set(schedule_trust), {'Effect', 'Principal', 'Action', 'Condition'})
        self.assertEqual(schedule_trust['Effect'], 'Allow')
        self.assertEqual(schedule_trust['Principal'], {'Service': 'scheduler.amazonaws.com'})
        self.assertEqual(schedule_trust['Action'], 'sts:AssumeRole')
        # Scheduler refuses to assume a role whose aws:SourceArn names a schedule or a schedule-name prefix
        # (the second create rolled back on 2026-11-28 UTC), so the trust is scoped to the account only.
        self.assertEqual(schedule_trust['Condition'], {'StringEquals': {'aws:SourceAccount': {'Ref': 'AWS::AccountId'}}})

    def test_no_trust_condition_scopes_source_arn_to_a_schedule_or_name_prefix(self):
        for role in ('PlannerRole', 'ScheduleRole'):
            for statement in self.resources[role]['Properties']['AssumeRolePolicyDocument']['Statement']:
                for operator, keys in statement.get('Condition', {}).items():
                    for key, value in keys.items():
                        if key.lower() != 'aws:sourcearn':
                            continue
                        text = json.dumps(value)
                        with self.subTest(role=role, operator=operator):
                            self.assertNotIn(':schedule/', text)
                            self.assertNotIn('fbs-weekly-planner', text)
                            self.assertNotIn('*', text)


class PlannerPackagerTests(unittest.TestCase):
    def setUp(self):
        self.packager = load_packager()

    def test_archive_has_exactly_three_files_with_deterministic_bytes(self):
        first, second = self.packager.archive_bytes(), self.packager.archive_bytes()
        self.assertEqual(first, second)
        self.assertEqual(self.packager.checked_archive(), first)
        with zipfile.ZipFile(io.BytesIO(first)) as archive:
            self.assertEqual(archive.namelist(), ['src/__init__.py', 'src/pipeline/__init__.py', 'src/pipeline/weekly_planner.py'])
            for info in archive.infolist():
                self.assertEqual((info.date_time, info.compress_type), ((1980, 1, 1, 0, 0, 0), zipfile.ZIP_STORED))
                self.assertEqual(archive.read(info), (ROOT/info.filename).read_bytes())

    def test_build_writes_only_a_new_ignored_directory_and_repeats_bytes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()  # macOS /var is a symlink, which the packager rightly refuses
            for name in (*self.packager.SOURCE_FILES, self.packager.TEMPLATE):
                (root/name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT/name, root/name)
            with patch.object(self.packager, 'ROOT', root), redirect_stdout(io.StringIO()):
                first = self.packager.build(root/'data/processed/planner-a')
                second = self.packager.build(root/'data/processed/planner-b')
                self.assertEqual(first.read_bytes(), second.read_bytes())
                self.assertEqual(first.read_bytes(), self.packager.archive_bytes())
                report = json.loads((first.parent/'package-report.json').read_text())
                self.assertIs(report['deployed'], False)
                self.assertEqual(report['packaged_dependencies'], [])
                for bad in (root/'data/processed/planner-a', root/'data/processed', root/'elsewhere'):
                    with self.assertRaises(ValueError):
                        self.packager.build(bad)
                (root/'src/pipeline/weekly_planner.py').write_text('from src.pipeline import weekly_contract\n')
                with self.assertRaisesRegex(ValueError, 'imports'):
                    self.packager.validate_sources()
            self.assertEqual(sorted(p.name for p in (root/'data/processed').iterdir()), ['planner-a', 'planner-b'])

    def test_planner_import_pulls_in_no_project_or_dataset_code(self):
        code = ('import json, sys; import src.pipeline.weekly_planner; '
                'print(json.dumps(sorted(m for m in sys.modules if m == "src" or m.startswith("src.") '
                'or m.split(".")[0] in ("pandas", "numpy", "sklearn", "requests"))))')
        output = subprocess.run([sys.executable, '-B', '-c', code], cwd=ROOT, check=True, capture_output=True, text=True).stdout
        self.assertEqual(json.loads(output), ['src', 'src.pipeline', 'src.pipeline.weekly_planner'])
        self.packager.validate_sources()


class ProtectedFileTests(unittest.TestCase):
    def test_protected_files_are_byte_identical_to_the_base_commit(self):
        for path in PROTECTED:
            with self.subTest(path=path):
                original = subprocess.run(['git', 'show', f'{BASE_COMMIT}:{path}'], cwd=ROOT, check=True,
                                          capture_output=True).stdout
                self.assertEqual((ROOT/path).read_bytes(), original)


if __name__ == '__main__':
    unittest.main()
