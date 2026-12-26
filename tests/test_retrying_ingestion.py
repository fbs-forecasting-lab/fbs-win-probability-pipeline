"""Offline checks for the ingestion entry point: one bounded retry, safe reasons, unchanged claims and timing."""

from datetime import datetime
import json
import os
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

import requests

from src.ingestion import cfbd
from src.pipeline import cloud_ingestion as cloud, cloud_results, cloud_weekly, retrying_ingestion as entry
from src.pipeline.run_contract import validate
from tests.test_cloud_ingestion import AtomicS3
from tests.test_dataset import game
from tests.test_ingestion import response

ROOT = Path(__file__).resolve().parents[1]
KEY = 'synthetic-secret-value'
SECRET_ARN = 'arn:aws:secretsmanager:us-east-1:000000000000:secret:synthetic'


def template(name):
    return json.loads((ROOT / 'infra' / name).read_text())['Resources']


def lambda_context(seconds):
    return Mock(get_remaining_time_in_millis=Mock(return_value=seconds * 1000))


class RetryingIngestionTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch('requests.sessions.Session.request', side_effect=AssertionError('No network')))
        self.enterContext(patch('botocore.httpsession.URLLib3Session.send', side_effect=AssertionError('No AWS')))
        self.http = self.enterContext(patch.object(cfbd.requests, 'get'))
        self.sleep = self.enterContext(patch.object(cfbd.time, 'sleep'))
        self.client = AtomicS3()
        self.secrets = Mock()
        self.secrets.get_secret_value.return_value = {'SecretString': KEY}
        self.enterContext(patch.object(entry.boto3, 'client', side_effect=self.make_client))
        self.enterContext(patch.dict(os.environ, {'FBS_S3_BUCKET': 'course-project-bucket', 'FBS_S3_PREFIX': 'project',
                                                  'CFBD_SECRET_ARN': SECRET_ARN}))
        self.event = {'schema_version': 1, 'season': 2026, 'week': 5, 'idempotency_token': 'take-0001'}

    def make_client(self, name, config):
        self.assertIs(config, cloud.CLIENT_CONFIG)
        return {'s3': self.client, 'secretsmanager': self.secrets}[name]

    def good(self):
        return response([game(2026, week=5)])

    def invoke(self, context=None, event=None):
        """Run the handler and return its receipt with the lines it logged."""
        with self.assertLogs('src.pipeline', 'INFO') as logs:
            result = entry.handler(event or self.event, context or lambda_context(180))
        return result, [r.getMessage() for r in logs.records]

    def stored(self, name):
        key = f'project/cloud-ingestion/runs/{validate(self.event)[1]}/{name}.json'
        return json.loads(self.client.objects[key]) if key in self.client.objects else None

    def test_one_slow_answer_is_retried_and_only_the_saved_response_is_published(self):
        self.http.side_effect = [requests.ReadTimeout('SECRET detail'), self.good()]
        result, lines = self.invoke()
        self.assertEqual(result['state'], 'completed', result)
        self.assertEqual(self.http.call_count, 2)
        self.sleep.assert_called_once_with(1.0)
        self.assertEqual(self.stored('complete'), result)
        self.assertIsNone(self.stored('failure'))
        outcome = [line for line in lines if line.startswith('cfbd_fetch outcome=')]
        self.assertEqual(len(outcome), 1)
        self.assertRegex(outcome[0], r'^cfbd_fetch outcome=succeeded elapsed_seconds=\d+\.\d max_attempts=2$')

    def test_two_failures_stop_with_the_unchanged_failure_receipt(self):
        self.http.side_effect = requests.ReadTimeout('SECRET detail')
        result, lines = self.invoke()
        self.assertEqual((result['state'], result['stage'], self.http.call_count), ('failed', 'cfbd_fetch', 2))
        # The stored failure is what the wrapped capture already wrote: the stage, and no reason.
        self.assertEqual(self.stored('failure'), result | {'failed_at': self.stored('failure')['failed_at']})
        self.assertNotIn('reason', self.stored('failure'))
        self.assertRegex(lines[-1], r'^cfbd_fetch outcome=failed elapsed_seconds=\d+\.\d max_attempts=2 reason=timeout$')

    def test_reasons_come_from_the_real_client_and_say_nothing_private(self):
        def http(status, **headers):
            return lambda: response(raw=b'BODY-PRIVATE', status=status, headers=headers)
        cases = [  # answer, logged reason, HTTP requests made
            (lambda: requests.ConnectTimeout('SECRET'), 'timeout', 2),
            (lambda: requests.ConnectionError('SECRET'), 'connection', 2),
            (http(429), 'http_429', 2), (http(500), 'http_500', 2), (http(503), 'http_503', 2),
            (http(401), 'http_401', 1), (http(403), 'http_403', 1), (http(404), 'http_404', 1),
            (http(302), 'http_302', 1), (http(200), 'other', 1),
            (lambda: requests.exceptions.InvalidHeader('SECRET'), 'other', 1),
            # fetch_games drops the status when CFBD asks for more than 30 seconds, so the reason is other.
            (http(429, **{'Retry-After': '31'}), 'other', 1)]
        for number, (answer, reason, calls) in enumerate(cases):
            with self.subTest(number=number, reason=reason):
                self.http.reset_mock(side_effect=True)
                self.http.side_effect = lambda *a, **k: self.raise_or_return(answer())
                self.event['idempotency_token'] = f'take-reason-{number:02}'
                result, lines = self.invoke()
                self.assertEqual((result['state'], self.http.call_count), ('failed', calls))
                self.assertEqual(sum(line.startswith('cfbd_fetch outcome=') for line in lines), 1)
                self.assertTrue(lines[-1].endswith(f' reason={reason}'), lines[-1])
                text = '\n'.join(lines) + json.dumps(result)
                for private in (KEY, 'SECRET', 'PRIVATE', 'Bearer', 'http://', 'https://', 'seasonType', 'take-reason'):
                    self.assertNotIn(private, text)

    @staticmethod
    def raise_or_return(value):
        if isinstance(value, Exception):
            raise value
        return value

    def test_an_unexpected_error_or_lookalike_text_is_other(self):
        self.assertEqual(entry.failure_reason(ValueError('CFBD HTTP 503: server error')), 'other')
        self.assertEqual(entry.failure_reason(cfbd.CFBDError('CFBD HTTP 5030: x')), 'other')
        self.assertEqual(entry.failure_reason(cfbd.CFBDError('secret CFBD HTTP 503: x')), 'other')

    def test_the_original_exception_is_raised_again(self):
        error = cfbd.CFBDError('CFBD connection failed; stopped after 2 attempts.')
        with patch.object(cfbd, 'fetch_games', side_effect=error), self.assertLogs(entry.LOGGER, 'WARNING'):
            with self.assertRaises(cfbd.CFBDError) as raised:
                entry.make_fetch()(2026, 5, api_key=KEY, max_attempts=1)
        self.assertIs(raised.exception, error)

    def test_a_claimed_token_is_never_fetched_again_by_a_later_invocation(self):
        self.http.side_effect = requests.ReadTimeout()
        self.invoke()
        failed = dict(self.client.objects)
        self.http.reset_mock(side_effect=True)
        self.secrets.reset_mock()
        self.http.return_value = self.good()
        for _ in range(2):
            self.assertEqual(entry.handler(self.event, lambda_context(180))['state'], 'failed')
        # An invocation killed mid-fetch leaves only its claim; that token is not fetched again either.
        for name in list(self.client.objects):
            if name.endswith('failure.json'):
                del self.client.objects[name]
        self.assertIn(entry.handler(self.event, lambda_context(180))['state'], ('in_progress', 'interrupted'))
        self.http.assert_not_called()
        self.secrets.get_secret_value.assert_not_called()
        self.assertEqual({k: v for k, v in failed.items() if not k.endswith('failure.json')}, self.client.objects)

    def test_a_completed_token_is_replayed_without_a_fetch(self):
        self.http.return_value = self.good()
        first, _ = self.invoke()
        self.assertEqual(entry.handler(self.event, lambda_context(180)), first)
        self.assertEqual(self.http.call_count, 1)

    def test_postseason_type_reaches_cfbd(self):
        self.http.return_value = response([])
        event = {'schema_version': 1, 'season': 2026, 'week': 1, 'season_type': 'postseason', 'idempotency_token': 'take-0002'}
        self.invoke(event=event)
        self.assertEqual(self.http.call_args.kwargs['params'],
                         {'year': 2026, 'seasonType': 'postseason', 'classification': 'fbs', 'week': 1})

    def test_bad_request_or_configuration_starts_nothing(self):
        for event, environment in (({}, {}), (self.event, {'CFBD_SECRET_ARN': 'PRIVATE'}), (self.event, {'FBS_S3_BUCKET': ''})):
            with self.subTest(event=event, environment=environment), patch.dict(os.environ, environment):
                result = entry.handler(event, None)
                self.assertEqual(result, cloud.handler(event, None))  # the same receipt as the wrapped handler
                self.assertEqual((result['state'], result['stage']), ('failed', 'request_or_configuration'))
        self.http.assert_not_called()
        self.assertEqual(self.client.objects, {})

    def test_worst_case_fits_the_lambda_the_claim_and_both_callers(self):
        clock = [0.0]
        def slow(*args, **kwargs):
            self.assertEqual(kwargs['timeout'], cfbd.TIMEOUT)
            clock[0] += sum(kwargs['timeout'])
            return response(raw=b'', status=503, headers={'Retry-After': str(cfbd.MAX_RETRY_DELAY)})
        self.http.side_effect = slow
        self.sleep.side_effect = lambda seconds: clock.__setitem__(0, clock[0] + seconds)
        with patch.object(entry, 'time', Mock(monotonic=lambda: clock[0])):
            _, lines = self.invoke()
        self.assertEqual(clock[0], entry.WORST_FETCH_SECONDS)
        self.assertEqual(entry.WORST_FETCH_SECONDS, 100)
        self.assertIn('elapsed_seconds=100.0 ', lines[-1])

        limit = template('cloud-ingestion.yaml')['Ingestion']['Properties']['Timeout']
        self.assertEqual(limit, 180)
        self.assertLessEqual(entry.WORST_FETCH_SECONDS + entry.PUBLISH_RESERVE_SECONDS, limit)
        claim = self.stored('claim')
        seconds = (datetime.fromisoformat(claim['deadline_at']) - datetime.fromisoformat(claim['started_at'])).total_seconds()
        self.assertEqual(seconds, 210)
        self.assertLess(limit, seconds)  # Lambda stops the fetch owner before its claim can look interrupted
        # Each caller waits longer than the ingestion Lambda can run, and can still finish its own work.
        self.assertLess(limit, cloud_results.CLIENT_CONFIG.read_timeout)
        self.assertLess(limit, cloud_weekly.CLIENT_CONFIG.read_timeout)
        self.assertLess(limit, template('cloud-weekly.yaml')['Weekly']['Properties']['Timeout'])
        self.assertLess(len(cloud_results.results.WINDOWS) * limit, template('cloud-results.yaml')['Results']['Properties']['Timeout'])

    def test_a_late_start_falls_back_to_one_attempt(self):
        self.http.side_effect = requests.ReadTimeout()
        for number, (seconds, calls) in enumerate(((140, 2), (139.9, 1))):
            with self.subTest(seconds=seconds):
                self.http.reset_mock()
                self.event['idempotency_token'] = f'take-late-{number}'
                _, lines = self.invoke(lambda_context(seconds))
                self.assertEqual(self.http.call_count, calls)
                self.assertIn(f'max_attempts={calls} ', lines[-1])


if __name__ == '__main__':
    unittest.main()
