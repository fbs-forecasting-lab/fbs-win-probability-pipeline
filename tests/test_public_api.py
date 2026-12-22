"""Public dashboard API: document schema, forbidden keys, leak scan, reasons, staleness, handler and packaging.

Everything is offline. S3 is a fake built from synthetic runs whose results object is produced by the
real results job code (src.pipeline.results), so the dashboard's plain-Python selection, join and
metrics are checked against it on every build. Nothing is deployed and CFBD is never called.
"""

import contextlib
import copy
import csv
from datetime import datetime, timedelta, timezone
import importlib.util
import io
import json
import math
import os
from pathlib import Path
import random
import re
import unittest
from unittest.mock import patch

from src.evaluation.metrics import evaluate_probabilities
from src.pipeline import cloud_public_api, public_dashboard, results, weekly_contract
from src.pipeline.public_dashboard import DashboardError, digest, encode

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('public_api_packaging', ROOT / 'bin/package_cloud_public_api.py')
packaging = importlib.util.module_from_spec(spec)
spec.loader.exec_module(packaging)

BUCKET, PREFIX = 'fictional-course-bucket', 'project'
NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
AS_OF = '2026-12-19T13:00:00Z'
FETCHED = '2026-12-19T12:59:00Z'  # the newest object's own final-score captures
B = public_dashboard.BASELINE_HOME_PROBABILITY
EVALUATION = {'constant_training_home_win_rate': B, 'evaluation_seasons': [2025], 'count': 740,
              'model': {'accuracy': 0.6648648648648648, 'brier_score': 0.21061287148858282, 'log_loss': 0.6096025525960278},
              'constant_baseline': {'accuracy': 0.5918918918918918, 'brier_score': 0.24163577488303326, 'log_loss': 0.6763272181260667}}
TOP_LEVEL = {'schema_version', 'generated_at', 'data_as_of', 'stale', 'season', 'attribution', 'disclaimer', 'model',
             'season_summary', 'weeks', 'notes'}
GAME_KEYS = {'away_team', 'home_team', 'kickoff', 'neutral_site', 'home_win_probability', 'status'}
SUMMARY_KEYS = {'games', 'forecasts', 'scored', 'unscored', 'upcoming', 'correct', 'accuracy', 'brier_score', 'log_loss', 'baseline'}


def csv_bytes(rows):
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=list(rows[0]) if rows else ['game_id'])
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode()


def matchup(game_id, away, home, kickoff, p, neutral=False):
    return {'game_id': game_id, 'away': away, 'home': home, 'kickoff': kickoff, 'p': p, 'neutral': neutral,
            'away_id': str(int(game_id) % 1000 + 1000), 'home_id': str(int(game_id) % 1000 + 2000)}


def outcome(game, week, away_points, home_points, observed_at, completed=True, start=None, swap=False):
    home_id, away_id = (game['away_id'], game['home_id']) if swap else (game['home_id'], game['away_id'])
    return {'game_id': game['game_id'], 'season': 2026, 'week': week, 'home_id': int(home_id), 'away_id': int(away_id),
            'completed': completed, 'start_date': start or game['kickoff'], 'observed_at': observed_at,
            'home_points': home_points, 'away_points': away_points}


class World:
    """Fake object store (keys relative to the prefix) plus the reader interface public_dashboard uses."""

    def __init__(self):
        self.objects, self.reference = {}, None

    def put(self, key, content, stored_at='2026-11-01T00:00:00Z'):
        self.objects[key] = (content, stored_at)
        return digest(content)

    def get(self, key):
        if key not in self.objects:
            raise DashboardError('missing')
        return self.objects[key]

    def list(self, prefix):
        return [(k, v[1]) for k, v in sorted(self.objects.items()) if k.startswith(prefix)]

    def model(self):
        evaluation = encode(EVALUATION)
        reference = {'model_id': '13af20a7' + 'c' * 56, 'training_token_sha256': 'd' * 64}
        self.put('cloud-modeling/models/' + reference['model_id'] + '/evaluation.json', evaluation)
        receipt = encode({'model_id': reference['model_id'], 'state': 'completed',
                          'artifact_sha256': {'evaluation.json': digest(evaluation)}})
        reference['training_receipt_sha256'] = self.put('cloud-modeling/training/' + 'd' * 64 + '/complete.json', receipt)
        self.reference = reference
        return reference

    def run(self, token, window, games, stored_at, rejected=()):
        _, week, season_type = public_dashboard.WINDOW_INFO[window]
        base = 'weekly/runs/' + digest(token.encode())
        predictions = [{'game_id': g['game_id'], 'season': '2026', 'week': str(week), 'home_id': g['home_id'],
                        'home_team': g['home'], 'away_id': g['away_id'], 'away_team': g['away'], 'cutoff': g['kickoff'],
                        'home_win_probability': repr(g['p']), 'away_win_probability': repr(1 - g['p'])} for g in games]
        dataset = [{'game_id': g['game_id'], 'neutral_site': str(g['neutral']), 'venue': 'Fictional Stadium'} for g in games]
        eligibility = {'eligible': len(games), 'rejected': [
            {'game_id': int(g['game_id']), 'away_team': g['away'], 'home_team': g['home'], 'away_id': int(g['away_id']),
             'home_id': int(g['home_id']), 'cutoff': g['kickoff'], 'neutral_site': g['neutral'], 'reasons': reasons}
            for g, reasons in rejected]}
        artifacts = {}
        for name, content in (('inference/predictions.csv', csv_bytes(predictions)),
                              ('preparation/dataset/prediction.csv', csv_bytes(dataset)),
                              ('preparation/eligibility.json', encode(eligibility))):
            artifacts[PREFIX + '/' + base + '/' + name] = self.put(base + '/' + name, content, stored_at)
        request = {'run_token': token, 'season': 2026, 'week': week, 'model_reference': self.reference,
                   'forecast_cutoff': stored_at}
        if season_type == 'postseason':
            request['season_type'] = 'postseason'
        summary = encode({'workflow_completed': True, 'state': 'withheld', 'request': request,
                          'model_reference': self.reference, 'artifact_sha256': artifacts})
        sha = self.put(base + '/complete.json', summary, stored_at)
        rows = [dict(p, run_token=token, stored_at=stored_at, window=window) for p in predictions]
        meta = {'run_token': token, 'window': window, 'summary_sha256': sha,
                'predictions_sha256': artifacts[PREFIX + '/' + base + '/inference/predictions.csv'],
                'predictions_stored_at': stored_at, 'forecast_cutoff': stored_at, 'forecasts': len(rows)}
        excluded = [{'game_id': g['game_id'], 'window': window, 'kickoff': g['kickoff'], 'run_token': token,
                     'reasons': sorted(reasons)} for g, reasons in rejected]
        return rows, meta, excluded

    def results_object(self, token, forecasts, outcomes, runs, excluded, as_of=AS_OF, stored_at='2026-12-19T13:01:00Z',
                       failed=()):
        holdout = {k: EVALUATION['model'][k] for k in ('brier_score', 'log_loss')}
        outcomes = {w: rows for w, rows in outcomes.items() if w not in failed}
        scored = results.score(forecasts, outcomes, as_of, holdout, pending_windows=tuple(failed))
        # As in the results job, a completed capture records when CFBD was read; every row carries that time.
        sources = {w: {'capture_token': 'fbs-results-2026-x', 'state': 'failed'} if w in failed else
                   {'capture_token': 'fbs-results-2026-x', 'state': 'completed',
                    'retrieved_at': max((r['observed_at'] for r in outcomes.get(w, [])), default=as_of)}
                   for w in results.WINDOWS}
        document = results.document(token, as_of, self.reference, holdout, scored, sources, runs, excluded)
        document['alert_references'] = []
        content = encode(document)
        base = 'results/2026/' + token
        sha = self.put(base + '/results.json', content, stored_at)
        self.put(base + '/claim.json', encode({'as_of': as_of}), stored_at)
        complete = {'schema_version': 1, 'state': 'completed', 'results_token': token, 'as_of': as_of, 'results_sha256': sha,
                    'artifact_sha256': {PREFIX + '/' + base + '/results.json': sha}, 'alert_count': 0,
                    'operational_forecast_approved': False}
        self.put(base + '/complete.json', encode(complete), stored_at)
        return document


def build_world(newest_failed=(), older_failed=(), include_newest=True, reused=None):
    """A season in miniature that exercises every status and several reasons.

    newest_failed / older_failed name results windows whose final-score capture failed in the newest
    (Dec 19) or the older (Dec 18) results object; include_newest=False leaves only the older one.
    reused maps a results window to the earlier fetch time of the capture the newest object reused.
    """
    world = World()
    world.model()
    # Week 13: two runs; each game takes its latest forecast stored before kickoff.
    a = matchup('401000001', 'Away A', 'Home A', '2026-11-25T00:00:00Z', 0.70)
    b = matchup('401000002', 'Away B', 'Home B', '2026-11-26T00:00:00Z', 0.60)
    c = matchup('401000003', 'Away C', 'Home C', '2026-11-27T17:00:00Z', 0.55)
    late = matchup('401000004', 'Away L', 'Home L', '2026-11-23T20:00:00Z', 0.65)
    x13 = matchup('401000005', 'Away X', 'Home X', '2026-11-28T20:00:00Z', 0.5)
    world.run('w13-first', 'week13', [a], '2026-11-20T22:00:00Z', rejected=[(x13, ['missing_home_history'])])
    world.run('w13-update', 'week13', [dict(a, p=0.72), b, c, late], '2026-11-23T21:00:00Z',
              rejected=[(x13, ['missing_home_history'])])
    pins = (('w13-first', world.objects['weekly/runs/' + digest(b'w13-first') + '/complete.json'][0]),
            ('w13-update', world.objects['weekly/runs/' + digest(b'w13-update') + '/complete.json'][0]))
    pins = tuple((token, digest(content)) for token, content in pins)
    observed13 = '2026-11-30T14:18:17Z'
    week13 = [outcome(a, 13, 20, 30, observed13), outcome(b, 13, 24, 10, observed13),
              outcome(c, 13, 14, 21, observed13, start='2026-11-27T17:08:00Z'), outcome(late, 13, 3, 7, observed13)]
    # Results windows.
    g14a = matchup('401000011', 'Away D', 'Home D', '2026-12-05T00:00:00Z', 0.40)
    g14b = matchup('401000012', 'Away E', 'Home E', '2026-12-06T01:00:00Z', 0.10, neutral=True)
    x14 = matchup('401000013', 'Away F', 'Home F', '2026-12-05T02:00:00Z', 0.5)
    g15 = matchup('401000021', 'Away G', 'Home G', '2026-12-13T20:00:00Z', 0.49)
    p1 = matchup('401000031', 'Away H', 'Home H', '2026-12-27T20:00:00Z', 0.62, neutral=True)
    p2 = matchup('401000032', 'Away I', 'Home I', '2026-12-18T19:00:00Z', 0.45, neutral=True)
    x_post = matchup('401000033', 'Away J', 'Home J', '2026-12-15T22:30:00Z', 0.5, neutral=True)
    r14, m14, e14 = world.run('fbs-sched-2026-w14', 'week14', [g14a, g14b], '2026-11-30T17:01:16Z',
                              rejected=[(x14, ['missing_away_history'])])
    r15, m15, e15 = world.run('fbs-sched-2026-w15', 'week15', [g15], '2026-12-07T17:00:00Z')
    rp, mp, ep = world.run('fbs-sched-2026-p01-20261217', 'postseason', [p1, p2], '2026-12-17T21:31:00Z',
                           rejected=[(x_post, ['prediction_target_completed'])])
    observed = FETCHED
    outcomes = {'week14': [outcome(g14a, 14, 21, 14, observed), outcome(g14b, 14, 17, 31, observed, swap=True)],
                'week15': [outcome(g15, 15, 0, 0, observed, completed=False)],
                'postseason': [outcome(p1, 1, 0, 0, observed, completed=False), outcome(p2, 1, 24, 27, observed)]}
    for window, fetched in (reused or {}).items():
        outcomes[window] = [dict(row, observed_at=fetched) for row in outcomes[window]]
    # An older results object and a newer, unfinished one (claim only) must both be ignored.
    # The older object saw only the first Week 14 game final: the second shows no final record there.
    earlier = [dict(outcomes['week14'][0], observed_at='2026-12-18T12:59:00Z')]
    world.results_object('fbs-results-2026-20261218', r14, {'week14': earlier}, [m14], e14,
                         as_of='2026-12-18T13:00:00Z', stored_at='2026-12-18T13:01:00Z', failed=older_failed)
    world.put('results/2026/fbs-results-2026-20261220/claim.json', encode({'as_of': 'later'}), '2026-12-20T13:00:00Z')
    if include_newest:
        world.results_object('fbs-results-2026-20261219', r14 + r15 + rp, outcomes, [m14, m15, mp], e14 + ep,
                             failed=newest_failed)
    return world, pins, week13


class Fixture(unittest.TestCase):
    def setUp(self):
        self.world, self.pins, self.week13 = build_world()
        self.patch = patch.object(public_dashboard, 'WEEK13_RUNS', self.pins)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        cloud_public_api._cache.update(body=None, built=None)
        self.addCleanup(cloud_public_api._cache.update, body=None, built=None)

    def document(self, now=NOW, world=None):
        world = world or self.world
        return public_dashboard.build_document(public_dashboard.collect(world, world.reference, self.week13), now)

    def games(self, document, window):
        return next(w['games'] for w in document['weeks'] if w['window'] == window)


class DocumentTests(Fixture):
    def test_registered_model_record_in_a_run_folder_is_never_read_and_changes_nothing(self):
        before = self.document()
        world, reads = self.world, []
        for key in [k for k in world.objects if k.startswith('weekly/runs/') and k.endswith('/complete.json')]:
            folder = key.rsplit('/', 1)[0]
            world.put(folder + '/registered_model.json', encode({'schema_version': 1, 'registered_model': {}}))
        original = world.get
        world.get = lambda key: reads.append(key) or original(key)
        self.assertEqual(self.document(), before)
        self.assertTrue(reads)
        self.assertFalse([k for k in reads if k.endswith('registered_model.json')])

    def test_schema_shape(self):
        document = self.document()
        self.assertEqual(set(document), TOP_LEVEL)
        self.assertEqual(document['schema_version'], 1)
        self.assertEqual((document['generated_at'], document['data_as_of']), ('2026-12-20T12:00:00Z', AS_OF))
        self.assertEqual(document['attribution'], 'Data provided by CollegeFootballData.com.')
        self.assertEqual(document['disclaimer'], 'Model forecasts for analysis only; not betting advice. '
                                                 'Not official NCAA, conference or school data.')
        model = document['model']
        self.assertEqual(model['model_id'], '13af20a7')
        self.assertEqual(model['type'], 'logistic regression, 3 features')
        self.assertEqual(len(model['features']), 3)
        self.assertEqual(model['holdout'], {'season': 2025, 'games': 740, 'brier_score': 0.2106, 'log_loss': 0.6096,
                                            'accuracy': 0.6649})
        self.assertEqual(model['baseline']['home_win_probability'], 0.5829535095715588)
        self.assertEqual(model['baseline']['holdout'], {'brier_score': 0.2416, 'log_loss': 0.6763, 'accuracy': 0.5919})
        self.assertEqual([w['window'] for w in document['weeks']], ['week13', 'week14', 'week15', 'postseason'])
        self.assertEqual(set(document['season_summary']['windows']), set(public_dashboard.WINDOWS))
        self.assertEqual(set(document['season_summary']['overall']), SUMMARY_KEYS)
        for scope in document['season_summary']['windows'].values():
            self.assertEqual(set(scope), SUMMARY_KEYS | {'scores_as_of'})
        for week in document['weeks']:
            self.assertEqual(set(week), {'window', 'label', 'season_type', 'week', 'scores_as_of', 'games'})
            self.assertEqual(week['scores_as_of'], document['season_summary']['windows'][week['window']]['scores_as_of'])
            kickoffs = [g['kickoff'] for g in week['games']]
            self.assertEqual(kickoffs, sorted(kickoffs))
            for game in week['games']:
                self.assertRegex(game['kickoff'], r'^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$')
                self.assertIsInstance(game['neutral_site'], bool)
                p = game['home_win_probability']
                self.assertTrue(p is None or round(p, 3) == p)
                extra = {'scored': {'final_score', 'correct'}, 'unscored': {'reason', 'reason_codes'}, 'upcoming': set()}
                self.assertEqual(set(game), GAME_KEYS | extra[game['status']], game)
                if game['status'] != 'unscored':
                    self.assertIsNotNone(p)

    def test_statuses_selection_and_counts(self):
        document = self.document()
        w13 = {g['home_team']: g for g in self.games(document, 'week13')}
        self.assertEqual(w13['Home A']['home_win_probability'], 0.72)  # the later forecast stored before kickoff
        self.assertEqual((w13['Home A']['status'], w13['Home A']['correct'], w13['Home A']['final_score']),
                         ('scored', True, {'away': 20, 'home': 30}))
        self.assertEqual((w13['Home B']['status'], w13['Home B']['correct']), ('scored', False))
        self.assertEqual(w13['Home C']['reason_codes'], ['kickoff_mismatch'])
        self.assertEqual((w13['Home L']['reason_codes'], w13['Home L']['home_win_probability']),
                         (['forecast_stored_after_kickoff'], None))
        self.assertEqual((w13['Home X']['reason_codes'], w13['Home X']['home_win_probability']), (['missing_home_history'], None))
        w14 = {g['home_team']: g for g in self.games(document, 'week14')}
        self.assertTrue(w14['Home D']['correct'])
        self.assertEqual(w14['Home E']['reason'], 'CFBD swapped home and away after the forecast; only exact matchups are scored.')
        self.assertTrue(w14['Home E']['neutral_site'])
        self.assertEqual(w14['Home F']['reason_codes'], ['missing_away_history'])
        self.assertEqual(self.games(document, 'week15')[0]['reason_codes'], ['not_final'])
        post = {g['home_team']: g for g in self.games(document, 'postseason')}
        self.assertEqual(post['Home H']['status'], 'upcoming')
        self.assertEqual((post['Home I']['status'], post['Home I']['correct']), ('scored', False))
        self.assertEqual(post['Home J']['reason_codes'], ['prediction_target_completed'])
        windows = document['season_summary']['windows']
        self.assertEqual([(windows[w]['games'], windows[w]['forecasts'], windows[w]['scored'], windows[w]['correct'])
                          for w in public_dashboard.WINDOWS], [(5, 3, 2, 1), (3, 2, 1, 1), (1, 1, 0, None), (3, 2, 1, 0)])
        overall = document['season_summary']['overall']
        self.assertEqual((overall['games'], overall['scored'], overall['correct'], overall['upcoming']), (12, 4, 2, 1))
        labels, probabilities = [1, 0, 0, 1], [0.72, 0.60, 0.40, 0.45]
        expected, _ = evaluate_probabilities(labels, probabilities)
        self.assertEqual(overall['brier_score'], round(expected['brier_score'], 4))
        self.assertEqual(overall['log_loss'], round(expected['log_loss'], 4))
        constant, _ = evaluate_probabilities(labels, [B] * 4)
        self.assertEqual(overall['baseline']['brier_score'], round(constant['brier_score'], 4))

    def test_newest_completed_results_object_is_used(self):
        document = self.document()
        self.assertEqual(document['data_as_of'], AS_OF)  # not the older 20261218 object or the claim-only 20261220

    def scores_as_of(self, document):
        values = {w['window']: w['scores_as_of'] for w in document['weeks']}
        self.assertEqual(values, {w: s['scores_as_of'] for w, s in document['season_summary']['windows'].items()})
        return values

    def test_scores_as_of_is_the_fetch_time_of_a_fresh_capture(self):
        document = self.document()
        self.assertEqual(self.scores_as_of(document), {'week13': '2026-11-30T14:18:17Z', 'week14': FETCHED,
                                                       'week15': FETCHED, 'postseason': FETCHED})
        self.assertLess(FETCHED, document['data_as_of'])  # the results run finished after it read the scores

    def test_scores_as_of_of_a_reused_capture_is_its_original_fetch_time(self):
        reused = {'week14': '2026-12-17T13:00:57.882792Z', 'week15': '2026-12-15T13:01:24.338112Z'}
        document = self.document(world=build_world(reused=reused)[0])
        self.assertEqual(self.scores_as_of(document),
                         {'week13': '2026-11-30T14:18:17Z', 'week14': '2026-12-17T13:00:57Z',
                          'week15': '2026-12-15T13:01:24Z', 'postseason': FETCHED})
        # Only the times differ: the same games, scores and metrics as a fresh capture.
        fresh = self.document()
        for value in (document, fresh):
            for week in value['weeks']:
                del week['scores_as_of']
            for scope in value['season_summary']['windows'].values():
                del scope['scores_as_of']
        self.assertEqual(document, fresh)

    def test_reused_or_fallback_captures_never_change_the_stale_flag(self):
        as_of = datetime(2026, 12, 19, 13, 0, tzinfo=timezone.utc)
        old = '2026-12-16T13:00:00Z'  # already more than two days before the newest results run
        for name, world in (('reused', build_world(reused={'week14': old, 'week15': old})[0]),
                            ('fallback', build_world(newest_failed=('week14',))[0])):
            with self.subTest(name):
                current = self.document(now=as_of + timedelta(days=2), world=world)
                self.assertEqual((current['data_as_of'], current['stale']), (AS_OF, False))
                self.assertTrue(self.document(now=as_of + timedelta(days=2, seconds=1), world=world)['stale'])

    def test_completed_capture_without_a_valid_fetch_time_is_refused(self):
        original = results.document
        def altered(change):
            def build(token, as_of, reference, holdout, scored, sources, runs, excluded):
                change(sources['week14'])
                return original(token, as_of, reference, holdout, scored, sources, runs, excluded)
            return build
        for name, change in (('missing', lambda s: s.pop('retrieved_at', None)),
                             ('after the results run', lambda s: s.update(retrieved_at='2026-12-19T13:00:01Z')),
                             ('not the scored rows', lambda s: s.update(retrieved_at='2026-12-17T12:00:00Z'))):
            with self.subTest(name), patch.object(results, 'document', altered(change)):
                world = build_world()[0]
                with self.assertRaises(DashboardError):
                    self.document(world=world)

    def test_window_whose_newest_capture_failed_falls_back_to_the_last_completed_capture(self):
        document = self.document(world=build_world(newest_failed=('week14',))[0])
        self.assertEqual(document['data_as_of'], AS_OF)
        # The Dec 18 capture's own fetch time, a minute before that results run's as_of.
        self.assertEqual([w['scores_as_of'] for w in document['weeks']],
                         ['2026-11-30T14:18:17Z', '2026-12-18T12:59:00Z', FETCHED, FETCHED])
        w14 = {g['home_team']: g for g in self.games(document, 'week14')}
        self.assertEqual((w14['Home D']['status'], w14['Home D']['correct']), ('scored', True))
        self.assertEqual(w14['Home E']['reason_codes'], ['no_final_record'])  # what the Dec 18 object recorded
        self.assertEqual(w14['Home F']['reason_codes'], ['missing_away_history'])
        self.assertNotIn('outcome_capture_pending', json.dumps(document))
        windows = document['season_summary']['windows']
        self.assertEqual((windows['week14']['scores_as_of'], windows['week14']['scored'], windows['week14']['correct']),
                         ('2026-12-18T12:59:00Z', 1, 1))
        self.assertEqual((windows['postseason']['scored'], windows['postseason']['upcoming']), (1, 1))  # still the newest

    def test_window_with_no_completed_capture_anywhere_shows_pending(self):
        document = self.document(world=build_world(newest_failed=('week14',), older_failed=('week14',))[0])
        week = next(w for w in document['weeks'] if w['window'] == 'week14')
        self.assertIsNone(week['scores_as_of'])
        w14 = {g['home_team']: g for g in week['games']}
        for home in ('Home D', 'Home E'):
            self.assertEqual((w14[home]['status'], w14[home]['reason_codes']), ('unscored', ['outcome_capture_pending']))
            self.assertEqual(w14[home]['reason'], public_dashboard.RESULT_REASONS['outcome_capture_pending'])
            self.assertIsNotNone(w14[home]['home_win_probability'])
        self.assertEqual(w14['Home F']['reason_codes'], ['missing_away_history'])
        summary = document['season_summary']['windows']['week14']
        self.assertEqual((summary['scored'], summary['brier_score'], summary['scores_as_of']), (0, None, None))
        self.assertEqual(document['season_summary']['windows']['week15']['scores_as_of'], FETCHED)

    def test_fallback_never_mixes_two_results_objects_within_one_window(self):
        fallback = self.document(world=build_world(newest_failed=('week14',))[0])
        older_only = self.document(world=build_world(include_newest=False)[0])
        newest = self.document()
        pick = lambda document: next(w for w in document['weeks'] if w['window'] == 'week14')
        self.assertEqual(pick(fallback), pick(older_only))
        self.assertEqual(fallback['season_summary']['windows']['week14'], older_only['season_summary']['windows']['week14'])
        self.assertNotEqual(pick(fallback)['games'], pick(newest)['games'])  # the two objects really differ for Week 14
        # Rows the newest object recorded for Week 14 (its swapped matchup) never leak into the fallback window.
        self.assertNotIn('matchup_mismatch', json.dumps(pick(fallback)))
        # The fallback object is verified like the newest one: altered bytes fail its receipt hash.
        world = build_world(newest_failed=('week14',))[0]
        key = 'results/2026/fbs-results-2026-20261218/results.json'
        world.objects[key] = (world.objects[key][0].replace(b'"correct":true', b'"correct":false', 1), world.objects[key][1])
        with self.assertRaises(DashboardError):
            self.document(world=world)

    def test_forbidden_keys_are_absent(self):
        document = self.document()
        self.assertEqual(public_dashboard.forbidden_keys(document), [])
        text = json.dumps(document)
        for word in ('401000', 'game_id', 'venue', 'Fictional Stadium', 'fbs-sched', 'fbs-results', 'w13-update',
                     'run_token', 'stored_at', 'sha256', self.world.reference['model_id'], 'd' * 64, 'odds', 'spread',
                     'moneyline', 'betting_line', '"id"', 'home_id', 'away_id'):
            self.assertNotIn(word, text)
        for planted in ({'game_id': '1'}, {'venue': 'x'}, {'run_token': 'x'}, {'nested': [{'predictions_sha256': 'x'}]},
                        {'spread': 1}, {'team_id': 1}, {'capture_token': 'x'}, {'s3_bucket': 'x'}):
            self.assertTrue(public_dashboard.forbidden_keys(dict(document, extra=planted)), planted)
            with self.assertRaises(DashboardError):
                public_dashboard.check_public(dict(document, extra=planted))

    def test_every_reason_code_has_plain_language_text(self):
        self.assertEqual(set(public_dashboard.RESULT_REASONS), set(results.UNSCORED_REASONS))
        self.assertEqual(public_dashboard.RESULT_REASONS['matchup_mismatch'],
                         'CFBD swapped home and away after the forecast; only exact matchups are scored.')
        codes = set(public_dashboard.EXCLUSION_REASONS)
        # Every reason the weekly contract can emit, produced by calling it.
        late = {'retrieved_at': '2026-12-02T00:00:00Z', 'source_availability': {'available_at': '2026-12-02T00:00:00Z'}}
        stale = {'retrieved_at': '2026-01-01T00:00:00Z'}
        row = {'completed': True, 'start_time_tbd': True, 'cutoff': '2026-11-30T00:00:00Z', 'home_id': 1, 'away_id': 2}
        emitted = set(weekly_contract.row_reasons(row, late, {y: late for y in range(2021, 2026)}, '2026-12-01T00:00:00Z',
                                                  previous={'cutoff': '2026-11-30T00:00:00Z', 'home_id': 3, 'away_id': 2}))
        emitted |= set(weekly_contract.row_reasons(dict(row, completed=False, start_time_tbd=False, cutoff='2026-12-05T00:00:00Z'),
                                                   stale, {}, '2026-12-01T00:00:00Z'))
        self.assertIn('stale_schedule_observation', emitted)
        # Every literal reason the dataset builder and the weekly worker append.
        literal = re.compile(r"""reasons\.append\(\s*f?["']([^"']+)["']\s*\)""")
        found = set()
        for name in ('src/features/dataset.py', 'src/pipeline/cloud_weekly.py'):
            found |= {code for code in literal.findall((ROOT / name).read_text())}
        expanded = {code.replace('{side}', side) for code in found for side in ('home', 'away')}
        expanded |= {side + '_history_not_before_forecast_cutoff' for side in ('home', 'away')}
        self.assertTrue({'missing_home_history', 'prediction_target_completed', 'kickoff_tbd'} <= expanded | emitted)
        for code in sorted(expanded | emitted | codes):
            public, text = public_dashboard.exclusion_text(code)
            self.assertNotEqual(public, 'other', code)
            self.assertTrue(text.startswith('Not forecast:') and text.endswith('.'), code)
        for code in results.UNSCORED_REASONS:
            public, text = public_dashboard.describe([code])
            self.assertEqual(public, [code])
            self.assertTrue(text and '_' not in text, code)
        self.assertEqual(public_dashboard.describe(['some_new_check']), (['other'], public_dashboard.OTHER_EXCLUSION))

    def test_stale_flag_after_two_days(self):
        as_of = datetime(2026, 12, 19, 13, 0, tzinfo=timezone.utc)
        self.assertFalse(self.document(now=as_of + timedelta(days=2))['stale'])
        self.assertTrue(self.document(now=as_of + timedelta(days=2, seconds=1))['stale'])

    def test_upcoming_becomes_unscored_once_kickoff_passes(self):
        document = self.document(now=datetime(2026, 12, 28, 0, 0, tzinfo=timezone.utc))
        post = {g['home_team']: g for g in self.games(document, 'postseason')}
        self.assertEqual((post['Home H']['status'], post['Home H']['reason_codes']), ('unscored', ['not_final']))
        self.assertEqual(post['Home H']['home_win_probability'], 0.62)

    def test_hash_and_model_checks_refuse_tampered_inputs(self):
        cases = []
        world = copy.deepcopy(self.world)
        key = 'results/2026/fbs-results-2026-20261219/results.json'
        world.objects[key] = (world.objects[key][0].replace(b'"season":2026', b'"season":2027'), world.objects[key][1])
        cases.append(world)
        world = copy.deepcopy(self.world)
        key = 'weekly/runs/' + digest(b'fbs-sched-2026-w14') + '/inference/predictions.csv'
        world.objects[key] = (world.objects[key][0].replace(b'0.4', b'0.9'), world.objects[key][1])
        cases.append(world)
        world = copy.deepcopy(self.world)
        key = 'weekly/runs/' + digest(b'w13-update') + '/preparation/dataset/prediction.csv'
        world.objects[key] = (world.objects[key][0] + b'x', world.objects[key][1])
        cases.append(world)
        world = copy.deepcopy(self.world)
        key = 'cloud-modeling/models/' + world.reference['model_id'] + '/evaluation.json'
        world.objects[key] = (encode(dict(EVALUATION, count=741)), world.objects[key][1])
        cases.append(world)
        for world in cases:
            with self.assertRaises(DashboardError):
                self.document(world=world)
        other = dict(self.world.reference, model_id='e' * 64)
        with self.assertRaises(DashboardError):
            public_dashboard.collect(self.world, other, self.week13)
        with self.assertRaises(DashboardError):
            public_dashboard.week13_outcomes(b'{}')
        with self.assertRaises(DashboardError):
            public_dashboard.week13_outcome_bundle(b'[]')

    def test_plain_python_scoring_matches_the_results_job(self):
        rng = random.Random(7)
        for _ in range(20):
            n = rng.randint(1, 40)
            labels = [rng.randint(0, 1) for _ in range(n)]
            probabilities = [rng.random() for _ in range(n)]
            ours = public_dashboard.scores(labels, probabilities)
            theirs, _ = evaluate_probabilities(labels, probabilities)
            for k in ('accuracy', 'brier_score', 'log_loss'):
                self.assertTrue(math.isclose(ours[k], theirs[k], rel_tol=1e-12, abs_tol=1e-12), k)
        forecast = {'game_id': '1', 'season': '2026', 'week': '14', 'home_id': '2', 'away_id': '3', 'cutoff': '2026-12-05T00:00:00Z'}
        base = {'game_id': '1', 'season': 2026, 'week': 14, 'home_id': 2, 'away_id': 3, 'completed': True,
                'start_date': '2026-12-05T00:00:00Z', 'observed_at': '2026-12-06T00:00:00Z', 'home_points': 7, 'away_points': 3}
        for record in (None, dict(base, completed=False), dict(base, home_id=3, away_id=2),
                       dict(base, observed_at='2026-12-04T00:00:00Z'), dict(base, start_date='2026-12-05T00:08:00Z'),
                       dict(base, away_points=7), base, dict(base, home_points=0)):
            self.assertEqual(public_dashboard.join(forecast, record), results.join(forecast, record))


class LeakScanTests(Fixture):
    def local_private_values(self):
        values = [os.environ.get('FBS_S3_BUCKET'), os.environ.get('FBS_S3_PREFIX'), BUCKET]
        env = ROOT / '.env'
        if env.exists():
            from dotenv import dotenv_values
            values += [dotenv_values(env).get(k) for k in ('FBS_S3_BUCKET', 'FBS_S3_PREFIX', 'FBS_ALERT_EMAIL')]
        return [v for v in values if v]

    def test_full_response_has_no_leaks(self):
        body = public_dashboard.render(self.document(), private_values=(BUCKET, PREFIX))
        text = body.decode()
        found = public_dashboard.leak_findings(text, self.local_private_values())
        self.assertEqual(found, [], 'leak scan found a pattern (values not shown)')
        self.assertIsNone(re.search(r'(?<![0-9])[0-9]{12}(?![0-9])', text))
        for needle in ('arn:', 's3://', '@'):
            self.assertNotIn(needle, text.lower())

    def test_leak_patterns_are_detected_without_echoing_values(self):
        secret = 'private-bucket-name'
        # Planted values are assembled at run time so the source itself carries no such literal.
        cases = {'account ' + '9' * 12 + ' here': 'twelve_digit_number', 'arn' + ':aws:s3:::x': 'arn', 's3' + '://x/y': 's3_uri',
                 'mail me at a' + '@' + 'b.example': 'at_sign'}
        for text, name in cases.items():
            self.assertIn(name, public_dashboard.leak_findings(text))
        self.assertEqual(public_dashboard.leak_findings('...PRIVATE-BUCKET-NAME...', [secret]), ['private_value'])
        self.assertNotIn(secret, repr(public_dashboard.leak_findings('x ' + secret, [secret])))
        self.assertEqual(public_dashboard.leak_findings('0.5829535095715588 and 2026-12-20T12:00:00Z'), [])
        document = self.document()
        with self.assertRaises(DashboardError):
            public_dashboard.render(dict(document, notes=['from ' + BUCKET]), private_values=(BUCKET, PREFIX))

    def test_saved_preview_passes_the_scan_when_present(self):
        previews = sorted((ROOT / 'data/processed/public-api-offline').glob('**/dashboard-preview.json'))
        if not previews:
            self.skipTest('no local preview')
        for preview in previews:
            text = preview.read_text()
            self.assertEqual(public_dashboard.leak_findings(text, self.local_private_values()), [], 'values not shown')
            self.assertEqual(public_dashboard.forbidden_keys(json.loads(text)), [])


class FakeBody(io.BytesIO):
    pass


class FakeS3:
    """boto3-like client over the world's objects, stored under the private prefix; lists in pages of two."""

    def __init__(self, world, fail=None):
        self.world, self.fail, self.calls = world, fail, []

    def get_object(self, Bucket, Key):
        self.calls.append(('get', Key))
        if self.fail:
            raise self.fail
        assert Bucket == BUCKET and Key.startswith(PREFIX + '/')
        content, stored = self.world.objects[Key[len(PREFIX) + 1:]]
        return {'Body': FakeBody(content), 'ContentLength': len(content), 'LastModified': datetime.fromisoformat(stored.replace('Z', '+00:00'))}

    def list_objects_v2(self, Bucket, Prefix, ContinuationToken=None):
        self.calls.append(('list', Prefix))
        assert Bucket == BUCKET and Prefix.startswith(PREFIX + '/')
        keys = [(PREFIX + '/' + k, v[1]) for k, v in sorted(self.world.objects.items()) if (PREFIX + '/' + k).startswith(Prefix)]
        start = int(ContinuationToken or 0)
        page = keys[start:start + 2]
        result = {'Contents': [{'Key': k, 'LastModified': datetime.fromisoformat(s.replace('Z', '+00:00'))} for k, s in page],
                  'IsTruncated': start + 2 < len(keys)}
        if result['IsTruncated']:
            result['NextContinuationToken'] = str(start + 2)
        return result


class HandlerTests(Fixture):
    def setUp(self):
        super().setUp()
        self.client = FakeS3(self.world)
        env = {'FBS_S3_BUCKET': BUCKET, 'FBS_S3_PREFIX': PREFIX, 'APPROVED_MODEL_REFERENCE': json.dumps(self.world.reference)}
        for item in (patch.dict(os.environ, env), patch.object(cloud_public_api.boto3, 'client', return_value=self.client),
                     patch.object(cloud_public_api, 'week13_rows', return_value=self.week13)):
            item.start()
            self.addCleanup(item.stop)

    def event(self, **extra):
        return dict({'version': '2.0', 'routeKey': 'GET /v1/dashboard', 'rawPath': '/v1/dashboard', 'rawQueryString': '',
                     'requestContext': {'http': {'method': 'GET', 'path': '/v1/dashboard'}}}, **extra)

    def test_success_returns_json_with_cache_header(self):
        response = cloud_public_api.handler(self.event(), None)
        self.assertEqual(response['statusCode'], 200)
        self.assertEqual(response['headers']['Content-Type'], 'application/json')
        self.assertEqual(response['headers']['Cache-Control'], 'public, max-age=300')
        self.assertNotIn('Access-Control-Allow-Origin', response['headers'])  # CORS belongs to the API, not the code
        document = json.loads(response['body'])
        self.assertEqual(set(document), TOP_LEVEL)
        self.assertFalse(any(k.startswith(PREFIX + '/') and 'results.json' in k for _, k in self.client.calls if _ == 'list'))

    def test_query_parameters_are_ignored(self):
        plain = cloud_public_api.handler(self.event(), None)
        cloud_public_api._cache.update(body=None, built=None)
        noisy = cloud_public_api.handler(self.event(rawQueryString='window=week13&refresh=1&key=../../x',
                                                    queryStringParameters={'window': 'week13', 'refresh': '1', 'key': '../../x'}),
                                         None)
        strip = lambda r: dict(json.loads(r['body']), generated_at=None)
        self.assertEqual(noisy['statusCode'], 200)
        self.assertEqual(strip(noisy), strip(plain))

    def test_document_is_cached_for_five_minutes(self):
        clock = [1000.0]
        with patch.object(cloud_public_api.time, 'monotonic', lambda: clock[0]):
            first = cloud_public_api.handler(self.event(), None)
            reads = len(self.client.calls)
            clock[0] += 299
            self.assertEqual(cloud_public_api.handler(self.event(), None)['body'], first['body'])
            self.assertEqual(len(self.client.calls), reads)
            clock[0] += 2
            cloud_public_api.handler(self.event(), None)
            self.assertGreater(len(self.client.calls), reads)

    def test_failure_returns_generic_503_and_logs_server_side(self):
        from botocore.exceptions import ClientError
        denied = ClientError({'Error': {'Code': 'AccessDenied', 'Message': 'denied for ' + BUCKET}}, 'GetObject')
        self.client.fail = denied
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            response = cloud_public_api.handler(self.event(), None)
        self.assertEqual(response['statusCode'], 503)
        self.assertEqual(json.loads(response['body']), cloud_public_api.UNAVAILABLE)
        self.assertEqual(response['headers']['Cache-Control'], 'no-store')
        for text in (response['body'], json.dumps(response['headers'])):
            self.assertNotIn(BUCKET, text)
            self.assertNotIn('AccessDenied', text)
        line = json.loads(output.getvalue())
        self.assertEqual(line, {'event': 'dashboard_build_failed', 'error_type': 'ClientError', 'aws_error_code': 'AccessDenied'})
        self.assertIsNone(cloud_public_api._cache['body'])  # a failure is never cached
        self.client.fail = None
        with patch.object(cloud_public_api.public_dashboard, 'build_document', side_effect=RuntimeError('internal ' + PREFIX)):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                response = cloud_public_api.handler(self.event(), None)
        self.assertEqual(response['statusCode'], 503)
        self.assertNotIn('internal', response['body'] + output.getvalue())
        self.assertEqual(json.loads(output.getvalue())['error_type'], 'RuntimeError')

    def test_other_routes_are_not_served(self):
        for event in (self.event(routeKey='GET /v1/other'), self.event(routeKey='POST /v1/dashboard'), {}, None, 'x'):
            response = cloud_public_api.handler(event, None)
            self.assertEqual(response['statusCode'], 404)
        self.assertEqual(self.client.calls, [])

    def test_reader_stays_inside_the_public_scope(self):
        reader = cloud_public_api.S3Reader(self.client, BUCKET, PREFIX)
        run = 'weekly/runs/' + 'a' * 64
        for key in (run + '/preparation/dataset/train.csv', run + '/claim.json', 'raw/cfbd/games/season=2026/x.json',
                    'results/2026/fbs-results-2026-20261219/claim.json', 'monitoring/alerts/x/alert.json',
                    '../results/2026/fbs-results-2026-20261219/complete.json', 'cloud-modeling/models/x/model.joblib'):
            with self.assertRaises(DashboardError):
                reader.get(key)
        for prefix in ('weekly/', 'results/', ''):
            with self.assertRaises(DashboardError):
                reader.list(prefix)
        listed = reader.list('results/2026/')
        self.assertEqual(len(listed), len([k for k in self.world.objects if k.startswith('results/2026/')]))
        self.assertGreater(len([c for c in self.client.calls if c[0] == 'list']), 1)  # pagination followed
        self.assertTrue(all(not k.startswith(PREFIX) for k, _ in listed))


class PackagingTests(unittest.TestCase):
    def setUp(self):
        self.template = json.loads((ROOT / 'infra/cloud-public-api.yaml').read_text())

    def refuses(self, mutate):
        template = copy.deepcopy(self.template)
        mutate(template)
        with self.assertRaises(packaging.TemplateError):
            packaging.validate_template(template)

    def test_real_template_passes(self):
        packaging.validate_template()

    def test_refuses_wrong_route_counts(self):
        def second_route(t):
            t['Resources']['OtherRoute'] = copy.deepcopy(t['Resources']['DashboardRoute'])
            t['Resources']['OtherRoute']['Properties']['RouteKey'] = 'GET /v1/raw'
        def no_route(t):
            del t['Resources']['DashboardRoute']
        def other_key(t):
            t['Resources']['DashboardRoute']['Properties']['RouteKey'] = 'ANY /{proxy+}'
        for mutate in (second_route, no_route, other_key):
            self.refuses(mutate)

    def test_refuses_cors_wildcards_and_extra_methods(self):
        cors = lambda t: t['Resources']['Api']['Properties']['CorsConfiguration']
        self.refuses(lambda t: cors(t).update(AllowOrigins=['*']))
        self.refuses(lambda t: cors(t).update(AllowOrigins=['https://hamptonabbott.com', 'https://*.vercel.app']))
        self.refuses(lambda t: cors(t).update(AllowHeaders=['*']))
        self.refuses(lambda t: cors(t).update(AllowMethods=['GET', 'OPTIONS', 'POST']))
        self.refuses(lambda t: cors(t).update(AllowCredentials=True))
        self.refuses(lambda t: t['Parameters']['AllowedOrigins'].update(Default='*'))
        self.refuses(lambda t: t['Parameters']['AllowedOrigins'].update(AllowedPattern='.*'))
        self.refuses(lambda t: t['Parameters']['AllowedOrigins'].pop('AllowedPattern'))
        self.refuses(lambda t: t['Resources']['Api']['Properties'].pop('CorsConfiguration'))

    def test_refuses_missing_throttling_and_access_logging(self):
        settings = lambda t: t['Resources']['DefaultStage']['Properties']
        self.refuses(lambda t: settings(t).pop('DefaultRouteSettings'))
        self.refuses(lambda t: settings(t)['DefaultRouteSettings'].update(ThrottlingRateLimit=50))
        self.refuses(lambda t: settings(t)['DefaultRouteSettings'].pop('ThrottlingBurstLimit'))
        self.refuses(lambda t: settings(t).update(AccessLogSettings={'DestinationArn': 'x', 'Format': '$context.requestId'}))

    def test_refuses_write_or_broad_permissions(self):
        statements = lambda t: t['Resources']['PublicApiRole']['Properties']['Policies'][0]['PolicyDocument']['Statement']
        for action in ('s3:PutObject', 's3:*', 's3:DeleteObject', 'secretsmanager:GetSecretValue', 'lambda:InvokeFunction',
                       'sns:Publish', 'logs:*'):
            self.refuses(lambda t, a=action: statements(t).append({'Effect': 'Allow', 'Action': [a], 'Resource': '*'}))
        self.refuses(lambda t: statements(t)[1].pop('Condition'))
        self.refuses(lambda t: statements(t)[0]['Resource'].append({'Fn::Sub': 'arn:${AWS::Partition}:s3:::${ProjectBucket}/${ProjectPrefix}/*'}))

    def test_refuses_missing_runtime_pin_and_other_function_settings(self):
        function = lambda t: t['Resources']['PublicApi']['Properties']
        self.refuses(lambda t: function(t).pop('RuntimeManagementConfig'))
        self.refuses(lambda t: function(t).update(RuntimeManagementConfig={'UpdateRuntimeOn': 'Auto'}))
        self.refuses(lambda t: function(t)['RuntimeManagementConfig'].update(RuntimeVersionArn='arn:aws:lambda:us-east-1::runtime:' + 'f' * 64))
        self.refuses(lambda t: function(t).update(ReservedConcurrentExecutions=10))
        self.refuses(lambda t: function(t).update(Timeout=900))
        self.refuses(lambda t: function(t).update(Timeout=10))
        integration = lambda t: next(r['Properties'] for r in t['Resources'].values()
                                     if r['Type'] == 'AWS::ApiGatewayV2::Integration')
        self.refuses(lambda t: integration(t).update(TimeoutInMillis=12000))
        self.refuses(lambda t: integration(t).update(TimeoutInMillis=31000))
        self.refuses(lambda t: function(t)['Environment']['Variables'].update(CFBD_SECRET_ARN='x'))
        self.refuses(lambda t: t['Resources']['ErrorsAlarm']['Properties'].update(AlarmActions=[]))

    def test_pin_equals_the_shared_constant_and_every_pinned_template(self):
        pin = self.template['Resources']['PublicApi']['Properties']['RuntimeManagementConfig']
        self.assertEqual(pin, packaging.weekly.RUNTIME_PIN)
        self.assertEqual(pin['UpdateRuntimeOn'], 'Manual')
        for name, function in (('cloud-weekly', 'Weekly'), ('cloud-monitoring', 'Monitor'), ('cloud-monitoring', 'Review'),
                               ('cloud-results', 'Results')):
            other = json.loads((ROOT / f'infra/{name}.yaml').read_text())['Resources'][function]['Properties']
            self.assertEqual(pin, other['RuntimeManagementConfig'], name)

    def test_notes_give_the_results_schedule_time(self):
        schedule = json.loads((ROOT / 'infra/cloud-results.yaml').read_text())['Resources']['ResultsSchedule']['Properties']
        self.assertEqual(schedule['ScheduleExpression'], 'cron(37 12 * * ? *)')
        self.assertIn('Results refresh once a day, shortly after 12:37 p.m. Eastern.', public_dashboard.NOTES)
        self.assertEqual(public_dashboard.NOTES[0],
                         'Each forecast shown was stored before kickoff. This is a demonstration, not approved for '
                         'operational use: the model was trained on 2022-2024 seasons, and when that historical data '
                         "was first published can't be verified.")

    def test_role_reads_only_named_prefixes_and_lists_only_results(self):
        role = self.template['Resources']['PublicApiRole']['Properties']['Policies'][0]['PolicyDocument']['Statement']
        allows = [s for s in role if s['Effect'] == 'Allow']
        actions = {a for s in allows for a in s['Action']}
        self.assertEqual(actions, {'s3:GetObject', 's3:ListBucket', 'logs:CreateLogStream', 'logs:PutLogEvents'})
        reads = [r['Fn::Sub'].split('${ProjectPrefix}/')[1] for s in allows if 's3:GetObject' in s['Action'] for r in s['Resource']]
        for key in ('results/2026/fbs-results-2026-20261219/results.json', 'weekly/runs/' + 'a' * 64 + '/inference/predictions.csv',
                    'cloud-modeling/models/${ModelId}/evaluation.json'):
            self.assertTrue(any(re.fullmatch(re.escape(p).replace(r'\*', '.*'), key) for p in reads), key)
        for key in ('raw/cfbd/games/season=2026/x.json', 'cloud-ingestion/runs/x/complete.json', 'monitoring/alerts/x/alert.json',
                    'weekly/runs/' + 'a' * 64 + '/preparation/dataset/train.csv',
                    'weekly/runs/' + 'a' * 64 + '/registered_model.json'):
            self.assertFalse(any(re.fullmatch(re.escape(p).replace(r'\*', '.*'), key) for p in reads), key)
        listing, = [s for s in allows if 's3:ListBucket' in s['Action']]
        self.assertEqual(listing['Condition'], {'StringEquals': {'s3:prefix': [{'Fn::Sub': '${ProjectPrefix}/results/2026/'}]}})

    def test_template_and_new_sources_carry_no_private_data(self):
        files = [ROOT / 'infra/cloud-public-api.yaml', ROOT / 'src/pipeline/public_dashboard.py',
                 ROOT / 'src/pipeline/cloud_public_api.py', ROOT / 'bin/package_cloud_public_api.py',
                 ROOT / 'bin/build_dashboard_preview.py']
        for path in files:
            text = path.read_text()
            self.assertIsNone(re.search(r'(?<![0-9])[0-9]{12}(?![0-9])', text), path.name)
            self.assertIsNone(re.search(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}', text), path.name)
        parameters = self.template['Parameters']
        for key in ('ProjectBucket', 'ProjectPrefix', 'CodeBucket', 'AlertTopicArn', 'ApprovedModelReference'):
            self.assertNotIn('Default', parameters[key], key)

    def test_archive_is_deterministic(self):
        entries = {'b.py': b'print(2)\n', 'a/c.json': b'{}\n'}
        first = packaging.archive_bytes(entries)
        self.assertEqual(first, packaging.archive_bytes(dict(reversed(list(entries.items())))))
        import zipfile
        with zipfile.ZipFile(io.BytesIO(first)) as archive:
            self.assertEqual(archive.namelist(), ['a/c.json', 'b.py'])
            self.assertTrue(all(i.date_time == (1980, 1, 1, 0, 0, 0) for i in archive.infolist()))

    def test_build_refuses_output_outside_ignored_evidence(self):
        with self.assertRaises(ValueError):
            packaging.build(ROOT / 'infra/public-api-package')
        with self.assertRaises(ValueError):
            packaging.build(ROOT / 'data/processed')

    def test_refuses_sources_importing_outside_the_package(self):
        with patch.object(packaging, 'ALLOWED_IMPORTS', packaging.ALLOWED_IMPORTS - {'boto3'}):
            with self.assertRaises(packaging.TemplateError):
                packaging.validate_template()


if __name__ == '__main__':
    unittest.main()
