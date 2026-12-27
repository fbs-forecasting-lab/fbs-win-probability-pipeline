"""End of season, offline: what every stage does when no postseason game is left to forecast.

Two runs go through the real code of every stage: ingestion, preparation, scoring, summary, monitoring, the
results job and the public dashboard builder. In one, CFBD returns only finished postseason games; in the
other it returns an empty list. S3, Step Functions, SNS, CFBD and the saved model are the existing test doubles.
"""

from datetime import date, datetime, timezone
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from src.ingestion import cfbd
from src.ingestion.cfbd import GamesResponse
from src.pipeline import (alert_notice, cloud_monitoring, cloud_public_api, cloud_results, cloud_weekly, public_dashboard,
                          retrying_ingestion)
from src.pipeline.cloud_ingestion import CloudS3Store, capture_run
from src.pipeline.monitor_storage import MonitorStore
from src.pipeline.run_contract import digest, encode
from tests import test_cloud_weekly
from tests.test_alerts_results import ResultsS3, utc
from tests.test_dataset import game
from tests.test_ingestion import response
from tests.test_postseason import bowl
from tests.test_public_api import EVALUATION, World, matchup, outcome

ROOT = Path(__file__).resolve().parents[1]
BUCKET, PREFIX = 'fictional-course-bucket', 'project'
MACHINE = 'arn:aws:states:region:account:stateMachine:fbs-weekly-pipeline'
EARLIER, LAST = 'fbs-sched-2026-p01-20261221', 'fbs-sched-2026-p01-20270125'
KICKOFFS = ('2026-12-26T17:00:00Z', '2027-01-20T00:30:00Z')


class SeasonS3(ResultsS3):
    """ResultsS3 that also answers the dashboard reader: unpaged lists and storage times on reads."""
    def list_objects_v2(self, **kwargs):
        if 'MaxKeys' in kwargs:
            return super().list_objects_v2(**kwargs)
        keys = sorted(k for k in self.objects if k.startswith(kwargs['Prefix']))
        return {'Contents': [{'Key': k, 'LastModified': self.stamps[k]} for k in keys], 'IsTruncated': False}

    def get_object(self, **kwargs):
        return super().get_object(**kwargs) | {'LastModified': self.stamps.get(kwargs['Key'], self.now)}


def postseason(finished):
    """Both postseason games, before or after they were played."""
    return [bowl(n, startDate=kickoff, neutralSite=True, awayId=20, awayTeam='Away', completed=finished,
                 homePoints=24 if finished else None, awayPoints=17 if finished else None)
            for n, kickoff in enumerate(KICKOFFS, start=1)]


class NoGamesLeftTests(unittest.TestCase):
    def setUp(self):
        with patch.object(test_cloud_weekly, 'WeeklyS3', SeasonS3):
            self.weekly = test_cloud_weekly.WeeklyTests()
            self.weekly.setUp()
        self.addCleanup(self.weekly.doCleanups)
        self.client, self.sns, self.schedule = self.weekly.client, Mock(), []
        self.weekly.invoke = Mock(side_effect=self.ingest)
        self.approve_model()
        self.earlier_season()
        self.schedule = postseason(finished=False)
        self.assertEqual(self.forecast(EARLIER, '2026-12-21T18:52:00Z')['prediction_count'], 2)

    # ------------------------------------------------------------------------------------ fixtures
    def approve_model(self):
        """Give the fixture's saved model the receipt and evaluation the later stages verify."""
        reference, evaluation = self.weekly.model_ref, encode(EVALUATION)
        receipt = encode({'state': 'completed', 'model_id': reference['model_id'],
                          'artifact_sha256': {'evaluation.json': digest(evaluation)}})
        self.put(f'cloud-modeling/models/{reference["model_id"]}/evaluation.json', evaluation)
        self.put(f'cloud-modeling/training/{reference["training_token_sha256"]}/complete.json', receipt)
        reference['training_receipt_sha256'] = digest(receipt)
        self.model = reference
        self.weekly.metadata.update(training_seasons=[2022, 2023, 2024], counts={'train': 6, 'holdout': 2, 'prediction': 2})
        self.enterContext(patch.object(cloud_monitoring, 'model_evidence', return_value=(self.weekly.metadata, EVALUATION)))

    def earlier_season(self):
        """Weeks 13 to 15 exist, as they do in production, so only the postseason varies."""
        world, stored = World(), '2026-11-23T21:00:00Z'
        world.reference = self.model
        week13 = matchup('401000001', 'Away A', 'Home A', '2026-11-25T00:00:00Z', 0.70)
        world.run('w13-only', 'week13', [week13], stored)
        self.finals = {}  # CFBD's answers for the regular weeks: one finished game each
        for week in (14, 15):
            row = matchup(f'4010000{week}', 'Away D', 'Home D', f'2026-12-{week - 9:02}T01:00:00Z', 0.40)
            world.run(f'fbs-sched-2026-w{week}', f'week{week}', [row], '2026-11-30T17:01:00Z')
            self.finals[week] = [game(2026, id=int(row['game_id']), week=week, startDate=row['kickoff'], completed=True,
                                      homeId=int(row['home_id']), homeTeam=row['home'], homePoints=28, awayId=int(row['away_id']),
                                      awayTeam=row['away'], awayPoints=10, neutralSite=False)]
        for key, (content, stamp) in world.objects.items():
            self.put(key, content, stamp)
        self.week13 = [outcome(week13, 13, 20, 30, '2026-11-30T14:18:17Z')]
        pin = ('w13-only', digest(self.client.objects[f'{PREFIX}/weekly/runs/{digest(b"w13-only")}/complete.json']))
        self.enterContext(patch.object(public_dashboard, 'WEEK13_RUNS', (pin,)))

    def put(self, name, content, stored='2026-11-01T00:00:00Z'):
        self.client.objects[f'{PREFIX}/{name}'] = content
        self.client.stamps[f'{PREFIX}/{name}'] = utc(stored)

    # -------------------------------------------------------------------------------------- stages
    def ingest(self, event):
        """The real capture with a synthetic CFBD answer: the current postseason schedule, or a regular week's finals."""
        rows = self.schedule if event.get('season_type') == 'postseason' else self.finals[event['week']]
        params = {'year': 2026, 'seasonType': event.get('season_type', 'regular'), 'classification': 'fbs', 'week': event['week']}
        self.captured = capture_run(event, CloudS3Store(self.client, BUCKET, PREFIX), lambda: 'synthetic-key',
                                    fetch=lambda *a, **k: GamesResponse(json.dumps(rows).encode(), params,
                                                                        self.client.now.isoformat().replace('+00:00', 'Z'), 200))
        return self.captured

    def forecast(self, run_token, cutoff):
        """Drive one planner-shaped weekly request to its end, 45 minutes before its cutoff."""
        self.client.now = utc(cutoff.replace(':52:', ':08:'))
        self.request = dict(self.weekly.event, week=1, season_type='postseason', run_token=run_token, forecast_cutoff=cutoff,
                            scoring_source={'mode': 'capture', 'capture_token': run_token + '-capture'})
        return self.weekly.finish(self.request)

    def monitor(self, finished='2027-01-25T18:15:00Z'):
        self.client.now = utc(finished)
        store, states = MonitorStore(self.client, BUCKET, PREFIX), Mock()
        states.get_execution_history.return_value = {'events': []}
        states.describe_execution.return_value = {'stateMachineArn': MACHINE, 'status': 'SUCCEEDED',
                                                  'input': json.dumps(self.request), 'stopDate': utc(finished)}
        return cloud_monitoring.after_run(MACHINE.replace(':stateMachine:', ':execution:') + ':' + LAST, store, states, MACHINE,
                                          self.model, lambda t, r: alert_notice.notify(store, self.sns, 'topic', t, r, (BUCKET, PREFIX)))

    def score_results(self, day=date(2027, 1, 26)):
        self.client.now = utc(f'{day}T17:37:00Z')
        store = cloud_results.ResultsStore(self.client, BUCKET, PREFIX)
        return cloud_results.results_run(day, None, store, self.ingest, self.model,
                                         lambda t, r: alert_notice.notify(store, self.sns, 'topic', t, r, (BUCKET, PREFIX)),
                                         clock=lambda: f'{day}T17:38:00Z')

    def dashboard(self):
        document, body = cloud_public_api.build_body(self.client, BUCKET, PREFIX, self.model, self.week13,
                                                     datetime(2027, 1, 26, 18, tzinfo=timezone.utc))
        self.assertEqual(json.loads(body), document)
        return document

    def run_file(self, name):
        return self.client.objects[f'{PREFIX}/weekly/runs/{digest(LAST.encode())}/{name}']

    def finish_with(self, rows):
        """Run the last forecast with this CFBD answer and check the stages before monitoring."""
        self.schedule = rows
        with patch.object(test_cloud_weekly.SavedModel, 'predict_proba', side_effect=AssertionError('nothing to score')):
            summary = self.forecast(LAST, '2027-01-25T18:52:00Z')
        # Ingestion: a completed capture. Even an empty list is a valid, stored response.
        self.assertEqual((self.captured['state'], self.captured['record_count']), ('completed', len(rows)))
        # Preparation: finished with no eligible rows.
        prepared, eligibility = (json.loads(self.run_file(f'preparation/{n}.json')) for n in ('complete', 'eligibility'))
        self.assertEqual((prepared['eligible_rows'], eligibility['eligible']), (0, 0))
        # Scoring: a predictions file with a header and no rows; the model is never asked for a probability.
        self.assertEqual(json.loads(self.run_file('inference/complete.json'))['count'], 0)
        header, = self.run_file('inference/predictions.csv').decode().splitlines()
        self.assertTrue(header.startswith('game_id,season,week,'))
        # Summary: the normal finished state, which the workflow treats as success.
        self.assertEqual((summary['state'], summary['workflow_completed'], summary['prediction_count']), ('withheld', True, 0))
        self.assertFalse([k for k in self.client.objects if '/failures/' in k or k.endswith('/failure.json')])
        return eligibility

    def check_monitoring(self):
        """Monitoring completes and records one info alert, which is never emailed."""
        result = self.monitor()
        self.assertEqual((result['state'], result['pipeline_status'], result['report_state']), ('completed', 'SUCCEEDED', 'completed'))
        self.assertEqual([(n['code'], n['severity'], n['notice']) for n in result['notices']],
                         [('zero_eligible_rows', 'info', 'not_sent')])
        report, = (json.loads(v) for k, v in self.client.objects.items() if '/monitoring/runs/' in k and k.endswith('/report.json'))
        self.assertEqual((report['distributions']['state'], report['performance']['state']), ('insufficient_data', 'pending'))
        self.assertIsNone(report['quality']['rates']['exclusion_rate'])
        self.sns.publish.assert_not_called()
        return report['quality']

    def results_document(self, facts, alerts=()):
        """The day's results object, after checking that these alert codes, and no others, were each emailed once."""
        self.assertEqual((facts['state'], facts['alert_count']), ('completed', len(alerts)), facts)
        document = json.loads(self.client.objects[next(iter(facts['artifact_sha256']))])
        self.assertEqual([r['code'] for r in document['alert_references']], list(alerts))
        self.assertEqual([c.kwargs['Subject'] for c in self.sns.publish.call_args_list], [f'[fbs-pipeline] warning: {a}' for a in alerts])
        self.sns.reset_mock()
        return document

    def postseason_week(self, document):
        return next(w for w in document['weeks'] if w['window'] == 'postseason')

    def postseason_games(self, document):
        return next(w['games'] for w in document['weeks'] if w['window'] == 'postseason')

    # --------------------------------------------------------------------------------------- tests
    def test_the_workflow_treats_a_run_without_predictions_as_success(self):
        states = json.loads((ROOT / 'infra/cloud-weekly.yaml').read_text())['Resources']['Workflow']['Properties']['Definition']['States']
        after = {c['StringEquals']: c['Next'] for c in states['Outcome']['Choices']}
        self.assertEqual(states[after['withheld']]['Type'], 'Succeed')

    def test_every_game_already_played(self):
        eligibility = self.finish_with(postseason(finished=True))
        self.assertEqual([r['reasons'] for r in eligibility['rejected']], [['prediction_target_completed']] * 2)
        quality = self.check_monitoring()
        self.assertEqual((quality['counts']['input'], quality['already_played']), (2, 2))
        document = self.results_document(self.score_results())
        self.assertIn((LAST, 0), [(r['run_token'], r['forecasts']) for r in document['forecast_runs']])
        # The earlier run's stored forecasts are still the ones scored; the empty run adds and removes nothing.
        self.assertEqual({g['game_id']: g['forecast_run_token'] for g in document['games'] if g['window'] == 'postseason'},
                         {'202601': EARLIER, '202602': EARLIER})
        self.assertEqual(document['excluded'], [])
        games = self.postseason_games(self.dashboard())
        self.assertEqual([(g['status'], g['final_score']) for g in games], [('scored', {'away': 17, 'home': 24})] * 2)

    def test_empty_response(self):
        self.assertEqual(self.finish_with([])['rejected'], [])
        quality = self.check_monitoring()
        self.assertEqual((quality['counts']['input'], quality['already_played']), (0, 0))
        document = self.results_document(self.score_results(), alerts=['results_capture_failed'])
        self.assertEqual(document['windows']['postseason']['outcome_source'],
                         {'capture_token': 'fbs-results-2026-p01-20270126', 'state': 'failed'})
        self.assertEqual([(u['game_id'], u['reason']) for u in document['unscored']],
                         [('202601', 'outcome_capture_pending'), ('202602', 'outcome_capture_pending')])
        # No earlier results object exists in this case, so there are no last good scores to show.
        self.assertEqual([g['reason_codes'] for g in self.postseason_games(self.dashboard())], [['outcome_capture_pending']] * 2)

    def test_an_empty_final_score_response_keeps_the_scores_already_shown_until_the_next_good_day(self):
        self.schedule = postseason(finished=True)
        self.results_document(self.score_results(date(2027, 1, 24)))
        good = self.dashboard()
        self.assertEqual([g['status'] for g in self.postseason_games(good)], ['scored'] * 2)
        self.assertEqual(self.postseason_week(good)['scores_as_of'], '2027-01-24T17:37:00Z')

        self.schedule = []
        facts = self.score_results(date(2027, 1, 25))
        empty = self.results_document(facts, alerts=['results_capture_failed'])
        self.assertEqual([(i['code'], i['severity']) for i in empty['alert_references']], [('results_capture_failed', 'warning')])
        shown = self.dashboard()
        self.assertEqual(shown['data_as_of'], '2027-01-25T17:38:00Z')  # the new object is the newest one
        self.assertEqual(self.postseason_week(shown), self.postseason_week(good))
        self.assertEqual(shown['season_summary'], good['season_summary'])
        # A repeat of the same day neither fetches nor emails again.
        with patch.object(self, 'ingest', side_effect=AssertionError('refetched')):
            self.assertEqual(self.score_results(date(2027, 1, 25)), facts)
        self.sns.publish.assert_not_called()

        self.schedule = postseason(finished=True)
        recovered = self.results_document(self.score_results(date(2027, 1, 26)))
        self.assertEqual(recovered['windows']['postseason']['outcome_source']['state'], 'completed')
        week = self.postseason_week(self.dashboard())
        self.assertEqual((week['scores_as_of'], [g['status'] for g in week['games']]), ('2027-01-26T17:37:00Z', ['scored'] * 2))

    def test_the_real_client_accepts_an_empty_list(self):
        with patch.object(cfbd.requests, 'get', return_value=response([])), self.assertLogs(retrying_ingestion.LOGGER, 'INFO') as logs:
            result = retrying_ingestion.make_fetch()(2026, 1, api_key='synthetic-key', max_attempts=1, season_type='postseason')
        self.assertEqual(result.raw_response, b'[]')
        self.assertIn('outcome=succeeded', logs.output[0])


if __name__ == '__main__':
    unittest.main()
