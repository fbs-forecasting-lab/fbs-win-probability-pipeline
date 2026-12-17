"""Offline postseason checks: CFBD query, capture contract, snapshot validation and weekly scoring."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from src.features import games
from src.ingestion import cfbd
from src.ingestion.cfbd import GamesResponse
from src.ingestion.storage import save_snapshot
from src.pipeline import cloud_weekly as cloud, weekly_contract as contract
from src.pipeline.cloud_ingestion import CloudS3Store, capture_run
from src.pipeline.run_contract import ContractError, digest, encode, validate
from tests import test_cloud_weekly
from tests.test_dataset import game
from tests.test_ingestion import TEST_KEY, response


def bowl(number=1, **changes):
    """A 2026 postseason FBS game; CFBD files every postseason game under week 1."""
    return game(2026, number, **({'week': 1, 'seasonType': 'postseason'} | changes))


class QueryTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(cfbd, 'load_dotenv'))
        self.http = self.enterContext(patch.object(cfbd.requests, 'get', return_value=response()))

    def test_postseason_sends_season_type_and_regular_default_is_unchanged(self):
        cfbd.fetch_games(2026, 1, api_key=TEST_KEY, season_type='postseason')
        self.assertEqual(self.http.call_args.kwargs['params'],
                         {'year': 2026, 'seasonType': 'postseason', 'classification': 'fbs', 'week': 1})
        cfbd.fetch_games(2026, 1, api_key=TEST_KEY)
        self.assertEqual(self.http.call_args.kwargs['params'],
                         {'year': 2026, 'seasonType': 'regular', 'classification': 'fbs', 'week': 1})
        self.assertEqual(list(self.http.call_args.kwargs['params']), ['year', 'seasonType', 'classification', 'week'])

    def test_unknown_season_type_is_refused_before_http(self):
        self.http.reset_mock()
        for value in ('both', 'Postseason', None, ''):
            with self.subTest(value=value), self.assertRaises(cfbd.CFBDError):
                cfbd.fetch_games(2026, 1, api_key=TEST_KEY, season_type=value)
        self.http.assert_not_called()


class CaptureContractTests(unittest.TestCase):
    base = {'schema_version': 1, 'season': 2026, 'week': 1, 'idempotency_token': 'capture-test-01'}

    def test_regular_request_is_unchanged_with_or_without_season_type(self):
        request, token_hash, request_hash = validate(self.base)
        self.assertEqual(request, {'schema_version': 1, 'season': 2026, 'week': 1, 'endpoint': 'cfbd/games',
                                   'season_type': 'regular', 'classification': 'fbs'})
        self.assertEqual(validate(dict(self.base, season_type='regular')), (request, token_hash, request_hash))

    def test_postseason_is_allowed_only_for_2026(self):
        request, _, request_hash = validate(dict(self.base, season_type='postseason'))
        self.assertEqual(request['season_type'], 'postseason')
        self.assertNotEqual(request_hash, validate(self.base)[2])
        for season in (2021, 2022, 2023, 2024, 2025, 2027):
            with self.subTest(season=season), self.assertRaisesRegex(ContractError, 'only for the 2026'):
                validate(dict(self.base, season=season, season_type='postseason'))
        for value in ('Postseason', 'both', None, 1):
            with self.subTest(value=value), self.assertRaises(ContractError):
                validate(dict(self.base, season_type=value))

    def test_weekly_contract_keeps_history_regular_and_one_regular_identity(self):
        event = {k: v for k, v in WeeklyFixture.event_template().items()}
        regular = contract.validate(event)
        self.assertNotIn('season_type', regular)
        self.assertEqual(contract.validate(dict(event, season_type='regular')), regular)
        post = contract.validate(dict(event, season_type='postseason'))
        self.assertEqual(post['season_type'], 'postseason')
        self.assertNotEqual(contract.identity(post), contract.identity(regular))
        with self.assertRaises(ContractError):
            contract.validate(dict(event, season_type='bowl'))
        self.assertNotIn('season_type', contract.capture_event(regular, 'capture-test-01'))
        self.assertEqual(contract.capture_event(post, 'capture-test-01')['season_type'], 'postseason')


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def snapshot(self, year, records, season_type='postseason', week=1):
        params = {'year': year, 'seasonType': season_type, 'classification': 'fbs', 'week': week}
        return save_snapshot(GamesResponse(json.dumps(records).encode(), params, '2026-12-17T23:00:00Z', 200), self.root/'raw')[1]

    def test_2026_postseason_snapshot_normalizes_and_neutral_sites_are_kept(self):
        manifest = self.snapshot(2026, [bowl(1), bowl(2, neutralSite=True), bowl(3, awayClassification='fcs')])
        directory = games.normalize_snapshot(manifest, self.root/'out')
        report = json.loads((directory/'quality_report.json').read_bytes())
        self.assertEqual(report['counts'], {'input': 3, 'retained': 2, 'excluded': 1, 'quarantined': 0})
        self.assertIn('2026,1,postseason', (directory/'games.csv').read_text())

    def test_history_postseason_snapshots_are_rejected(self):
        for year in range(2021, 2026):
            with self.subTest(year=year):
                manifest = self.snapshot(year, [game(year, week=1, seasonType='postseason')])
                with self.assertRaisesRegex(games.NormalizationError, 'only for the 2026'):
                    games.load_snapshot(manifest)

    def test_mixed_season_types_are_quarantined_with_distinct_reasons(self):
        manifest = self.snapshot(2026, [bowl(1, seasonType='regular')])
        directory = games.normalize_snapshot(manifest, self.root/'post')
        reasons = json.loads((directory/'exclusions.json').read_bytes())['quarantined'][0]['reasons']
        self.assertEqual(reasons, ['seasonType: must match the manifest postseason'])
        manifest = self.snapshot(2026, [game(2026, week=1, seasonType='postseason')], season_type='regular')
        directory = games.normalize_snapshot(manifest, self.root/'regular')
        reasons = json.loads((directory/'exclusions.json').read_bytes())['quarantined'][0]['reasons']
        self.assertEqual(reasons, ['seasonType: must match the manifest regular season'])


class WeeklyFixture(unittest.TestCase):
    """Reuse the weekly integration fixture (synthetic 2021-2026 captures, mocked saved model)."""
    setUp = test_cloud_weekly.WeeklyTests.setUp
    step = test_cloud_weekly.WeeklyTests.step
    finish = test_cloud_weekly.WeeklyTests.finish

    @staticmethod
    def event_template():
        ref = {'season': 2021, 'manifest_name': 'a'*32+'.manifest.json', 'raw_sha256': 'a'*64, 'manifest_sha256': 'b'*64,
               'capture_token_sha256': 'c'*64, 'capture_receipt_sha256': 'd'*64}
        return {'schema_version': 1, 'season': 2026, 'week': 1, 'forecast_cutoff': '2026-08-31T18:00:00Z',
                'run_token': 'weekly-test-01', 'history_sources': [dict(ref, season=y) for y in range(2021, 2026)],
                'model_reference': {'model_id': 'a'*64, 'training_token_sha256': 'b'*64, 'training_receipt_sha256': 'c'*64},
                'scoring_source': {'mode': 'capture', 'capture_token': 'capture-test-01'}, 'previous_run': None,
                'allow_retrospective_demo': True}

    def capture(self, year, week, rows, token, observed='2026-08-31T06:00:00Z', season_type='regular'):
        params = {'year': year, 'seasonType': season_type, 'classification': 'fbs'}
        event = {'schema_version': 1, 'season': year, 'idempotency_token': token}
        if year == 2026: params['week'] = week; event['week'] = week
        if season_type == 'postseason': event['season_type'] = 'postseason'
        result = capture_run(event, CloudS3Store(self.client, self.store.bucket, 'project'), lambda: 'synthetic-key',
                             fetch=lambda *a, **k: GamesResponse(json.dumps(rows).encode(), params, observed, 200))
        self.assertEqual(result['state'], 'completed', result)
        raw = self.client.objects['project/cloud-ingestion/runs/'+result['token_sha256']+'/complete.json']
        return {'season': year, 'manifest_name': result['manifest_key'].rsplit('/', 1)[1],
                'raw_sha256': result['raw_sha256'], 'manifest_sha256': result['manifest_sha256'],
                'capture_token_sha256': result['token_sha256'], 'capture_receipt_sha256': digest(raw)}

    def postseason_event(self, **changes):
        return dict(self.event, week=1, season_type='postseason', run_token='post-test-01', **changes)

    def eligibility(self, run_token):
        base = 'project/weekly/runs/'+digest(run_token.encode())
        return json.loads(self.client.objects[base+'/preparation/eligibility.json'])


class PostseasonWeeklyTests(WeeklyFixture):
    def test_postseason_capture_scores_neutral_site_games_with_the_pinned_model(self):
        captured = []
        def invoke(payload):
            captured.append(payload)
            self.capture(2026, 1, [bowl(1), bowl(2, neutralSite=True)], payload['idempotency_token'],
                         season_type=payload.get('season_type', 'regular'))
            return {'state': 'completed'}
        self.invoke = Mock(side_effect=invoke)
        result = self.finish(self.postseason_event(scoring_source={'mode': 'capture', 'capture_token': 'post-capture-01'}))
        self.assertEqual(result['state'], 'withheld', result)
        self.assertEqual(result['prediction_count'], 2)
        self.assertEqual(result['model_reference'], self.model_ref)
        self.assertEqual(captured, [{'schema_version': 1, 'season': 2026, 'week': 1,
                                     'idempotency_token': 'post-capture-01', 'season_type': 'postseason'}])
        base = 'project/weekly/runs/'+digest(b'post-test-01')
        rows = json.loads(self.client.objects[base+'/preparation/rows.json'])['rows']
        self.assertEqual({r['game_id']: r['home_field'] for r in rows}, {'202601': '1', '202602': '0'})

    def test_postseason_and_regular_week1_captures_never_match(self):
        regular = self.capture(2026, 1, [game(2026, week=1)], 'regular-week-one')
        post = self.capture(2026, 1, [bowl()], 'postseason-week-one', season_type='postseason')
        self.assertNotEqual(regular['manifest_name'], post['manifest_name'])
        crossed = (self.postseason_event(scoring_source={'mode': 'reuse', 'source': regular}),
                   dict(self.event, week=1, run_token='regular-test-01', scoring_source={'mode': 'reuse', 'source': post}))
        for event in crossed:
            with self.subTest(season_type=event.get('season_type', 'regular')):
                result = self.finish(event)
                self.assertEqual((result['state'], result['stage']), ('failed', 'preparation'), result)
                self.assertIn('season type', result['message'])
        # The same capture token can never be rebound from regular week 1 to postseason week 1.
        store = CloudS3Store(self.client, self.store.bucket, 'project')
        rebound = capture_run({'schema_version': 1, 'season': 2026, 'week': 1, 'season_type': 'postseason',
                               'idempotency_token': 'regular-week-one'}, store, lambda: 'synthetic-key',
                              fetch=Mock(side_effect=AssertionError('no refetch')))
        self.assertEqual(rebound['state'], 'failed')

    def test_team_without_2025_history_is_excluded_with_its_reason(self):
        ref = self.capture(2026, 1, [bowl(1), bowl(2, homeId=99, homeTeam='No History', neutralSite=True)],
                           'postseason-history', season_type='postseason')
        result = self.finish(self.postseason_event(scoring_source={'mode': 'reuse', 'source': ref}))
        self.assertEqual(result['state'], 'withheld', result)
        self.assertEqual(result['prediction_count'], 1)
        rejected = self.eligibility('post-test-01')['rejected']
        self.assertEqual([(r['game_id'], r['reasons']) for r in rejected], [(202602, ['missing_home_history'])])

    def test_regular_season_request_behaves_as_before(self):
        result = self.finish()
        self.assertEqual(result['state'], 'withheld', result)
        self.assertNotIn('season_type', result['request'])
        self.assertEqual(result['prediction_count'], 2)


if __name__ == '__main__':
    unittest.main()
