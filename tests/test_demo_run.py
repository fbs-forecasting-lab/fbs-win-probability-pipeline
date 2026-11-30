"""Offline checks for the live-demo module and notebook: request, start, watch, redaction, results, notebook."""

from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import re
import unittest
from unittest.mock import Mock, patch

from botocore.exceptions import ClientError, ReadTimeoutError

from src.pipeline import cloud_weekly, demo_run, weekly_contract, weekly_planner as planner
from src.pipeline.run_contract import ContractError, digest
from tests import test_cloud_weekly as weekly_fixture
from tests import test_weekly_planner as planner_fixture

ROOT = Path(__file__).resolve().parents[1]
NOTEBOOK = ROOT / 'notebooks' / 'demo' / 'weekly_cloud_demo.ipynb'
MACHINE = planner_fixture.MACHINE
NOW = datetime(2026, 11, 30, 19, 15, 42, tzinfo=timezone.utc)
TOKEN = 'fbs-demo-2026-w14-20261130t1915z'
BUCKET, PREFIX, ACCOUNT = 'fictional-course-bucket', 'fictional-prefix', '123456789012'
SETTINGS = {'FBS_S3_BUCKET': BUCKET, 'FBS_S3_PREFIX': PREFIX, 'FBS_S3_REGION': 'us-east-1', 'FBS_AWS_PROFILE': None}
SENSITIVE = re.compile(r'arn:aws|s3://|(?<![0-9])[0-9]{12}(?![0-9])|' + BUCKET + '|' + PREFIX)
T0 = datetime(2026, 11, 30, 19, 15, 50, tzinfo=timezone.utc)


def client_error(code, message='private detail'):
    return ClientError({'Error': {'Code': code, 'Message': message}}, 'Operation')


def request(now=NOW):
    return demo_run.build_demo_request(now, planner_fixture.synthetic_pinned())


def event(number, kind, seconds, **details):
    return {'id': number, 'type': kind, 'timestamp': T0 + timedelta(seconds=seconds), **details}


def advance(number, seconds, progress):
    """An Advance TaskStateExited event whose full state carries private-looking values."""
    state = {'request': {'run_token': TOKEN, 'bucket_hint': f's3://{BUCKET}/{PREFIX}/weekly'},
             'polls': 1, 'progress': progress}
    return event(number, 'TaskStateExited', seconds,
                 stateExitedEventDetails={'name': 'Advance', 'output': json.dumps(state)})


def started_events():
    arn = f'arn:aws:lambda:us-east-1:{ACCOUNT}:function:fbs-weekly-pipeline'
    return [event(1, 'ExecutionStarted', 0, executionStartedEventDetails={'input': f'{{"bucket": "{BUCKET}"}}'}),
            event(2, 'TaskStateEntered', 0, stateEnteredEventDetails={'name': 'Advance', 'input': PREFIX}),
            event(3, 'LambdaFunctionScheduled', 0, lambdaFunctionScheduledEventDetails={'resource': arn})]


def success_events():
    summary = {'state': 'withheld', 'prediction_count': 9, 'workflow_completed': True,
               'artifact_sha256': {f'{PREFIX}/weekly/runs/{"a" * 64}/complete.json': 'b' * 64},
               'execution': f'arn:aws:states:us-east-1:{ACCOUNT}:execution:fbs-weekly-pipeline:{TOKEN}'}
    return [*started_events(),
            advance(4, 12, {'state': 'pending', 'pending_stage': 'preparation', 'run_id': 'c' * 64}),
            advance(5, 45, {'state': 'pending', 'pending_stage': 'inference', 'run_id': 'c' * 64}),
            advance(6, 60, {'state': 'pending', 'pending_stage': 'summary', 'run_id': 'c' * 64}),
            advance(7, 85, summary),
            event(8, 'ExecutionSucceeded', 88, executionSucceededEventDetails={'output': json.dumps(summary)})]


class StubSfn(planner_fixture.StubStates):
    """The planner's Step Functions stub plus DescribeExecution and a scripted GetExecutionHistory."""

    def __init__(self, existing=(), describe_error=None, pages=None, error=None, arn=None):
        super().__init__(error)
        self.existing, self.describe_error, self.arn = set(existing), describe_error, arn
        self.pages, self.described, self.history_calls = list(pages or [[]]), [], []

    def describe_execution(self, executionArn):
        self.described.append(executionArn)
        if self.describe_error is not None:
            raise self.describe_error
        if executionArn.rsplit(':', 1)[1] in self.existing:
            return {'executionArn': executionArn, 'status': 'SUCCEEDED'}
        raise client_error('ExecutionDoesNotExist', 'Execution does not exist: ' + executionArn)

    def start_execution(self, **kwargs):
        response = super().start_execution(**kwargs)
        return dict(response, executionArn=self.arn) if self.arn else response

    def get_execution_history(self, **kwargs):
        self.history_calls.append(kwargs)
        page = self.pages.pop(0) if len(self.pages) > 1 else self.pages[0]
        if isinstance(page, Exception):
            raise page
        return {'events': page}


def forecasts_fixture():
    games = [{'kickoff_utc': None, 'kickoff_et': 'Fri Dec 4, 6:00 PM', 'away_team': 'Away State',
              'home_team': 'Home Tech', 'neutral_site': False, 'home_win_probability': 0.734},
             {'kickoff_utc': None, 'kickoff_et': 'Sat Dec 5, 12:00 PM', 'away_team': 'North Plains',
              'home_team': 'Lakeside', 'neutral_site': True, 'home_win_probability': 0.41}]
    excluded = [{'kickoff_utc': None, 'kickoff_et': 'Sat Dec 5, 3:30 PM', 'away_team': 'Prairie State',
                 'home_team': 'Mesa', 'reasons': ['Away team has no 2025 FBS history']}]
    return demo_run.Forecasts(games, excluded, 69)


class OfflineCase(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch('requests.sessions.Session.request', side_effect=AssertionError('No HTTP')))
        self.enterContext(patch('botocore.httpsession.URLLib3Session.send', side_effect=AssertionError('No AWS')))
        self.enterContext(patch.object(demo_run, '_protected', set()))

    def assertClean(self, text):
        self.assertIsNone(SENSITIVE.search(text), text)


class RequestTests(OfflineCase):
    def test_request_passes_the_existing_contract_and_matches_the_planner_except_tokens(self):
        with patch.object(demo_run.weekly_contract, 'validate', wraps=weekly_contract.validate) as validate:
            built = request()
        validate.assert_called_once_with(built)
        self.assertEqual(built['run_token'], TOKEN)
        self.assertEqual(built['scoring_source'], {'mode': 'capture', 'capture_token': TOKEN + '-capture'})
        self.assertEqual(built['forecast_cutoff'], '2026-11-30T20:00:00Z')
        self.assertEqual((built['week'], built['previous_run'], built['allow_retrospective_demo']), (14, None, True))
        weekly_contract.validate(built)
        _, _, body = planner.plan(planner_fixture.firing('2026-11-30T19:15:00Z'), planner_fixture.environ(),
                                  planner_fixture.at('2026-11-30T19:15:00Z'), dict.fromkeys(planner.LOG_FIELDS))
        scheduled = json.loads(body)
        for key in ('run_token', 'scoring_source'):
            scheduled.pop(key), built.pop(key)
        self.assertEqual(built, scheduled)

    def test_token_is_marked_as_a_demo_and_fits_execution_names(self):
        token = request()['run_token']
        self.assertIn('demo', token)
        self.assertFalse(token.startswith('fbs-sched-'))
        self.assertTrue(re.fullmatch(planner.TOKEN, token) and re.fullmatch(planner.TOKEN, token + '-capture'))
        self.assertLessEqual(len(token), planner.MAX_EXECUTION_NAME)
        self.assertEqual(request(NOW.replace(second=0))['run_token'], token)

    def test_refuses_times_outside_the_planner_week_14_window(self):
        for text in ('2026-11-30T07:59:59Z', '2026-12-07T08:00:00Z', '2026-12-08T12:00:00Z', '2026-11-23T17:00:00Z'):
            with self.subTest(text), self.assertRaises(demo_run.DemoError):
                request(planner_fixture.at(text))
        self.assertEqual(request(planner_fixture.at('2026-11-30T08:00:00Z'))['forecast_cutoff'], '2026-11-30T08:45:00Z')

    def test_refuses_a_cutoff_after_week_14_ends(self):
        with self.assertRaises(demo_run.DemoError):
            request(planner_fixture.at('2026-12-07T07:15:00Z'))
        self.assertEqual(request(planner_fixture.at('2026-12-07T07:14:59Z'))['forecast_cutoff'], '2026-12-07T07:59:00Z')

    def test_refuses_a_naive_clock_and_bad_pinned_values(self):
        with self.assertRaises(demo_run.DemoError):
            demo_run.build_demo_request(datetime(2026, 11, 30, 19), planner_fixture.synthetic_pinned())
        for change in ({'previous_run': None}, {'season': 2025}, {'history_sources': []}):
            with self.subTest(change), self.assertRaises(planner.PlannerError):
                demo_run.build_demo_request(NOW, dict(planner_fixture.synthetic_pinned(), **change))


class ReadPlannerTests(OfflineCase):
    def lam(self, environment=None):
        lam = Mock()
        lam.get_function_configuration.return_value = {
            'FunctionArn': f'arn:aws:lambda:us-east-1:{ACCOUNT}:function:fbs-weekly-planner',
            'Environment': {'Variables': planner_fixture.environ() if environment is None else environment}}
        return lam

    def test_reads_pinned_values_and_state_machine_with_one_read_only_call(self):
        lam = self.lam()
        self.assertEqual(demo_run.read_pinned(lam), planner_fixture.synthetic_pinned())
        lam.get_function_configuration.assert_called_once_with(FunctionName='fbs-weekly-planner')
        self.assertEqual([call[0] for call in lam.method_calls], ['get_function_configuration'])
        self.assertEqual(demo_run.read_planner(self.lam())[1], MACHINE)

    def test_refusals_never_echo_identities(self):
        lam = Mock()
        lam.get_function_configuration.side_effect = client_error('AccessDeniedException', 'denied ' + MACHINE)
        with self.assertRaises(demo_run.DemoError) as caught:
            demo_run.read_pinned(lam)
        self.assertIn('AccessDeniedException', str(caught.exception))
        self.assertClean(str(caught.exception))
        with self.assertRaises(planner.PlannerError):
            demo_run.read_pinned(self.lam(planner_fixture.environ(dict(planner_fixture.synthetic_pinned(), previous_run=None))))
        missing = Mock()
        missing.get_function_configuration.return_value = {'Environment': {'Error': {'ErrorCode': 'KMSAccessDenied'}}}
        with self.assertRaises(demo_run.DemoError):
            demo_run.read_pinned(missing)


class ConnectTests(OfflineCase):
    def test_dry_run_creates_no_session_or_client(self):
        factory = Mock(side_effect=AssertionError('No session in a dry run'))
        with patch.object(demo_run.boto3, 'Session', side_effect=AssertionError('No session')):
            demo = demo_run.connect(False, settings=SETTINGS, session_factory=factory)
        factory.assert_not_called()
        self.assertEqual((demo.live, demo.region, demo.sfn, demo.lam, demo.store.client), (False, 'us-east-1', None, None, None))
        self.assertEqual(demo_run.redact(f'{BUCKET}/{PREFIX}'), '[hidden]/[hidden]')
        self.assertClean(repr(demo))

    def test_live_connect_creates_one_attempt_clients_and_reads_the_planner(self):
        session = Mock()
        lam = ReadPlannerTests.lam(self)
        session.client.side_effect = lambda service, config: {'lambda': lam}.get(service, Mock(name=service))
        factory = Mock(return_value=session)
        demo = demo_run.connect(True, settings=dict(SETTINGS, FBS_AWS_PROFILE='course'), session_factory=factory)
        factory.assert_called_once_with(profile_name='course', region_name='us-east-1')
        configs = {call.args[0]: call.kwargs['config'] for call in session.client.call_args_list}
        self.assertEqual(set(configs), {'s3', 'stepfunctions', 'lambda'})
        for service in ('stepfunctions', 'lambda'):
            self.assertEqual(configs[service].retries['total_max_attempts'], 1)
        self.assertEqual((demo.pinned, demo.state_machine_arn), (planner_fixture.synthetic_pinned(), MACHINE))
        self.assertClean(repr(demo))

    def test_refuses_another_region_or_missing_settings(self):
        with self.assertRaises(demo_run.DemoError):
            demo_run.connect(False, settings=dict(SETTINGS, FBS_S3_REGION='us-west-2'))
        with self.assertRaises(demo_run.DemoError):
            demo_run.connect(False, settings=dict(SETTINGS, FBS_S3_BUCKET=None))


class StartTests(OfflineCase):
    def test_sends_exactly_one_start_named_after_the_run_token(self):
        sfn, built = StubSfn(), request()
        run = demo_run.start_demo(sfn, MACHINE, built)
        self.assertEqual(len(sfn.calls), 1)
        self.assertEqual(sfn.calls[0], {'stateMachineArn': MACHINE, 'name': TOKEN, 'input': planner.encode(built).decode()})
        self.assertEqual(sfn.described, [planner_fixture.execution_arn(TOKEN)])
        self.assertEqual(run.execution_arn, planner_fixture.execution_arn(TOKEN))
        self.assertEqual((run.name, run.request), (TOKEN, built))
        self.assertClean(repr(run))

    def test_refuses_a_duplicate_name_without_starting(self):
        sfn = StubSfn(existing={TOKEN})
        with self.assertRaises(demo_run.DemoError) as caught:
            demo_run.start_demo(sfn, MACHINE, request())
        self.assertEqual(sfn.calls, [])
        self.assertIn(TOKEN, str(caught.exception))
        self.assertClean(str(caught.exception))

    def test_refuses_when_the_existing_run_check_fails(self):
        for error in (client_error('AccessDeniedException', 'denied ' + MACHINE), ReadTimeoutError(endpoint_url='x')):
            sfn = StubSfn(describe_error=error)
            with self.subTest(type(error).__name__), self.assertRaises(demo_run.DemoError) as caught:
                demo_run.start_demo(sfn, MACHINE, request())
            self.assertEqual(sfn.calls, [])
            self.assertClean(str(caught.exception))

    def test_start_errors_and_odd_responses_are_reported_without_identities(self):
        sfn = StubSfn(error=client_error('ExecutionLimitExceeded', 'limit for ' + MACHINE))
        with self.assertRaises(demo_run.DemoError) as caught:
            demo_run.start_demo(sfn, MACHINE, request())
        self.assertEqual(len(sfn.calls), 1)
        self.assertIn('ExecutionLimitExceeded', str(caught.exception))
        self.assertClean(str(caught.exception))
        with self.assertRaises(demo_run.DemoError):
            demo_run.start_demo(StubSfn(arn=MACHINE + ':other'), MACHINE, request())

    def test_refuses_non_demo_requests_and_other_state_machines(self):
        scheduled = json.loads(planner.plan(planner_fixture.firing(), planner_fixture.environ(),
                                            planner_fixture.at('2026-11-30T17:00:00Z'),
                                            dict.fromkeys(planner.LOG_FIELDS))[2])
        sfn = StubSfn()
        with self.assertRaises(demo_run.DemoError):
            demo_run.start_demo(sfn, MACHINE, scheduled)
        with self.assertRaises(planner.PlannerError):
            demo_run.start_demo(sfn, MACHINE.replace('fbs-weekly-pipeline', 'other-machine'), request())
        with self.assertRaises(ContractError):
            demo_run.start_demo(sfn, MACHINE, dict(request(), week=0))
        self.assertEqual((sfn.calls, sfn.described), ([], []))


class WatchTests(OfflineCase):
    def setUp(self):
        super().setUp()
        demo_run.protect(BUCKET, PREFIX)

    def watch(self, pages, **kwargs):
        sfn, sleep = StubSfn(pages=pages), Mock()
        lines = list(demo_run.watch(sfn, planner_fixture.execution_arn(TOKEN), 3, sleep=sleep, **kwargs))
        return lines, sfn, sleep

    def test_success_shows_each_stage_and_the_final_status(self):
        events = success_events()
        lines, sfn, sleep = self.watch([events[:4], events])
        self.assertEqual([line.split()[0] for line in lines], ['Running', 'Capture', 'Prepare', 'Score', 'Store', 'Succeeded'])
        self.assertTrue(all('✓' in line for line in lines[1:5]))
        self.assertRegex(lines[1], r'Capture +✓ +12 s')
        self.assertIn('9 forecasts', lines[4])
        self.assertEqual(lines[-1], 'Succeeded in 88 s')
        sleep.assert_called_once_with(3)
        self.assertEqual(len(sfn.history_calls), 2)
        self.assertTrue(all(call['includeExecutionData'] for call in sfn.history_calls))
        self.assertClean('\n'.join(lines))

    def test_output_never_contains_arns_accounts_bucket_or_prefix_even_without_masking(self):
        with patch.object(demo_run, '_protected', set()):
            lines, _, _ = self.watch([success_events()])
        self.assertClean('\n'.join(lines))

    def test_failure_names_the_stage_and_error_code_but_not_the_cause(self):
        cause = f'bucket {BUCKET} under {PREFIX} at arn:aws:states:us-east-1:{ACCOUNT}:execution:x'
        events = [*started_events(),
                  advance(4, 12, {'state': 'pending', 'pending_stage': 'preparation'}),
                  advance(5, 30, {'state': 'failed', 'stage': 'preparation', 'message': cause}),
                  event(6, 'ExecutionFailed', 31, executionFailedEventDetails={'error': 'WeeklyStageFailed', 'cause': cause})]
        lines, _, _ = self.watch([events])
        self.assertRegex(lines[2], r'Prepare +✗ +30 s')
        self.assertEqual(lines[-1], 'Failed in 31 s (WeeklyStageFailed)')
        self.assertClean('\n'.join(lines))

    def test_repeated_waiting_polls_add_one_line(self):
        waiting = {'state': 'pending', 'pending_stage': 'ingestion'}
        events = [*started_events(), advance(4, 5, waiting), advance(5, 25, waiting),
                  advance(6, 45, {'state': 'pending', 'pending_stage': 'preparation'}),
                  event(7, 'ExecutionAborted', 50)]
        lines, _, _ = self.watch([events])
        self.assertEqual([line.split()[:2] for line in lines[1:3]], [['Capture', '…'], ['Capture', '✓']])
        self.assertEqual(lines[-1], 'Stopped in 50 s')

    def test_brief_read_errors_are_tolerated_and_persistent_ones_stop_cleanly(self):
        denied = client_error('ThrottlingException', 'slow down ' + MACHINE)
        lines, _, sleep = self.watch([denied, denied, success_events()])
        self.assertEqual(lines[-1], 'Succeeded in 88 s')
        self.assertEqual(sleep.call_count, 2)
        with self.assertRaises(demo_run.DemoError) as caught:
            self.watch([denied, denied, denied])
        self.assertIn('ThrottlingException', str(caught.exception))
        self.assertClean(str(caught.exception))

    def test_stops_watching_after_the_limit(self):
        clock = Mock(side_effect=[0, 10, 2000])
        lines, _, _ = self.watch([started_events()], clock=clock, limit_seconds=1900)
        self.assertEqual(lines[-1], 'Still running after 1900 s; check the run by name later.')


class RedactTests(OfflineCase):
    def test_masks_arns_accounts_keys_bucket_and_prefix(self):
        demo_run.protect(BUCKET, PREFIX)
        text = (f'arn:aws:states:us-east-1:{ACCOUNT}:execution:fbs-weekly-pipeline:{TOKEN} '
                f's3://{BUCKET}/{PREFIX}/weekly {BUCKET.upper()} account {ACCOUNT} 1234-5678-9012 '
                'AKIAABCDEFGHIJKLMNOP wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY ' + 'Q' * 120)
        masked = demo_run.redact(text)
        for secret in ('arn:', ACCOUNT, BUCKET, BUCKET.upper(), PREFIX, '1234-5678-9012', 'AKIA', 'EXAMPLEKEY', 'Q' * 20):
            self.assertNotIn(secret, masked)

    def test_leaves_ordinary_demo_text_alone(self):
        demo_run.protect(BUCKET, PREFIX)
        for text in ('Capture ✓    12 s   Week 14 schedule pulled from CFBD and saved', TOKEN, 'Game 401874049',
                     'Succeeded in 88 s', 'Forecast cutoff: Mon Nov 30, 3:00 PM ET', '1234567890123'):
            self.assertEqual(demo_run.redact(text), text)

    def test_display_helpers_redact_everything_they_show(self):
        demo_run.protect(BUCKET, PREFIX)
        output = io.StringIO()
        with redirect_stdout(output):
            demo_run.say(f'stored in {BUCKET}/{PREFIX} for {ACCOUNT}')
            frame = demo_run.games_frame(forecasts_fixture())
            frame.loc[0, 'Home'] = f'arn:aws:s3:::{BUCKET}'
            demo_run.show_table(frame)
        self.assertClean(output.getvalue())
        self.assertIn('[hidden]', output.getvalue())

    def test_guard_shows_one_safe_line_instead_of_a_traceback(self):
        for error, expected in ((client_error('AccessDenied', 'denied ' + MACHINE), 'AWS call failed (AccessDenied)'),
                                (KeyError(MACHINE), 'unexpected KeyError'),
                                (demo_run.DemoError('Nothing was started.'), 'Nothing was started.')):
            output = io.StringIO()
            with self.subTest(expected), redirect_stdout(output), self.assertRaises(demo_run.DemoStopped) as caught:
                with demo_run.guard('Start'):
                    raise error
            self.assertIn('Start stopped: ' + expected, str(caught.exception))
            self.assertIsNone(caught.exception.__cause__)
            self.assertEqual(caught.exception._render_traceback_(), ['Stopped: see the message above.'])
            self.assertClean(output.getvalue() + str(caught.exception))


class LoadForecastsTests(unittest.TestCase):
    """Runs the real weekly worker chain on the existing fake S3 fixture, then reads it back."""
    setUp = weekly_fixture.WeeklyTests.setUp
    capture = weekly_fixture.WeeklyTests.capture
    step = weekly_fixture.WeeklyTests.step
    finish = weekly_fixture.WeeklyTests.finish

    def base(self, event=None):
        return 'project/weekly/runs/' + digest((event or self.event)['run_token'].encode())

    def test_reads_scored_games_through_the_hash_checked_summary(self):
        summary = self.finish()
        with (patch.object(demo_run.cloud_weekly, 'checked_stage', wraps=cloud_weekly.checked_stage) as checked,
              patch.object(demo_run, 'verified_object', wraps=demo_run.verified_object) as verified):
            forecasts = demo_run.load_forecasts(self.store, self.event)
        base = self.base()
        checked.assert_called_once_with(self.store, base)
        self.assertEqual({call.args[1] for call in verified.call_args_list},
                         {base + '/inference/predictions.csv', base + '/preparation/rows.json',
                          base + '/preparation/eligibility.json'})
        self.assertEqual(forecasts.verified_files, len(summary['artifact_sha256']))
        stored = {row['game_id']: row for row in weekly_fixture.cloud.baseline.read_csv(
            self.client.objects[base + '/inference/predictions.csv'], weekly_fixture.cloud.baseline.PREDICTION_COLUMNS)}
        self.assertEqual([(g['away_team'], g['home_team'], g['neutral_site']) for g in forecasts.games],
                         [('Away', 'Home', False), ('Third', 'Home', True)])
        self.assertEqual([g['home_win_probability'] for g in forecasts.games],
                         [float(stored['202601']['home_win_probability']), float(stored['202602']['home_win_probability'])])
        self.assertEqual(forecasts.games[0]['kickoff_et'], 'Tue Sep 1, 12:00 PM')
        self.assertEqual(forecasts.excluded, [])

    def test_changed_stored_bytes_stop_the_read(self):
        self.finish()
        history = next(k for k in self.client.objects
                       if k.startswith('project/raw/cfbd/games/season=2021/') and not k.endswith('.manifest.json'))
        for key in (self.base() + '/inference/predictions.csv', history):
            original = self.client.objects[key]
            self.client.objects[key] = original + b' '
            with self.subTest(key), self.assertRaises(ContractError):
                demo_run.load_forecasts(self.store, self.event)
            self.client.objects[key] = original
        demo_run.load_forecasts(self.store, self.event)

    def test_refuses_a_run_without_a_summary_or_with_another_request(self):
        self.finish()
        with self.assertRaises(demo_run.DemoError):
            demo_run.load_forecasts(self.store, dict(self.event, run_token='weekly-test-unknown'))
        with self.assertRaises(demo_run.DemoError):
            demo_run.load_forecasts(self.store, dict(self.event, forecast_cutoff='2026-08-31T17:00:00Z'))

    def test_excluded_games_carry_plain_reasons(self):
        game = weekly_fixture.game
        rows = [game(2026, startTimeTBD=True), game(2026, 2, completed=True, homePoints=21, awayPoints=7),
                game(2026, 3, homeId=99), game(2026, 4, startDate='2026-08-31T18:00:00Z')]
        reference = self.capture(2026, 4, rows, 'fixture-exclusions')
        event = dict(self.event, scoring_source={'mode': 'reuse', 'source': reference})
        self.finish(event)
        forecasts = demo_run.load_forecasts(self.store, event)
        self.assertEqual(forecasts.games, [])
        reasons = [reason for item in forecasts.excluded for reason in item['reasons']]
        self.assertEqual(len(forecasts.excluded), 4)
        for expected in ('Game already played', 'Home team has no 2025 FBS history', 'Kicks off before the forecast cutoff'):
            self.assertIn(expected, reasons)
        self.assertTrue(any('TBD' in reason for reason in reasons))
        self.assertFalse(any('_' in reason for reason in reasons))


class ChartAndTableTests(OfflineCase):
    def test_tables_are_sorted_display_rows(self):
        frame = demo_run.games_frame(forecasts_fixture())
        self.assertEqual(list(frame.columns), ['Kickoff (ET)', 'Away', 'Home', 'Site', 'Home win'])
        self.assertEqual(frame['Home win'].tolist(), ['73%', '41%'])
        self.assertEqual(frame['Site'].tolist(), ['Home', 'Neutral'])
        self.assertEqual(demo_run.excluded_frame(forecasts_fixture())['Why it was excluded'].tolist(),
                         ['Away team has no 2025 FBS history'])

    def test_chart_has_one_bar_per_game_and_renders_a_png(self):
        figure = demo_run.probability_figure(forecasts_fixture())
        axes = figure.axes[0]
        self.assertEqual(len(axes.patches), 2)
        self.assertEqual([label.get_text() for label in axes.get_yticklabels()],
                         ['Away State at Home Tech', 'North Plains vs Lakeside (neutral)'])
        self.assertEqual(axes.get_xlim(), (0, 109))
        buffer = io.BytesIO()
        figure.savefig(buffer, format='png')
        self.assertTrue(buffer.getvalue().startswith(b'\x89PNG'))
        with redirect_stdout(io.StringIO()):
            self.assertIsNotNone(demo_run.show_chart(forecasts_fixture()))
            self.assertIsNone(demo_run.show_chart(demo_run.Forecasts([], [], 69)))


class NotebookTests(OfflineCase):
    def notebook(self):
        return json.loads(NOTEBOOK.read_text())

    def run_notebook(self, live=False, output=None):
        """Execute every code cell in order, as a kernel would, and return printed output and namespace."""
        namespace, output = {'__name__': '__main__'}, io.StringIO() if output is None else output
        self.addCleanup(os.chdir, os.getcwd())
        with redirect_stdout(output):
            for cell in self.notebook()['cells']:
                if cell['cell_type'] == 'code':
                    source = ''.join(cell['source'])
                    if live:
                        source = source.replace('RUN_LIVE = False', 'RUN_LIVE = True')
                    exec(compile(source, str(NOTEBOOK), 'exec'), namespace)
        return output.getvalue(), namespace

    def test_notebook_ships_as_a_dry_run_with_no_outputs_or_identities(self):
        notebook = self.notebook()
        code = [cell for cell in notebook['cells'] if cell['cell_type'] == 'code']
        self.assertTrue(all(cell['outputs'] == [] and cell['execution_count'] is None for cell in code))
        self.assertEqual(''.join(code[0]['source']).split('#')[0].strip(), 'RUN_LIVE = False')
        self.assertClean(NOTEBOOK.read_text())

    def test_dry_run_makes_no_client_calls(self):
        with (patch.object(demo_run.s3_storage, 'configuration', return_value=SETTINGS),
              patch.object(demo_run.boto3, 'Session', side_effect=AssertionError('No session')),
              patch.object(demo_run.boto3, 'client', side_effect=AssertionError('No client')),
              patch.object(demo_run, 'start_demo', side_effect=AssertionError('No start')),
              patch.object(demo_run, 'watch', side_effect=AssertionError('No watch')),
              patch.object(demo_run, 'load_forecasts', side_effect=AssertionError('No read'))):
            output, namespace = self.run_notebook()
        demo = namespace['demo']
        self.assertEqual((demo.live, demo.sfn, demo.lam, demo.store.client, demo.run), (False, None, None, None, None))
        for line in ('Dry run: settings loaded, no AWS connection made',
                     'Dry run: set RUN_LIVE = True to start a real AWS run',
                     'Dry run: no AWS run to watch', 'Dry run: no AWS results to show',
                     'Dry run: no chart without a real run'):
            self.assertIn(line, output)
        self.assertClean(output)

    def live_demo(self, sfn):
        demo_run.protect(BUCKET, PREFIX)
        store = cloud_weekly.WeeklyStore(None, BUCKET, PREFIX)
        return demo_run.Demo(True, 'us-east-1', store, sfn, None, planner_fixture.synthetic_pinned(), MACHINE)

    def test_live_path_against_stubs_starts_once_watches_and_shows_results(self):
        sfn = StubSfn(pages=[success_events()])
        demo = self.live_demo(sfn)
        with (patch.object(demo_run, 'connect', return_value=demo),
              patch.object(demo_run, 'utcnow', return_value=NOW),
              patch.object(demo_run, 'load_forecasts', return_value=forecasts_fixture()) as load,
              patch.object(demo_run, 'show_chart', wraps=demo_run.show_chart) as chart):
            output, _ = self.run_notebook(live=True)
        self.assertEqual(len(sfn.calls), 1)
        load.assert_called_once_with(demo.store, demo.run.request)
        chart.assert_called_once()
        for text in ('Connected (us-east-1)', f'Demo run: {TOKEN}', 'Forecast cutoff: Mon Nov 30, 3:00 PM ET',
                     'Started in AWS', 'Succeeded in 88 s', 'Home Tech', '2 games scored · 1 excluded',
                     'Away team has no 2025 FBS history'):
            self.assertIn(text, output)
        self.assertClean(output)

    def test_live_failure_stops_with_one_redacted_line(self):
        sfn = StubSfn(error=client_error('ServiceQuotaExceededException', 'quota for ' + MACHINE))
        with (patch.object(demo_run, 'connect', return_value=self.live_demo(sfn)),
              patch.object(demo_run, 'utcnow', return_value=NOW)):
            output = io.StringIO()
            with self.assertRaises(demo_run.DemoStopped):
                self.run_notebook(live=True, output=output)
        self.assertIn('Start stopped: StartExecution failed (ServiceQuotaExceededException)', output.getvalue())
        self.assertClean(output.getvalue())


if __name__ == '__main__':
    unittest.main()
