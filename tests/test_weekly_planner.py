"""Offline planner checks: fixed week table, cutoff, tokens, worker contract, one StartExecution and refusals."""

from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
import io
import json
import os
import re
import unittest
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

import boto3
from botocore.exceptions import ClientError, EndpointConnectionError, ReadTimeoutError
from botocore.stub import Stubber

from src.pipeline import registered_weekly, weekly_contract
from src.pipeline import weekly_planner as planner

NEW_YORK = ZoneInfo('America/New_York')
MACHINE = 'arn:aws:states:us-east-1:000000000000:stateMachine:fbs-weekly-pipeline'
SCHEDULE = 'arn:aws:scheduler:us-east-1:000000000000:schedule/default/fbs-weekly-planner-week14-proof'
W13_KICKOFFS = ('2026-11-25T00:00:00Z', '2026-11-29T02:30:00Z')  # first and last recorded Week 13 kickoffs
DEFAULT = object()
# Every run, capture, execution and benchmark token recorded for PM-05, PM-07b and PM-16.
PRIOR_TOKENS = (
    'pm05-completed-replay-20261120', 'pm05-conflict-20261120', 'pm05-fresh-week13-20261120',
    'pm05-missing-history-20261120', 'pm05-post-cutoff-20261120', 'pm05-replay-20261120',
    'pm05-replay-recovery-20261120', 'pm05-week12-replay-20261120', 'pm05-week13-capture-20261120',
    'pm05-week13-fresh-20261120', 'pm05c-scoped-raw-listing-20261120',
    'pm07b-compare-week13-20261121', 'pm07b-market-capture-20261121', 'pm07b-week13-capture-20261121',
    'pm07b-week13-paired-20261121', 'pm07b-week13-paired-replay-20261121',
    'pm16-week13-20261123', 'pm16-week13-capture-20261123',
)


def at(text):
    return datetime.fromisoformat(text)


def synthetic_pinned():
    """Same field set and lengths as the real pinned values, with synthetic hashes."""
    sources = [{'season': y, 'manifest_name': planner.digest(b'manifest-%d' % y)[:32] + '.manifest.json',
                'raw_sha256': planner.digest(b'raw-%d' % y), 'manifest_sha256': planner.digest(b'hash-%d' % y),
                'capture_token_sha256': planner.digest(b'token-%d' % y),
                'capture_receipt_sha256': planner.digest(b'receipt-%d' % y)} for y in range(2021, 2026)]
    return {'schema_version': 1, 'season': 2026, 'allow_retrospective_demo': True, 'history_sources': sources,
            'model_reference': {'model_id': 'a'*64, 'training_token_sha256': 'b'*64, 'training_receipt_sha256': 'c'*64}}


def environ(pinned=None, machine=MACHINE):
    return {'PINNED_REQUEST': json.dumps(synthetic_pinned() if pinned is None else pinned), 'STATE_MACHINE_ARN': machine}


def firing(scheduled='2026-11-30T17:00:00Z', **changes):
    event = {'scheduled_time': scheduled, 'schedule_arn': SCHEDULE, 'execution_id': 'd32c5kddcf5bb8c3', 'attempt': '1'}
    event.update(changes)
    return event


def execution_arn(name, machine=MACHINE):
    return machine.replace(':stateMachine:', ':execution:') + ':' + name


class StubStates:
    """Step Functions name semantics: same input while running succeeds; a closed run or other input conflicts."""

    def __init__(self, error=None):
        self.calls, self.inputs, self.closed, self.error = [], {}, set(), error

    def start_execution(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        name = kwargs['name']
        if name in self.inputs and (name in self.closed or self.inputs[name] != kwargs['input']):
            raise ClientError({'Error': {'Code': 'ExecutionAlreadyExists',
                                         'Message': 'private detail ' + execution_arn(name)}}, 'StartExecution')
        self.inputs.setdefault(name, kwargs['input'])
        return {'executionArn': execution_arn(name, kwargs['stateMachineArn']),
                'startDate': datetime(2026, 11, 30, 17, tzinfo=timezone.utc)}


REGISTRY_ARN = 'arn:aws:sagemaker:us-east-1:000000000000:model-package/fbs-win-probability/1'
ARTIFACT = 'e'*64


def registry_summary(arn=REGISTRY_ARN, **changes):
    summary = {'ModelPackageGroupName': 'fbs-win-probability', 'ModelPackageVersion': int(arn.rsplit('/', 1)[1]),
               'ModelPackageArn': arn, 'CreationTime': datetime(2026, 12, 22, 15, tzinfo=timezone.utc),
               'ModelPackageStatus': 'Completed', 'ModelApprovalStatus': 'Approved'}
    summary.update(changes)
    return summary


def registry_detail(arn=REGISTRY_ARN, model_id='a'*64, artifact=ARTIFACT, **changes):
    detail = {'ModelPackageGroupName': 'fbs-win-probability', 'ModelPackageVersion': int(arn.rsplit('/', 1)[1]),
              'ModelPackageArn': arn, 'ModelPackageName': 'fbs-win-probability',
              'CreationTime': datetime(2026, 12, 22, 15, tzinfo=timezone.utc), 'ModelPackageStatus': 'Completed',
              'ModelPackageStatusDetails': {'ValidationStatuses': []}, 'ModelApprovalStatus': 'Approved',
              'CustomerMetadataProperties': {'model_id': model_id, 'model_artifact_sha256': artifact, 'holdout_rows': '740'}}
    detail.update(changes)
    return detail


class StubRegistry:
    """ListModelPackages filtered to Approved versions, then DescribeModelPackage by ARN."""

    def __init__(self, approved=None, details=None, error=None, pages=None):
        self.approved = [registry_summary()] if approved is None else approved
        self.details = details or {}
        self.error, self.pages, self.calls = error, pages, []

    def list_model_packages(self, **kwargs):
        self.calls.append(('list', kwargs))
        if self.error is not None and self.error[0] == 'list':
            raise self.error[1]
        if self.pages is not None:
            return self.pages[len([c for c in self.calls if c[0] == 'list']) - 1]
        return {'ModelPackageSummaryList': self.approved}

    def describe_model_package(self, **kwargs):
        self.calls.append(('describe', kwargs))
        if self.error is not None and self.error[0] == 'describe':
            raise self.error[1]
        return self.details.get(kwargs['ModelPackageName'], registry_detail(kwargs['ModelPackageName']))


def expected_pin(model_id='a'*64):
    return {'model_package_group': 'fbs-win-probability', 'model_package_version': 1, 'model_package_arn': REGISTRY_ARN,
            'model_id': model_id, 'model_artifact_sha256': ARTIFACT}


def pinned_model_id(env):
    return json.loads(env['PINNED_REQUEST'])['model_reference']['model_id']


class PlannerCase(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch('requests.sessions.Session.request', side_effect=AssertionError('No HTTP')))
        self.enterContext(patch('botocore.httpsession.URLLib3Session.send', side_effect=AssertionError('No AWS')))
        self.logs = []

    def start(self, event=None, *, now=None, env=None, client=None, registry=None):
        event = firing() if event is None else event
        env = environ() if env is None else env
        self.client = StubStates() if client is None else client
        self.factory = Mock(return_value=self.client)
        self.registry = StubRegistry(details={REGISTRY_ARN: registry_detail(model_id=pinned_model_id(env))}) \
            if registry is None else registry
        self.registry_factory = Mock(return_value=self.registry)
        now = at(event['scheduled_time']) if now is None else now
        return planner.run(event, env, now, self.factory, self.logs.append, registry_factory=self.registry_factory)

    def sent(self):
        return json.loads(self.client.calls[-1]['input'])

    def refused(self, event=DEFAULT, *, now=None, env=None):
        """Run through the Lambda handler and require a refusal before any boto3 client exists."""
        event = firing() if event is DEFAULT else event
        now = at('2026-11-30T17:00:00Z') if now is None else now
        with (patch.dict(os.environ, environ() if env is None else env, clear=True),
              patch.object(planner, 'utcnow', return_value=now),
              patch.object(planner.boto3, 'client') as client,
              redirect_stdout(io.StringIO()) as output):
            with self.assertRaises(planner.PlannerError) as caught:
                planner.handler(event, None)
        client.assert_not_called()
        lines = output.getvalue().splitlines()
        self.assertEqual(len(lines), 1)
        record = json.loads(lines[0])
        self.assertEqual(record['outcome'], 'refused')
        self.assertIsNone(record['execution_arn'])
        return str(caught.exception), lines[0]


class WeekTableTests(PlannerCase):
    def test_week_boundaries_are_half_open_utc_windows(self):
        cases = {'2026-11-30T07:59:59.999999Z': None, '2026-11-30T08:00:00Z': 14, '2026-12-07T07:59:59Z': 14,
                 '2026-12-07T08:00:00Z': 15, '2026-12-12T07:59:59Z': 15, '2026-12-12T08:00:00Z': None}
        for scheduled, week in cases.items():
            with self.subTest(scheduled=scheduled):
                if week is None:
                    with self.assertRaisesRegex(planner.PlannerError, 'outside the fixed Week 14/15'):
                        planner.week_for(at(scheduled))
                    message, _ = self.refused(firing(scheduled), now=at(scheduled))
                    self.assertIn('outside the fixed Week 14/15', message)
                else:
                    self.assertEqual(planner.week_for(at(scheduled)), week)

    def test_week_edges_match_the_cfbd_2026_calendar_in_new_york_time(self):
        self.assertEqual(set(planner.WINDOWS), {14, 15})
        self.assertEqual(planner.WINDOWS[14][1], planner.WINDOWS[15][0])
        # Week 14 runs Monday 03:00 to Monday 03:00. Week 15 starts Monday 03:00 and
        # ends Saturday 03:00, when the CFBD postseason begins (2026-12-12T08:00Z).
        expected = {14: (timedelta(days=7), (0, 0)), 15: (timedelta(days=5), (0, 5))}
        for week, (start, end) in planner.WINDOWS.items():
            length, weekdays = expected[week]
            self.assertEqual(end - start, length)
            for edge, weekday in zip((start, end), weekdays):
                local = edge.astimezone(NEW_YORK)
                self.assertEqual((local.weekday(), local.hour, local.minute, local.second, local.microsecond),
                                 (weekday, 3, 0, 0, 0))
                self.assertEqual(local.utcoffset(), timedelta(hours=-5))  # EST throughout: no DST change
        self.assertEqual(planner.WINDOWS[15][1], at('2026-12-12T08:00:00Z'))

    def test_recorded_week13_kickoffs_fall_in_week13_and_are_refused(self):
        week13_start, week13_end = planner.WINDOWS[14][0] - timedelta(days=7), planner.WINDOWS[14][0]
        local = week13_start.astimezone(NEW_YORK)
        self.assertEqual((local.weekday(), local.hour, local.minute), (0, 3, 0))
        for kickoff in W13_KICKOFFS:
            with self.subTest(kickoff=kickoff):
                self.assertTrue(week13_start <= at(kickoff) < week13_end)
                message, _ = self.refused(firing(kickoff), now=at(kickoff))
                self.assertIn('outside the fixed Week 14/15', message)

    def test_week13_and_postseason_times_are_refused_for_regular_firings(self):
        # A firing without season_type stays on the Week 14/15 table; postseason needs season_type postseason.
        for scheduled in ('2026-11-23T08:00:00Z', '2026-11-30T07:00:00Z', '2026-12-13T17:00:00Z',
                          '2026-12-14T17:00:00Z', '2026-12-19T17:00:00Z', '2027-01-19T00:30:00Z', '2025-12-01T17:00:00Z'):
            with self.subTest(scheduled=scheduled):
                self.assertIn('outside the fixed Week 14/15', self.refused(firing(scheduled), now=at(scheduled))[0])


class CutoffTests(PlannerCase):
    def test_cutoff_is_45_minutes_after_the_scheduled_time(self):
        for scheduled, week, cutoff in (('2026-11-30T17:00:00Z', 14, '2026-11-30T17:45:00Z'),
                                        ('2026-12-08T12:00:00Z', 15, '2026-12-08T12:45:00Z')):
            with self.subTest(scheduled=scheduled):
                self.start(firing(scheduled))
                request = self.sent()
                self.assertEqual((request['week'], request['forecast_cutoff']), (week, cutoff))
                gap = (at(cutoff) - at(scheduled)).total_seconds()
                self.assertTrue(2400 < gap < 86400, gap)
                self.assertLess(at(cutoff), planner.WINDOWS[week][1])

    def test_cutoff_after_the_week_end_is_refused(self):
        # Each firing is inside its week, but its cutoff (08:15Z) falls after the week ends at 08:00Z.
        for scheduled, week in (('2026-12-07T07:30:00Z', 14), ('2026-12-12T07:30:00Z', 15)):
            with self.subTest(scheduled=scheduled):
                self.assertEqual(planner.week_for(at(scheduled)), week)
                self.assertGreater(at(scheduled) + planner.CUTOFF_DELAY, planner.WINDOWS[week][1])
                message, _ = self.refused(firing(scheduled), now=at(scheduled))
                self.assertIn('after the scheduled week ends', message)

    def test_invocation_timing_allows_300s_late_and_60s_early_only(self):
        scheduled = at('2026-11-30T17:00:00Z')
        for now in (scheduled + timedelta(seconds=300), scheduled - timedelta(seconds=60), scheduled):
            with self.subTest(now=now):
                self.assertEqual(self.start(now=now)['state'], 'started')
        late, _ = self.refused(now=scheduled + timedelta(seconds=300, microseconds=1))
        early, _ = self.refused(now=scheduled - timedelta(seconds=60, microseconds=1))
        self.assertIn('more than 300 s after', late)
        self.assertIn('more than 60 s before', early)
        self.assertIn('late', self.refused(now=scheduled + timedelta(days=1))[0])


class TokenTests(PlannerCase):
    def all_tokens(self):
        return [t for week in (14, 15) for label in (None, 'r2', 'abcdefgh') for t in planner.tokens(week, label)]

    def test_tokens_are_deterministic_and_satisfy_the_worker_regex(self):
        self.assertEqual(planner.tokens(14), ('fbs-sched-2026-w14', 'fbs-sched-2026-w14-capture'))
        self.assertEqual(planner.tokens(15, 'r2'), ('fbs-sched-2026-w15-r2', 'fbs-sched-2026-w15-r2-capture'))
        for week in (14, 15):
            for label in (None, 'r2', 'abcdefgh'):
                run, capture = planner.tokens(week, label)
                self.assertEqual((run, capture), planner.tokens(week, label))
                self.assertNotEqual(run, capture)
                self.assertLessEqual(len(run), 80)
                for token in (run, capture):
                    self.assertRegex(token, r'\A[a-z0-9][a-z0-9-]{7,63}\Z')

    def test_label_suffixes_both_tokens_and_bad_labels_are_refused(self):
        self.start()
        self.assertEqual(self.client.calls[0]['name'], 'fbs-sched-2026-w14')
        self.assertEqual(self.sent()['scoring_source']['capture_token'], 'fbs-sched-2026-w14-capture')
        self.start(firing(label='r2'))
        self.assertEqual(self.client.calls[0]['name'], 'fbs-sched-2026-w14-r2')
        self.assertEqual(self.sent()['run_token'], 'fbs-sched-2026-w14-r2')
        self.assertEqual(self.sent()['scoring_source']['capture_token'], 'fbs-sched-2026-w14-r2-capture')
        for label in ('', 'R2', 'r-2', 'r_2', 'r 2', 'abcdefghi', 'r2\n', 'ñ', None, 2, ['r2']):
            with self.subTest(label=label):
                self.assertIn('label must be', self.refused(firing(label=label))[0])

    def test_tokens_differ_from_every_recorded_prior_token(self):
        for token in self.all_tokens():
            self.assertNotIn(token, PRIOR_TOKENS)
            self.assertFalse(token.startswith('pm'))
        self.assertEqual(len(set(self.all_tokens())), len(self.all_tokens()))


POST_SCHEDULE = 'arn:aws:scheduler:us-east-1:000000000000:schedule/default/fbs-weekly-planner-postseason-monthu'


def post_firing(scheduled='2026-12-21T14:00:00Z', **changes):
    return firing(scheduled, **({'schedule_arn': POST_SCHEDULE, 'season_type': 'postseason'} | changes))


class PostseasonTests(PlannerCase):
    def test_token_is_dated_postseason_week_one_and_never_a_regular_token(self):
        self.assertEqual(planner.tokens(1, None, '20261217'),
                         ('fbs-sched-2026-p01-20261217', 'fbs-sched-2026-p01-20261217-capture'))
        self.assertEqual(planner.tokens(1, 'r2', '20261217')[0], 'fbs-sched-2026-p01-20261217-r2')
        regular = {t for week in (1, 14, 15) for label in (None, 'r2') for t in planner.tokens(week, label)}
        post = {t for label in (None, 'r2') for t in planner.tokens(1, label, '20261221')}
        self.assertFalse(regular & post)
        self.assertFalse(post & set(PRIOR_TOKENS))
        for token in post:
            self.assertRegex(token, planner.TOKEN)
        for date in ('2026121', '2026-12-21', '../x'):
            with self.subTest(date=date), self.assertRaises(planner.PlannerError):
                planner.tokens(1, None, date)

    def test_token_date_is_the_new_york_calendar_date_throughout_the_window(self):
        start, end = planner.POSTSEASON_WINDOW
        moment = start
        while moment < end:
            self.assertEqual(planner.postseason_date(moment), moment.astimezone(NEW_YORK).strftime('%Y%m%d'))
            moment += timedelta(minutes=30)
        self.assertEqual((start.astimezone(NEW_YORK).hour, end.astimezone(NEW_YORK).hour), (3, 3))
        self.assertEqual(start, planner.WINDOWS[15][1])  # postseason begins exactly where Week 15 ends
        for outside in (start - timedelta(microseconds=1), end):
            with self.assertRaisesRegex(planner.PlannerError, 'outside the fixed 2026 postseason window'):
                planner.postseason_date(outside)

    def test_postseason_request_scores_week_one_with_the_pinned_model_and_cutoff(self):
        result = self.start(post_firing('2026-12-18T00:15:00Z'))
        request = self.sent()
        self.assertEqual((result['week'], result['run_token']), (1, 'fbs-sched-2026-p01-20261217'))
        pinned = synthetic_pinned()
        self.assertEqual(request, {
            'schema_version': 1, 'season': 2026, 'week': 1, 'season_type': 'postseason',
            'forecast_cutoff': '2026-12-18T01:00:00Z', 'run_token': 'fbs-sched-2026-p01-20261217',
            'history_sources': pinned['history_sources'], 'model_reference': pinned['model_reference'],
            'scoring_source': {'mode': 'capture', 'capture_token': 'fbs-sched-2026-p01-20261217-capture'},
            'previous_run': None, 'allow_retrospective_demo': True, 'registered_model': expected_pin()})
        pin, stripped = registered_weekly.read_pin(request)
        self.assertEqual(weekly_contract.validate(stripped), stripped)

    def test_second_firing_on_the_same_date_is_refused_and_a_retry_is_not(self):
        client = StubStates()
        self.start(post_firing('2026-12-21T14:00:00Z'), client=client)
        self.assertEqual(self.start(post_firing('2026-12-21T14:00:00Z', attempt='2'), client=client)['state'], 'started')
        with self.assertRaisesRegex(planner.PlannerError, 'ExecutionAlreadyExists'):
            self.start(post_firing('2026-12-21T20:00:00Z'), client=client)
        self.assertEqual([c['name'] for c in client.calls], ['fbs-sched-2026-p01-20261221'] * 3)
        self.assertEqual(self.start(post_firing('2026-12-24T14:00:00Z'), client=client)['run_token'],
                         'fbs-sched-2026-p01-20261224')

    def test_bad_season_type_window_and_cutoff_are_refused_before_any_client(self):
        for value in ('regular', 'Postseason', 'bowl', 1, None):
            with self.subTest(value=value):
                self.assertIn('season_type must be postseason', self.refused(post_firing(season_type=value),
                                                                             now=at('2026-12-21T14:00:00Z'))[0])
        for scheduled, message in (('2026-12-12T07:59:00Z', 'outside the fixed 2026 postseason window'),
                                   ('2027-01-26T08:00:00Z', 'outside the fixed 2026 postseason window'),
                                   ('2027-01-26T07:30:00Z', 'after the scheduled week ends')):
            with self.subTest(scheduled=scheduled):
                self.assertIn(message, self.refused(post_firing(scheduled), now=at(scheduled))[0])

    def test_regular_firing_bytes_and_log_match_the_base_commit(self):
        # request_sha256 values produced by weekly_planner.py at 27dd6c3 for the same synthetic firings. The
        # request without the registered model pin keeps those bytes; the started request only adds the pin.
        for event, expected in ((firing(), 'ab560c2584557b6c33c29fcbe4a978f913b83c69b3cd366f418e46b0d052ef14'),
                                (firing('2026-12-08T12:00:00Z', label='r2'),
                                 '6d9ad702fc18b0b2598573f95d7748570666df336467d7866f087de2e70a0894')):
            _, _, body = planner.plan(event, environ(), at(event['scheduled_time']), dict.fromkeys(planner.LOG_FIELDS))
            self.assertEqual(planner.digest(body.encode()), expected)
            self.start(event)
            pin, stripped = registered_weekly.read_pin(self.sent())
            self.assertEqual((planner.encode(stripped).decode(), pin), (body, expected_pin()))
        self.assertEqual(set(json.loads(self.logs[0])), set(planner.LOG_FIELDS))
        self.assertNotIn('season_type', self.sent())


class ContractTests(PlannerCase):
    def test_output_passes_the_unchanged_weekly_contract_with_fixture_references(self):
        from tests.test_cloud_weekly import WeeklyTests
        fixture = WeeklyTests()
        fixture.setUp()
        try:
            pinned = {'schema_version': 1, 'season': 2026, 'allow_retrospective_demo': True,
                      'history_sources': fixture.refs[:5], 'model_reference': fixture.model_ref}
            self.start(env=environ(pinned))
            request = self.sent()
            self.assertEqual(len(request), 11)
            pin, request = registered_weekly.read_pin(request)
            self.assertEqual(pin, expected_pin(fixture.model_ref['model_id']))
            self.assertIsNone(request['previous_run'])
            self.assertEqual(request['scoring_source'], {'mode': 'capture', 'capture_token': 'fbs-sched-2026-w14-capture'})
            self.assertEqual(request['model_reference'], fixture.model_ref)  # the worker's approved-model equality
            self.assertEqual(request['history_sources'], fixture.refs[:5])
            self.assertEqual(weekly_contract.validate(request), request)
            self.assertEqual(self.client.calls[0]['input'], planner.encode(dict(request, registered_model=pin)).decode())
        finally:
            fixture.doCleanups()

    def test_request_has_exactly_the_eleven_expected_values(self):
        self.start()
        pinned = synthetic_pinned()
        self.assertEqual(self.sent(), {
            'schema_version': 1, 'season': 2026, 'week': 14, 'forecast_cutoff': '2026-11-30T17:45:00Z',
            'run_token': 'fbs-sched-2026-w14', 'history_sources': pinned['history_sources'],
            'model_reference': pinned['model_reference'],
            'scoring_source': {'mode': 'capture', 'capture_token': 'fbs-sched-2026-w14-capture'},
            'previous_run': None, 'allow_retrospective_demo': True, 'registered_model': expected_pin()})

    def test_pinned_environment_fits_the_lambda_variable_limit(self):
        values = environ()
        self.assertLess(sum(len(k) + len(v) for k, v in values.items()), 4096)
        self.assertLess(len(values['PINNED_REQUEST']), 3800)


class StartExecutionTests(PlannerCase):
    def test_exactly_one_start_execution_with_expected_name_and_input(self):
        result = self.start()
        self.factory.assert_called_once_with()
        self.assertEqual(len(self.client.calls), 1)
        call = self.client.calls[0]
        self.assertEqual(set(call), {'stateMachineArn', 'name', 'input'})
        self.assertEqual((call['stateMachineArn'], call['name']), (MACHINE, 'fbs-sched-2026-w14'))
        self.assertEqual(call['input'], planner.encode(self.sent()).decode())
        self.assertEqual(result, {'state': 'started', 'week': 14, 'run_token': 'fbs-sched-2026-w14',
                                  'execution_arn': execution_arn('fbs-sched-2026-w14'),
                                  'request_sha256': planner.digest(call['input'].encode())})

    def test_same_name_and_input_while_running_is_success(self):
        client = StubStates()
        first = self.start(client=client)
        second = self.start(firing(attempt='2'), now=at('2026-11-30T17:03:00Z'), client=client)
        self.assertEqual(first, second)
        self.assertEqual(len(client.calls), 2)

    def test_retried_event_produces_byte_identical_input(self):
        client = StubStates()
        for attempt, execution_id, seconds in (('1', 'd32c5kddcf5bb8c3', 0), ('2', 'd32c5kddcf5bb8c3', 61),
                                               ('3', 'e41a9b0c7d2f6a11', 299)):
            self.start(firing(attempt=attempt, execution_id=execution_id),
                       now=at('2026-11-30T17:00:00Z') + timedelta(seconds=seconds), client=client)
        inputs = {call['input'].encode() for call in client.calls}
        self.assertEqual(len(inputs), 1)
        self.assertEqual(len({json.loads(line)['request_sha256'] for line in self.logs}), 1)

    def test_execution_already_exists_raises_without_a_second_call(self):
        client = StubStates()
        self.start(client=client)
        client.closed.add('fbs-sched-2026-w14')
        with self.assertRaisesRegex(planner.PlannerError, 'ExecutionAlreadyExists'):
            self.start(client=client)
        self.assertEqual(len(client.calls), 2)
        record = json.loads(self.logs[-1])
        self.assertEqual(record['outcome'], 'refused')
        self.assertIsNone(record['execution_arn'])
        self.assertNotIn('private detail', self.logs[-1])
        # A different input under the same name (for example a changed pin) also conflicts.
        running = StubStates()
        self.start(client=running)
        changed = synthetic_pinned()
        changed['model_reference']['model_id'] = 'd'*64
        with self.assertRaisesRegex(planner.PlannerError, 'ExecutionAlreadyExists'):
            self.start(firing(execution_id='other'), env=environ(changed), client=running)
        self.assertEqual(len(running.calls), 2)

    def test_other_client_errors_raise_after_exactly_one_call(self):
        errors = [ClientError({'Error': {'Code': code, 'Message': 'private detail'}}, 'StartExecution')
                  for code in ('ThrottlingException', 'AccessDeniedException', 'StateMachineDoesNotExist',
                               'InvalidExecutionInput', 'ServiceUnavailable')]
        errors += [EndpointConnectionError(endpoint_url='https://states.invalid'),
                   ReadTimeoutError(endpoint_url='https://states.invalid'), RuntimeError('private detail')]
        for error in errors:
            with self.subTest(error=type(error).__name__):
                client = StubStates(error)
                with self.assertRaises(planner.PlannerError) as caught:
                    self.start(client=client)
                self.assertEqual(len(client.calls), 1)
                self.assertNotIn('private detail', str(caught.exception) + self.logs[-1])
                self.assertEqual(json.loads(self.logs[-1])['outcome'], 'refused')

    def test_unexpected_response_identity_raises(self):
        for response in ({'executionArn': execution_arn('other-execution')}, {}, None):
            with self.subTest(response=response):
                client = Mock()
                client.start_execution.return_value = response
                with self.assertRaisesRegex(planner.PlannerError, 'unexpected execution identity'):
                    self.start(client=client)
                client.start_execution.assert_called_once()

    def test_real_botocore_client_parameters_and_conflict_code(self):
        client = boto3.client('stepfunctions', region_name='us-east-1', aws_access_key_id='synthetic',
                              aws_secret_access_key='synthetic', config=planner.CLIENT_CONFIG)
        self.assertEqual(client.meta.config.retries['total_max_attempts'], 1)
        self.start()
        expected = {'stateMachineArn': MACHINE, 'name': 'fbs-sched-2026-w14', 'input': self.client.calls[0]['input']}
        with Stubber(client) as stub:
            stub.add_response('start_execution', {'executionArn': execution_arn('fbs-sched-2026-w14'),
                              'startDate': datetime(2026, 11, 30, 17, tzinfo=timezone.utc)}, expected)
            stub.add_client_error('start_execution', service_error_code='ExecutionAlreadyExists',
                                  service_message='private detail', http_status_code=400, expected_params=expected)
            self.assertEqual(self.start(client=client)['state'], 'started')
            with self.assertRaisesRegex(planner.PlannerError, 'ExecutionAlreadyExists'):
                self.start(client=client)
            stub.assert_no_pending_responses()


class RegistryTests(PlannerCase):
    def registry_refused(self, registry, message):
        with self.assertRaisesRegex(planner.PlannerError, message) as caught:
            self.start(registry=registry)
        self.factory.assert_not_called()
        self.assertEqual(self.client.calls, [])
        record = json.loads(self.logs[-1])
        self.assertEqual((record['outcome'], record['execution_arn'], record['model_package_version']), ('refused', None, None))
        self.assertNotIn('000000000000', str(caught.exception) + record['refusal_reason'])
        return record

    def test_one_approved_version_is_pinned_into_the_request(self):
        result = self.start()
        self.assertEqual(self.sent()['registered_model'], expected_pin())
        self.assertEqual(self.registry.calls, [
            ('list', {'ModelPackageGroupName': 'fbs-win-probability', 'ModelApprovalStatus': 'Approved',
                      'ModelPackageType': 'Versioned', 'MaxResults': 10}),
            ('describe', {'ModelPackageName': REGISTRY_ARN})])
        self.assertEqual(json.loads(self.logs[-1])['model_package_version'], 1)
        self.assertEqual(result['state'], 'started')

    def test_pending_only_or_no_version_is_refused(self):
        # The listing asks for Approved versions only, so a pending-only group lists nothing.
        for name in ('pending only', 'none'):
            with self.subTest(case=name):
                self.registry_refused(StubRegistry(approved=[]), 'Exactly one Approved model version.*found 0')

    def test_two_approved_versions_are_refused(self):
        second = REGISTRY_ARN[:-1] + '2'
        self.registry_refused(StubRegistry(approved=[registry_summary(), registry_summary(second)]), 'found 2')
        pages = [{'ModelPackageSummaryList': [registry_summary()], 'NextToken': 'next'},
                 {'ModelPackageSummaryList': [registry_summary(second)]}]
        self.registry_refused(StubRegistry(pages=pages), 'found 2')

    def test_an_endless_listing_is_refused(self):
        pages = [{'ModelPackageSummaryList': [], 'NextToken': 'next'}] * planner.MAX_REGISTRY_PAGES
        self.registry_refused(StubRegistry(pages=pages), 'did not end')

    def test_bad_metadata_is_refused(self):
        cases = {'missing': registry_detail(CustomerMetadataProperties=None),
                 'no artifact': registry_detail(CustomerMetadataProperties={'model_id': 'a'*64}),
                 'upper hex': registry_detail(model_id='A'*64),
                 'short artifact': registry_detail(artifact='e'*63)}
        for name, detail in cases.items():
            with self.subTest(case=name):
                self.registry_refused(StubRegistry(details={REGISTRY_ARN: detail}), 'lowercase SHA-256 hex')
        self.registry_refused(StubRegistry(details={REGISTRY_ARN: registry_detail(model_id='d'*64)}),
                              'differs from the pinned model reference')

    def test_wrong_group_status_or_version_is_refused(self):
        other = 'arn:aws:sagemaker:us-east-1:000000000000:model-package/other-group/1'
        self.registry_refused(StubRegistry(approved=[registry_summary(other, ModelPackageGroupName='other-group')]),
                              'not a version of the fbs-win-probability group')
        self.registry_refused(StubRegistry(approved=[registry_summary(ModelApprovalStatus='PendingManualApproval')]),
                              'not a version of the fbs-win-probability group')
        for change in ({'ModelPackageStatus': 'InProgress'}, {'ModelApprovalStatus': 'Rejected'},
                       {'ModelPackageVersion': 2}, {'ModelPackageGroupName': 'other-group'}):
            with self.subTest(change=change):
                self.registry_refused(StubRegistry(details={REGISTRY_ARN: registry_detail(**change)}),
                                      'not a completed Approved version')

    def test_lookup_errors_are_refused_without_details(self):
        errors = [ClientError({'Error': {'Code': code, 'Message': 'private detail'}}, 'ListModelPackages')
                  for code in ('AccessDeniedException', 'ThrottlingException', 'ValidationException')]
        errors += [EndpointConnectionError(endpoint_url='https://api.sagemaker.invalid'), RuntimeError('private detail')]
        for error in errors:
            for step in ('list', 'describe'):
                with self.subTest(error=type(error).__name__, step=step):
                    record = self.registry_refused(StubRegistry(error=(step, error)), 'Model registry lookup failed')
                    self.assertNotIn('private detail', record['refusal_reason'])
        self.registry_refused(StubRegistry(pages=[None]), 'malformed')

    def test_no_registry_client_is_refused(self):
        with self.assertRaisesRegex(planner.PlannerError, 'No model registry client'):
            planner.run(firing(), environ(), at('2026-11-30T17:00:00Z'), Mock(side_effect=AssertionError), self.logs.append)

    def test_real_botocore_registry_parameters(self):
        client = boto3.client('sagemaker', region_name='us-east-1', aws_access_key_id='synthetic',
                              aws_secret_access_key='synthetic', config=planner.CLIENT_CONFIG)
        with Stubber(client) as stub:
            stub.add_response('list_model_packages', {'ModelPackageSummaryList': [registry_summary()]},
                              {'ModelPackageGroupName': 'fbs-win-probability', 'ModelApprovalStatus': 'Approved',
                               'ModelPackageType': 'Versioned', 'MaxResults': 10})
            stub.add_response('describe_model_package', registry_detail(), {'ModelPackageName': REGISTRY_ARN})
            self.assertEqual(planner.registered_model(client, 'a'*64), expected_pin())
            stub.assert_no_pending_responses()


class HandlerTests(PlannerCase):
    def test_handler_creates_one_client_after_validation_and_logs_one_line(self):
        with (patch.dict(os.environ, environ(), clear=True),
              patch.object(planner, 'utcnow', return_value=at('2026-11-30T17:00:05Z')),
              patch.object(planner.boto3, 'client', side_effect=lambda service, config: {
                  'stepfunctions': StubStates(), 'sagemaker': StubRegistry()}[service]) as client,
              redirect_stdout(io.StringIO()) as output):
            result = planner.handler(firing(), None)
        self.assertEqual(client.call_args_list, [(('sagemaker',), {'config': planner.CLIENT_CONFIG}),
                                                 (('stepfunctions',), {'config': planner.CLIENT_CONFIG})])
        lines = output.getvalue().splitlines()
        self.assertEqual(len(lines), 1)
        record = json.loads(lines[0])
        self.assertEqual(set(record), set(planner.LOG_FIELDS))
        self.assertEqual(record, {
            'outcome': 'started', 'scheduled_time': '2026-11-30T17:00:00Z', 'schedule_arn': SCHEDULE,
            'scheduler_execution_id': 'd32c5kddcf5bb8c3', 'attempt': 1, 'label': None, 'week': 14,
            'run_token': 'fbs-sched-2026-w14', 'forecast_cutoff': '2026-11-30T17:45:00Z', 'model_package_version': 1,
            'request_sha256': result['request_sha256'], 'execution_arn': execution_arn('fbs-sched-2026-w14'),
            'refusal_reason': None})
        for value in ('a'*64, 'b'*64, 'c'*64, ARTIFACT, 'model-package', 'synthetic', 'manifest.json'):
            self.assertNotIn(value, lines[0])

    def test_refusal_log_never_echoes_unvalidated_values(self):
        _, line = self.refused(firing(secret='SECRET-VALUE'))
        self.assertNotIn('SECRET-VALUE', line)
        _, line = self.refused(firing(label='SECRET-LABEL'))
        self.assertNotIn('SECRET-LABEL', line)
        self.assertEqual(json.loads(line)['schedule_arn'], SCHEDULE)
        _, line = self.refused(firing(schedule_arn='arn:aws:iam::000000000000:role/SECRET-ROLE'))
        self.assertNotIn('SECRET-ROLE', line)


class InvalidInputTests(PlannerCase):
    def test_bad_timestamps_are_refused_before_any_client(self):
        for value in ('2026-11-30T17:00:00', '2026-11-30T12:00:00-05:00', '2026-11-30T17:00:00+00:00',
                      '2026-11-30T17:00:00z', '2026-11-30 17:00:00Z', '2026-11-30', '2026-11-31T17:00:00Z',
                      '2026-11-30T24:00:00Z', '2026-11-30T17:00:60Z', '2026-11-30T17:00:00.1234567Z',
                      '٢٠٢٦-11-30T17:00:00Z', ' 2026-11-30T17:00:00Z', '2026-11-30T17:00:00Z\n',
                      'not-a-time', '', None, 1764522000, ['2026-11-30T17:00:00Z']):
            with self.subTest(value=value):
                self.assertIn('scheduled_time', self.refused(firing(value))[0])

    def test_missing_extra_and_malformed_event_fields_are_refused(self):
        for field in ('scheduled_time', 'schedule_arn', 'execution_id', 'attempt'):
            with self.subTest(missing=field):
                event = firing()
                del event[field]
                self.assertIn('Expected only', self.refused(event)[0])
        for event in (firing(extra=1), firing(previous_run=None), [], None, 'event', 7):
            with self.subTest(event=event):
                self.refused(event)
        for arn in ('arn:aws:scheduler:us-east-1:000000000000:schedule/other/fbs-weekly-planner-week14-proof',
                    'arn:aws:scheduler:us-east-1:000000000000:schedule/default/fbs-weekly-pipeline',
                    'arn:aws:states:us-east-1:000000000000:stateMachine:fbs-weekly-pipeline', '', None):
            with self.subTest(schedule_arn=arn):
                self.assertIn('schedule_arn', self.refused(firing(schedule_arn=arn))[0])
        for execution_id in ('', 'x'*129, 'a b', 'id\n', None, 7):
            with self.subTest(execution_id=execution_id):
                self.assertIn('execution_id', self.refused(firing(execution_id=execution_id))[0])
        for attempt in ('0', 0, True, '-1', 'one', '1.0', 1.0, '01', 187, None):
            with self.subTest(attempt=attempt):
                self.assertIn('attempt', self.refused(firing(attempt=attempt))[0])
        self.assertEqual(self.start(firing(attempt=3))['state'], 'started')

    def test_bad_pinned_values_and_state_machine_are_refused_before_any_client(self):
        def changed(edit):
            pinned = synthetic_pinned()
            edit(pinned)
            return environ(pinned)
        cases = {
            'missing key': changed(lambda p: p.pop('model_reference')),
            'extra key': changed(lambda p: p.update(week=14)),
            'previous_run null': changed(lambda p: p.update(previous_run=None)),
            'previous_run object': changed(lambda p: p.update(previous_run={'run_token_sha256': 'a'*64, 'summary_sha256': 'b'*64})),
            'per-week token': changed(lambda p: p.update(run_token='fbs-sched-2026-w14')),
            'schema 2': changed(lambda p: p.update(schema_version=2)),
            'schema bool': changed(lambda p: p.update(schema_version=True)),
            'season 2027': changed(lambda p: p.update(season=2027)),
            'season float': changed(lambda p: p.update(season=2026.0)),
            'season text': changed(lambda p: p.update(season='2026')),
            'demo false': changed(lambda p: p.update(allow_retrospective_demo=False)),
            'demo int': changed(lambda p: p.update(allow_retrospective_demo=1)),
            'four sources': changed(lambda p: p['history_sources'].pop()),
            'six sources': changed(lambda p: p['history_sources'].append(dict(p['history_sources'][0]))),
            'reordered': changed(lambda p: p['history_sources'].reverse()),
            'source extra': changed(lambda p: p['history_sources'][0].update(week=1)),
            'source missing receipt': changed(lambda p: p['history_sources'][0].pop('capture_receipt_sha256')),
            'uppercase hex': changed(lambda p: p['history_sources'][1].update(raw_sha256='A'*64)),
            'short hex': changed(lambda p: p['history_sources'][2].update(manifest_sha256='a'*63)),
            'non-hex': changed(lambda p: p['history_sources'][3].update(capture_token_sha256='g'*64)),
            'manifest path': changed(lambda p: p['history_sources'][4].update(manifest_name='raw/x.manifest.json')),
            'model extra': changed(lambda p: p['model_reference'].update(mode='saved_sample')),
            'model bad hex': changed(lambda p: p['model_reference'].update(model_id='latest')),
            'not json': dict(environ(), PINNED_REQUEST='not json'),
            'json array': dict(environ(), PINNED_REQUEST='[]'),
            'nan': dict(environ(), PINNED_REQUEST=environ()['PINNED_REQUEST'].replace('"season": 2026', '"season": NaN')),
            'duplicate key': dict(environ(), PINNED_REQUEST='{"season": 2026, ' + environ()['PINNED_REQUEST'][1:]),
            'missing pins': {'STATE_MACHINE_ARN': MACHINE},
            'missing machine': {'PINNED_REQUEST': environ()['PINNED_REQUEST']},
            'other machine': environ(machine=MACHINE + '-other'),
            'execution arn': environ(machine=execution_arn('fbs-sched-2026-w14')),
            'other service': environ(machine='arn:aws:lambda:us-east-1:000000000000:function:fbs-weekly-pipeline'),
        }
        for name, env in cases.items():
            with self.subTest(case=name):
                self.refused(env=env)
        self.assertEqual(self.start(env=environ())['state'], 'started')


if __name__ == '__main__':
    unittest.main()
