"""Public dashboard document: one fixed, curated summary built from our own verified objects.

Inputs are read through a reader whose keys are relative to the private project prefix, so nothing
here ever sees, stores or prints the bucket or prefix. Everything is hash-verified the way the results
job verifies it:

- results objects are found from ``results/2026/<token>/complete.json`` and taken newest first by
  storage time; each ``results.json`` is accepted only if its SHA-256 equals its receipt's
  ``results_sha256``. Each results window (Week 14, Week 15, postseason) comes entirely from the
  newest object in which that window's final-score capture completed. Its ``scores_as_of`` is the
  time that capture was fetched from CFBD (the recorded ``retrieved_at``), which is earlier than the
  object's ``as_of`` when the results job reused an earlier day's capture. Only a window with no completed capture in any object shows
  ``outcome_capture_pending`` (from the newest object). Rows and metrics of one window never mix
  two objects;
- each weekly run used for a game is accepted only if its summary hashes to the value the results
  object recorded (Week 13: to the value pinned below), it is a finished, withheld run of the approved
  model for that week, and each file read from it matches the summary's ``artifact_sha256``;
- holdout metrics come from the approved model's ``evaluation.json`` by hash chain from the pinned
  training receipt, exactly as the results job reads them.

Week 13 predates the results job. Its forecasts come from the three stored Week 13 runs, and each game
takes its latest forecast stored before kickoff (the results job's rule; this is the 67-game group C,
of which the frozen-rule group B is a 63-game subset with identical probabilities). Its final scores
were captured once, locally, on November 30; a derived, hash-pinned copy (no raw CFBD fields) is built
by ``week13_outcome_bundle`` and shipped inside the Lambda package. Selection, join and metrics mirror
``src.pipeline.results`` in plain Python, so the public function needs no numpy or scikit-learn; the
tests check that both give the same answers.

The document holds derived outputs (our probabilities and accuracy metrics) and a small portion of
factual game data (team names as plain text, kickoff, neutral site, final score). It never holds game
IDs, venues, betting data, run tokens, storage keys, hashes other than the short model ID, or any
account, bucket, prefix or address. ``check_public`` enforces that before anything is returned.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import csv
import hashlib
import io
import json
import math
import re

SCHEMA_VERSION = 1
SEASON = 2026
# The training home-win rate (1,279 of 2,194 games) saved in the approved model's evaluation.json.
BASELINE_HOME_PROBABILITY = 0.5829535095715588
STALE_AFTER = timedelta(days=2)
ATTRIBUTION = 'Data provided by CollegeFootballData.com.'
DISCLAIMER = 'Model forecasts for analysis only; not betting advice. Not official NCAA, conference or school data.'
MODEL_TYPE = 'logistic regression, 3 features'
MODEL_FEATURES = ('Difference in prior-season win percentage (home minus away)',
                  'Difference in prior-season average scoring margin (home minus away)',
                  'Home field (0 at a neutral site, otherwise 1)')
TRAINING_SEASONS = '2022-2024'  # docs/model-card.md; the holdout season is checked against evaluation.json
HOLDOUT_SEASON = 2025
WINDOWS = ('week13', 'week14', 'week15', 'postseason')
RESULT_WINDOWS = ('week14', 'week15', 'postseason')
WINDOW_INFO = {'week13': ('Week 13', 13, 'regular'), 'week14': ('Week 14', 14, 'regular'),
               'week15': ('Week 15', 15, 'regular'), 'postseason': ('Postseason (bowls and playoff)', 1, 'postseason')}
# The three stored Week 13 runs, oldest first, with the SHA-256 of each weekly summary (complete.json).
WEEK13_RUNS = (('pm05-week13-fresh-20261120', '06791eea19181394541ae33aedf19cc5dd0a7ce139a124bb20a5efbec0406857'),
               ('pm07b-week13-paired-20261121', '9b149048cf1c3b2e1f6b493dc29e181808220f3cddc44b6e1ac78370d675cee1'),
               ('pm16-week13-20261123', '4168afd6be781630a3a559356e8733d270231e501527632c82f2f7610d2a9f4e'))
# outcomes.json from the single November 30 Week 13 capture (listed in its private results.sha256).
WEEK13_SOURCE_SHA256 = '7d3a138d917172ffa41c6b714ea8ffd2a72c799abc8a618607b4bd47a34daf5f'
# The derived bundle week13_outcome_bundle builds from that file; the Lambda refuses any other bytes.
WEEK13_OUTCOMES_SHA256 = 'ebb499de8056a41ebb1e494ae1ff0a58d8952cf1d3320860d1a4240bdbc92567'
WEEK13_OUTCOME_FIELDS = ('game_id', 'season', 'week', 'home_id', 'away_id', 'completed', 'start_date',
                         'observed_at', 'home_points', 'away_points')
WEEK13_BUNDLE_NAME = 'public_data/week13_outcomes.json'
RESULTS_PATH = re.compile(r'results/2026/(fbs-results-2026-[0-9]{8}(?:-[a-z0-9]{1,8})?)/complete\.json')
IDENTITY = ('season', 'week', 'home_id', 'away_id')
READ_WORKERS = 8  # runs are read in parallel; each run's own reads stay in order

# Plain-language text for every unscored reason the results job records.
RESULT_REASONS = {
    'no_final_record': 'No final score was found for this game (for example, it was postponed or canceled).',
    'not_final': 'The game was not final when results were last checked.',
    'matchup_mismatch': 'CFBD swapped home and away after the forecast; only exact matchups are scored.',
    'observed_before_kickoff': 'The latest final-score record was read before kickoff, so it cannot confirm the result.',
    'kickoff_mismatch': "The final record's kickoff time differs from the forecast's; only exact kickoffs are scored.",
    'tied_score': 'The game ended in a tie, which a win probability cannot score.',
    'ambiguous_simultaneous_forecasts': 'Two different forecasts were stored at the same moment, so neither is used.',
    'forecast_stored_after_kickoff': 'The forecast was stored after kickoff, so it does not count as a live forecast.',
    'outcome_capture_pending': 'Final scores for this week were not collected on the latest daily run; the next run tries again.',
}
# Plain-language text for every reason a weekly run can reject a game before forecasting it.
EXCLUSION_REASONS = {
    'missing_home_history': 'Not forecast: the home team has no prior-season results in our data, so the model has no inputs for it.',
    'missing_away_history': 'Not forecast: the away team has no prior-season results in our data, so the model has no inputs for it.',
    'home_history_not_before_cutoff': "Not forecast: the home team's prior-season results were not complete before kickoff.",
    'away_history_not_before_cutoff': "Not forecast: the away team's prior-season results were not complete before kickoff.",
    'home_history_not_before_forecast_cutoff': "Not forecast: the home team's prior-season results were not complete before the forecast cutoff.",
    'away_history_not_before_forecast_cutoff': "Not forecast: the away team's prior-season results were not complete before the forecast cutoff.",
    'prediction_target_completed': 'Not forecast: the game had already been played when the forecast ran.',
    'completed': 'Not forecast: the game had already been played when the forecast ran.',
    'target_uncompleted': 'Not forecast: the game was not completed.',
    'kickoff_tbd': 'Not forecast: the kickoff time was still to be determined when the forecast ran.',
    'scheduled_start_not_after_cutoff': 'Not forecast: the game was scheduled to start before the forecast cutoff.',
    'schedule_observed_at_or_after_cutoff': 'Not forecast: the schedule was read at or after the forecast cutoff.',
    'schedule_published_at_or_after_cutoff': 'Not forecast: the schedule was published at or after the forecast cutoff.',
    'stale_schedule_observation': 'Not forecast: the schedule reading was too old at the forecast cutoff.',
    'previous_schedule_started_before_cutoff': 'Not forecast: an earlier schedule showed the game starting before the forecast cutoff.',
    'revised_matchup_identity': 'Not forecast: the teams changed from an earlier schedule.',
}
# Season-specific history checks: <season>_observed_at_or_after_cutoff and <season>_published_at_or_after_cutoff.
SEASON_HISTORY_REASON = re.compile(r'(20[0-9]{2})_(observed|published)_at_or_after_cutoff')
SEASON_HISTORY_TEXT = {'observed': 'Not forecast: prior-season data was read at or after the forecast cutoff.',
                       'published': 'Not forecast: prior-season data was published at or after the forecast cutoff.'}
OTHER_EXCLUSION = 'Not forecast: the game failed a pipeline eligibility check.'
# A game unscored for one of these has no usable live forecast, so no probability is shown.
NO_FORECAST_REASONS = frozenset({'ambiguous_simultaneous_forecasts', 'forecast_stored_after_kickoff'})
NOTES = ('Each forecast shown was stored before kickoff. This is a demonstration, not approved for operational use: '
         "the model was trained on 2022-2024 seasons, and when that historical data was first published can't be verified.",
         'Unscored games are never counted as errors. A home win probability of at least 0.5 picks the home team.',
         'A few weeks of games are an early check, not proof; the 2025 holdout is a separate population.',
         'Week 13 shows each game\'s latest forecast stored before kickoff (67 games); the pre-registered '
         'Week 13 evaluation covered 63 of them with the same probabilities.',
         'Results refresh once a day, shortly after 12:37 p.m. Eastern.')

# Keys a public document must never contain (any depth), and fragments no key may contain.
FORBIDDEN_KEYS = frozenset({'game_id', 'id', 'home_id', 'away_id', 'venue', 'venue_id', 'run_id', 'run_token',
                            'forecast_run_token', 'results_token', 'capture_token', 'stored_at', 'forecast_stored_at',
                            'observed_at', 'retrieved_at', 'source_snapshot_id', 'source_row_index', 'model_reference',
                            'bucket', 'prefix', 'key', 'account', 'email', 'arn', 'url', 'odds', 'spread',
                            'moneyline', 'line', 'lines', 'over_under', 'betting'})
FORBIDDEN_KEY_PARTS = ('sha256', 'token', 'hash', 'snapshot', 'venue', 'odds', 'spread', 'moneyline', 'betting',
                       'bucket', 'prefix', 'account', 'email', 'arn')
LEAK_PATTERNS = (('twelve_digit_number', re.compile(r'(?<![0-9])[0-9]{12}(?![0-9])')),
                 ('arn', re.compile(r'arn:', re.IGNORECASE)), ('s3_uri', re.compile(r's3://', re.IGNORECASE)),
                 ('at_sign', re.compile('@')))


class DashboardError(ValueError):
    """A stored input is missing, inconsistent or fails a hash check; nothing is published."""


def digest(content):
    return hashlib.sha256(content).hexdigest()


def encode(value):
    """Canonical JSON bytes, the same encoding the pipeline hashes."""
    return (json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False) + '\n').encode()


def instant(value):
    return datetime.fromisoformat(value.replace('Z', '+00:00'))


def utc_text(moment):
    """UTC time to the second, ending in Z."""
    return moment.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')


def run_path(run_token):
    return 'weekly/runs/' + digest(run_token.encode())


# ---------------------------------------------------------------------------------------------- reasons

def exclusion_text(code):
    """(public code, plain text) for one exclusion reason; an unknown code is reported as 'other'."""
    if code in EXCLUSION_REASONS:
        return code, EXCLUSION_REASONS[code]
    match = SEASON_HISTORY_REASON.fullmatch(code)
    if match:
        return code, SEASON_HISTORY_TEXT[match.group(2)]
    return 'other', OTHER_EXCLUSION


def describe(codes):
    """(public codes, one plain-language sentence or several) for the reasons a game is unscored."""
    public, texts = [], []
    for code in codes:
        name, text = (code, RESULT_REASONS[code]) if code in RESULT_REASONS else exclusion_text(code)
        if name not in public:
            public.append(name)
        if text not in texts:
            texts.append(text)
    if not public:
        raise DashboardError('An unscored game needs a reason.')
    return public, ' '.join(texts)


# ------------------------------------------------------------------------------------- verified reading

def bound_hash(artifacts, relative_key):
    """The SHA-256 a receipt binds to one object, matched on the key below the private prefix."""
    found = [value for key, value in artifacts.items() if key.endswith('/' + relative_key)]
    if len(found) != 1:
        raise DashboardError('Input is not bound exactly once by its receipt.')
    return found[0]


def verified(reader, key, expected):
    content, stored_at = reader.get(key)
    if digest(content) != expected:
        raise DashboardError('Stored object hash mismatch.')
    return content, stored_at


def read_json(content):
    try:
        return json.loads(content)
    except ValueError:
        raise DashboardError('Stored object is not JSON.') from None


def csv_rows(content):
    return list(csv.DictReader(io.StringIO(content.decode())))


def results_objects(reader, model_reference):
    """Completed results objects, newest first by complete.json storage time, each read only when asked for."""
    found = []
    for key, stored_at in reader.list('results/2026/'):
        match = RESULTS_PATH.fullmatch(key)
        if match:
            found.append((instant(stored_at), match.group(1), key))
    if not found:
        raise DashboardError('No completed results object exists.')
    for _, token, key in sorted(found, reverse=True):
        yield read_results(reader, token, key, model_reference)


def read_results(reader, token, key, model_reference):
    """One completed results object, accepted only if it hashes to its receipt's results_sha256."""
    complete = read_json(reader.get(key)[0])
    if (complete.get('state') != 'completed' or complete.get('results_token') != token
            or complete.get('schema_version') != 1 or complete.get('operational_forecast_approved') is not False):
        raise DashboardError('Results receipt is not a completed version 1 receipt for its token.')
    relative = f'results/2026/{token}/results.json'
    if bound_hash(complete['artifact_sha256'], relative) != complete['results_sha256'] or len(complete['artifact_sha256']) != 1:
        raise DashboardError('Results receipt does not bind exactly its results object.')
    document = read_json(verified(reader, relative, complete['results_sha256'])[0])
    if (document.get('schema_version') != 1 or document.get('results_token') != token or document.get('season') != SEASON
            or document.get('as_of') != complete.get('as_of') or document.get('model_reference') != model_reference
            or document.get('baseline_home_probability') != BASELINE_HOME_PROBABILITY
            or document.get('operational_forecast_approved') is not False or set(document.get('windows', {})) != set(RESULT_WINDOWS)):
        raise DashboardError('Results object does not match its receipt, the approved model or schema version 1.')
    return document


def model_evaluation(reader, model_reference):
    """The approved model's evaluation.json, by hash chain from the pinned training receipt."""
    receipt_key = 'cloud-modeling/training/' + model_reference['training_token_sha256'] + '/complete.json'
    receipt = read_json(verified(reader, receipt_key, model_reference['training_receipt_sha256'])[0])
    if receipt.get('model_id') != model_reference['model_id'] or receipt.get('state') != 'completed':
        raise DashboardError('Training receipt does not belong to the approved model.')
    key = 'cloud-modeling/models/' + model_reference['model_id'] + '/evaluation.json'
    evaluation = read_json(verified(reader, key, receipt['artifact_sha256']['evaluation.json'])[0])
    if (evaluation.get('constant_training_home_win_rate') != BASELINE_HOME_PROBABILITY
            or evaluation.get('evaluation_seasons') != [HOLDOUT_SEASON]):
        raise DashboardError('Model evaluation differs from the approved baseline or holdout season.')
    return evaluation


def read_run(reader, run_token, window, model_reference, summary_sha256, predictions_sha256=None):
    """One finished forecasting run, checked as the results job checks it, plus the files the page needs."""
    _, week, season_type = WINDOW_INFO[window]
    base = run_path(run_token)
    summary = read_json(verified(reader, base + '/complete.json', summary_sha256)[0])
    request = summary.get('request', {})
    if (summary.get('workflow_completed') is not True or summary.get('state') != 'withheld'
            or request.get('run_token') != run_token or request.get('season') != SEASON or request.get('week') != week
            or request.get('season_type', 'regular') != season_type):
        raise DashboardError('Forecasting run summary does not match its token.')
    if summary.get('model_reference') != model_reference or request.get('model_reference') != model_reference:
        raise DashboardError('Forecasting run used a model other than the approved one.')
    artifacts = summary['artifact_sha256']
    def read(name):
        return verified(reader, base + '/' + name, bound_hash(artifacts, base + '/' + name))
    predictions_raw, stored_at = read('inference/predictions.csv')
    if predictions_sha256 is not None and digest(predictions_raw) != predictions_sha256:
        raise DashboardError('Forecasting run predictions differ from the results object.')
    predictions = csv_rows(predictions_raw)
    if probability_errors(predictions):
        raise DashboardError('Invalid or duplicate predictions in one forecasting run.')
    for row in predictions:
        if (str(row['season']), str(row['week'])) != (str(SEASON), str(week)):
            raise DashboardError('Prediction row is outside its run week.')
    dataset = {row['game_id']: row for row in csv_rows(read('preparation/dataset/prediction.csv')[0])}
    eligibility = read_json(read('preparation/eligibility.json')[0])
    return {'run_token': run_token, 'window': window, 'stored_at': stored_at, 'predictions': predictions,
            'neutral_site': {key: _flag(row['neutral_site']) for key, row in dataset.items()},
            'rejected': {str(row['game_id']): row for row in eligibility['rejected']}}


def _flag(value):
    if value in (True, 'True', 'true', '1', 1):
        return True
    if value in (False, 'False', 'false', '0', 0):
        return False
    raise DashboardError('Neutral-site flag is not a boolean.')


def probability_errors(rows):
    """The same validity check monitoring_metrics.probability_errors applies to one run."""
    count, ids = 0, set()
    for row in rows:
        try:
            home, away = float(row['home_win_probability']), float(row['away_win_probability'])
            if row['game_id'] in ids:
                raise ValueError()
            ids.add(row['game_id'])
            if not all(math.isfinite(v) and 0 <= v <= 1 for v in (home, away)) or not math.isclose(home + away, 1, abs_tol=1e-12):
                raise ValueError()
        except (KeyError, ValueError, TypeError):
            count += 1
    return count


# ---------------------------------------------------------------------------- Week 13 outcome bundle

def week13_outcome_bundle(outcomes_json):
    """Derived Week 13 final-score bundle from the private outcomes.json; only the fields the join uses."""
    if digest(outcomes_json) != WEEK13_SOURCE_SHA256:
        raise DashboardError('Week 13 outcomes file differs from the recorded capture.')
    rows = read_json(outcomes_json)
    kept = sorted(({k: row[k] for k in WEEK13_OUTCOME_FIELDS} for row in rows), key=lambda r: str(r['game_id']))
    if any(row['season'] != SEASON or row['week'] != 13 for row in kept) or len({str(r['game_id']) for r in kept}) != len(kept):
        raise DashboardError('Week 13 outcomes contain a row outside 2026 Week 13 or a duplicate game.')
    return encode({'schema_version': 1, 'source_sha256': WEEK13_SOURCE_SHA256, 'rows': kept})


def week13_outcomes(content, expected=None):
    """Rows of the packaged Week 13 bundle, refused unless its SHA-256 is the pinned value."""
    if digest(content) != (expected or WEEK13_OUTCOMES_SHA256):
        raise DashboardError('Packaged Week 13 outcomes differ from the pinned bundle.')
    bundle = read_json(content)
    if bundle.get('schema_version') != 1 or bundle.get('source_sha256') != WEEK13_SOURCE_SHA256:
        raise DashboardError('Packaged Week 13 outcomes have an unknown source.')
    return bundle['rows']


# ------------------------------------------------------ selection, join and metrics (as results.py)

def _forecast_view(row):
    return (str(row['home_win_probability']), row['cutoff'], str(row['home_id']), str(row['away_id']),
            str(row['season']), str(row['week']))


def select(forecasts):
    """({game_id: forecast}, [(row, reason)]): latest forecast stored strictly before its kickoff (results.select)."""
    candidates, late = {}, {}
    for row in forecasts:
        key = str(row['game_id'])
        if instant(row['stored_at']) < instant(row['cutoff']):
            candidates.setdefault(key, []).append(row)
        else:
            late[key] = row
    selected, unscored = {}, []
    for key, rows in candidates.items():
        latest = max(instant(r['stored_at']) for r in rows)
        top = [r for r in rows if instant(r['stored_at']) == latest]
        if len({_forecast_view(r) for r in top}) > 1:
            unscored.append((top[0], 'ambiguous_simultaneous_forecasts'))
            continue
        selected[key] = sorted(top, key=lambda r: r['run_token'])[0]
    for key, row in late.items():
        if key not in candidates:
            unscored.append((row, 'forecast_stored_after_kickoff'))
    return selected, unscored


def latest_outcomes(outcomes, as_of):
    """Latest observation per game; observations after as_of and same-time conflicts are refused."""
    latest = {}
    for row in outcomes:
        key = str(row['game_id'])
        if instant(row['observed_at']) > instant(as_of):
            raise DashboardError('Outcome observed after as_of.')
        if key in latest and row['observed_at'] == latest[key]['observed_at'] and row != latest[key]:
            raise DashboardError('Conflicting same-time outcomes.')
        if key not in latest or instant(row['observed_at']) > instant(latest[key]['observed_at']):
            latest[key] = row
    return latest


def join(row, outcome):
    """(label, None) for a scored game or (None, reason), with results.join's checks in its order."""
    if outcome is None:
        return None, 'no_final_record'
    if not outcome['completed']:
        return None, 'not_final'
    if any(str(outcome[k]) != str(row[k]) for k in IDENTITY):
        return None, 'matchup_mismatch'
    if instant(outcome['observed_at']) <= instant(row['cutoff']):
        return None, 'observed_before_kickoff'
    if instant(outcome['start_date']) != instant(row['cutoff']):
        return None, 'kickoff_mismatch'
    if outcome['home_points'] == outcome['away_points']:
        return None, 'tied_score'
    return int(outcome['home_points'] > outcome['away_points']), None


def scores(labels, probabilities):
    """correct, accuracy, Brier score and log loss, as evaluate_probabilities computes them."""
    n = len(labels)
    correct = sum(int(p >= 0.5) == y for y, p in zip(labels, probabilities))
    eps = 2.220446049250313e-16  # float64 machine epsilon, scikit-learn's clipping bound
    clipped = [min(max(p, eps), 1 - eps) for p in probabilities]
    return {'correct': correct, 'accuracy': correct / n,
            'brier_score': math.fsum((p - y) ** 2 for y, p in zip(labels, probabilities)) / n,
            'log_loss': -math.fsum(y * math.log(p) + (1 - y) * math.log(1 - p) for y, p in zip(labels, clipped)) / n}


# ---------------------------------------------------------------------------------------- collection

def collect(reader, model_reference, week13_rows):
    """Read and verify everything the document needs. Returns plain data for build_document."""
    objects = results_objects(reader, model_reference)
    newest = next(objects)
    chosen, remaining = choose_windows(newest, objects)
    evaluation = model_evaluation(reader, model_reference)
    recorded = {}
    for window in RESULT_WINDOWS:
        document = chosen[window]['results']
        if any(abs(evaluation['model'][k] - document['holdout'][k]) > 1e-12 for k in ('brier_score', 'log_loss')):
            raise DashboardError('Results holdout differs from the approved model evaluation.')
        runs_listed = {r['run_token']: r for r in document['forecast_runs']}
        if len(runs_listed) != len(document['forecast_runs']):
            raise DashboardError('Results object lists a forecasting run twice.')
        cited = {g['forecast_run_token'] for g in document['games'] if g['window'] == window}
        cited |= {u['forecast_run_token'] for u in document['unscored'] if u['window'] == window}
        cited |= {e['run_token'] for e in document['excluded'] if e['window'] == window}
        if not cited <= set(runs_listed) or any(runs_listed[t]['window'] != window for t in cited):
            raise DashboardError('A game cites a forecasting run the results object does not list for its window.')
        for token in cited:
            if recorded.setdefault(token, runs_listed[token]) != runs_listed[token]:
                raise DashboardError('Two results objects record one forecasting run differently.')
    needed = set(recorded)
    jobs = [(t, recorded[t]['window'], recorded[t]['summary_sha256'], recorded[t]['predictions_sha256']) for t in sorted(needed)]
    jobs += [(t, 'week13', sha, None) for t, sha in WEEK13_RUNS]
    with ThreadPoolExecutor(max_workers=READ_WORKERS) as pool:
        loaded = list(pool.map(lambda job: read_run(reader, job[0], job[1], model_reference, job[2], job[3]), jobs))
    runs = {run['run_token']: run for run in loaded[:len(needed)]}
    for token, run in runs.items():
        if run['stored_at'] != recorded[token]['predictions_stored_at']:
            raise DashboardError('Forecast storage time differs from the results object.')
    week13 = loaded[len(needed):]
    return {'results': newest, 'windows': chosen, 'evaluation': evaluation, 'model_reference': model_reference,
            'runs': runs, 'week13_runs': week13, 'week13_outcomes': week13_rows}


def capture_completed(document, window):
    return (document['windows'][window].get('outcome_source') or {}).get('state') == 'completed'


def scores_fetched_at(document, window):
    """When this window's final scores were fetched from CFBD, as its completed capture recorded.

    Regular weeks reuse one capture on later days, so this can be days before the object's as_of. Every
    game scored in the window must have been observed at exactly that time.
    """
    fetched = document['windows'][window]['outcome_source'].get('retrieved_at')
    if not isinstance(fetched, str) or instant(fetched) > instant(document['as_of']):
        raise DashboardError('A completed capture has no valid fetch time.')
    if any(g['observed_at'] != fetched for g in document['games'] if g['window'] == window):
        raise DashboardError('A scored game was not observed at its capture fetch time.')
    return fetched


def choose_windows(newest, older):
    """Per results window, the newest object whose final-score capture for that window completed.

    older yields the remaining objects newest first and is read only while a window still lacks a
    completed capture. A window with no completed capture anywhere uses the newest object (its games
    then show outcome_capture_pending) and has no scores_as_of. Each window comes from exactly one object,
    and its scores_as_of is that object's capture fetch time, not the time of the results run.
    """
    chosen = {w: {'results': newest, 'scores_as_of': scores_fetched_at(newest, w)}
              for w in RESULT_WINDOWS if capture_completed(newest, w)}
    remaining = [w for w in RESULT_WINDOWS if w not in chosen]
    while remaining:
        document = next(older, None)
        if document is None:
            break
        for window in [w for w in remaining if capture_completed(document, w)]:
            chosen[window] = {'results': document, 'scores_as_of': scores_fetched_at(document, window)}
            remaining.remove(window)
    for window in remaining:
        chosen[window] = {'results': newest, 'scores_as_of': None}
    return chosen, remaining


# ------------------------------------------------------------------------------------------ building

def _prediction(run, game_id):
    found = [row for row in run['predictions'] if str(row['game_id']) == str(game_id)]
    if len(found) != 1:
        raise DashboardError('A game is missing from the forecasting run it cites.')
    return found[0]


def _neutral(run, game_id):
    if str(game_id) not in run['neutral_site']:
        raise DashboardError('A game has no neutral-site flag in its forecasting run.')
    return run['neutral_site'][str(game_id)]


def _entry(away, home, kickoff, neutral, probability):
    if not all(isinstance(v, str) and v.strip() for v in (away, home)):
        raise DashboardError('Team names must be plain text.')
    return {'away_team': away, 'home_team': home, 'kickoff': utc_text(instant(kickoff)), 'neutral_site': neutral,
            'home_win_probability': None if probability is None else round(float(probability), 3)}


def _unscored(entry, codes, generated_at, has_forecast):
    if has_forecast and instant(entry['kickoff']) > generated_at:
        entry['status'] = 'upcoming'
    else:
        entry['status'] = 'unscored'
        entry['reason_codes'], entry['reason'] = describe(codes)
    return entry


def week13_games(sources, generated_at):
    """Week 13 entries and scored (label, probability) pairs, by the results job's rules."""
    forecasts, rejected, by_token = [], [], {}
    for run in sources['week13_runs']:
        by_token[run['run_token']] = run
        for row in run['predictions']:
            forecasts.append(dict(row, stored_at=run['stored_at'], run_token=run['run_token']))
        rejected += [(key, run) for key in run['rejected']]
    selected, late = select(forecasts)
    as_of = max(row['observed_at'] for row in sources['week13_outcomes'])
    outcomes = latest_outcomes(sources['week13_outcomes'], as_of)
    entries, pairs = [], []
    for key, row in selected.items():
        run = by_token[row['run_token']]
        entry = _entry(row['away_team'], row['home_team'], row['cutoff'], _neutral(run, key), row['home_win_probability'])
        label, reason = join(row, outcomes.get(key))
        if reason:
            entries.append(_unscored(entry, [reason], generated_at, True))
            continue
        outcome, probability = outcomes[key], float(row['home_win_probability'])
        entry.update(status='scored', final_score={'away': int(outcome['away_points']), 'home': int(outcome['home_points'])},
                     correct=int(probability >= 0.5) == label)
        entries.append(entry)
        pairs.append((label, probability))
    for row, reason in late:
        run = by_token[row['run_token']]
        entry = _entry(row['away_team'], row['home_team'], row['cutoff'], _neutral(run, row['game_id']), None)
        entries.append(_unscored(entry, [reason], generated_at, False))
    forecast_ids = set(selected) | {str(row['game_id']) for row, _ in late}
    excluded = {}
    for key, run in rejected:  # runs are oldest first, so the last run that rejected a game wins
        if key not in forecast_ids:
            excluded[key] = run
    for key, run in excluded.items():
        row = run['rejected'][key]
        entry = _entry(row['away_team'], row['home_team'], row['cutoff'], _flag(row['neutral_site']), None)
        entries.append(_unscored(entry, sorted(row['reasons']), generated_at, False))
    return entries, pairs


def result_games(sources, window, generated_at):
    """Entries and scored (label, probability) pairs for one results window, all from its one chosen object."""
    results, runs = sources['windows'][window]['results'], sources['runs']
    entries, pairs = [], []
    for game in (g for g in results['games'] if g['window'] == window):
        run = runs[game['forecast_run_token']]
        row = _prediction(run, game['game_id'])
        matchup = game['matchup']
        if (float(row['home_win_probability']) != game['home_win_probability'] or row['cutoff'] != game['kickoff']
                or (row['away_team'], row['home_team']) != (matchup['away_team'], matchup['home_team'])):
            raise DashboardError('Scored game differs from its stored forecast.')
        entry = _entry(matchup['away_team'], matchup['home_team'], game['kickoff'], _neutral(run, game['game_id']),
                       game['home_win_probability'])
        entry.update(status='scored', final_score={'away': int(game['final_score']['away']), 'home': int(game['final_score']['home'])},
                     correct=bool(game['correct']))
        entries.append(entry)
        pairs.append((int(game['home_won']), float(game['home_win_probability'])))
    for item in (u for u in results['unscored'] if u['window'] == window):
        run = runs[item['forecast_run_token']]
        row = _prediction(run, item['game_id'])
        if row['cutoff'] != item['kickoff']:
            raise DashboardError('Unscored game differs from its stored forecast.')
        has_forecast = item['reason'] not in NO_FORECAST_REASONS
        entry = _entry(row['away_team'], row['home_team'], item['kickoff'], _neutral(run, item['game_id']),
                       row['home_win_probability'] if has_forecast else None)
        entries.append(_unscored(entry, [item['reason']], generated_at, has_forecast))
    for item in (e for e in results['excluded'] if e['window'] == window):
        run = runs[item['run_token']]
        row = run['rejected'].get(str(item['game_id']))
        if row is None or row['cutoff'] != item['kickoff']:
            raise DashboardError('Excluded game differs from its forecasting run.')
        entry = _entry(row['away_team'], row['home_team'], item['kickoff'], _flag(row['neutral_site']), None)
        entries.append(_unscored(entry, item['reasons'], generated_at, False))
    return entries, pairs


def summary(entries, pairs):
    """Counts and rounded metrics for one scope; metrics are null until a game is scored."""
    status = [e['status'] for e in entries]
    result = {'games': len(entries), 'forecasts': sum(e['home_win_probability'] is not None for e in entries),
              'scored': status.count('scored'), 'unscored': status.count('unscored'), 'upcoming': status.count('upcoming'),
              'correct': None, 'accuracy': None, 'brier_score': None, 'log_loss': None, 'baseline': None}
    if pairs:
        labels, probabilities = [y for y, _ in pairs], [p for _, p in pairs]
        model = scores(labels, probabilities)
        constant = scores(labels, [BASELINE_HOME_PROBABILITY] * len(labels))
        result.update({k: _metric(k, v) for k, v in model.items()})
        result['baseline'] = {k: _metric(k, v) for k, v in constant.items()}
    return result


def _metric(name, value):
    return value if name == 'correct' else round(value, 4)


def _cross_check(chosen, window_pairs):
    """The plain-Python metrics must equal the results job's own for every window (and in total when one object serves all)."""
    def same(recorded, pairs):
        if recorded['matched'] != len(pairs):
            return False
        if not pairs:
            return recorded['model'] is None
        labels, probabilities = [y for y, _ in pairs], [p for _, p in pairs]
        for name, values in (('model', probabilities), ('baseline', [BASELINE_HOME_PROBABILITY] * len(labels))):
            ours = scores(labels, values)
            theirs = recorded[name]
            if ours['correct'] != theirs['correct_picks'] or any(abs(ours[k] - theirs[k]) > 1e-9 for k in ('accuracy', 'brier_score', 'log_loss')):
                return False
        return True
    if not all(same(chosen[w]['results']['windows'][w], window_pairs[w]) for w in RESULT_WINDOWS):
        raise DashboardError('Dashboard metrics differ from the results object.')
    objects = {id(chosen[w]['results']) for w in RESULT_WINDOWS}
    if len(objects) == 1:
        combined = [p for w in RESULT_WINDOWS for p in window_pairs[w]]
        if not same(chosen[RESULT_WINDOWS[0]]['results']['cumulative'], combined):
            raise DashboardError('Dashboard metrics differ from the results object.')


def _order(entry):
    return (entry['kickoff'], entry['home_team'], entry['away_team'])


def build_document(sources, generated_at):
    """The public document. generated_at is an aware datetime; the output is checked by check_public."""
    results, evaluation, reference = sources['results'], sources['evaluation'], sources['model_reference']
    data_as_of = instant(results['as_of'])
    weeks, window_pairs, window_summaries = [], {}, {}
    for window in WINDOWS:
        if window == 'week13':
            entries, pairs = week13_games(sources, generated_at)
            scores_as_of = max(row['observed_at'] for row in sources['week13_outcomes'])
        else:
            entries, pairs = result_games(sources, window, generated_at)
            scores_as_of = sources['windows'][window]['scores_as_of']
        scores_as_of = None if scores_as_of is None else utc_text(instant(scores_as_of))
        entries.sort(key=_order)
        label, week, season_type = WINDOW_INFO[window]
        weeks.append({'window': window, 'label': label, 'season_type': season_type, 'week': week,
                      'scores_as_of': scores_as_of, 'games': entries})
        window_pairs[window] = pairs
        window_summaries[window] = dict(summary(entries, pairs), scores_as_of=scores_as_of)
    _cross_check(sources['windows'], window_pairs)
    every = [e for w in weeks for e in w['games']]
    holdout = {'season': HOLDOUT_SEASON, 'games': evaluation['count'],
               'brier_score': round(evaluation['model']['brier_score'], 4), 'log_loss': round(evaluation['model']['log_loss'], 4),
               'accuracy': round(evaluation['model']['accuracy'], 4)}
    constant = evaluation['constant_baseline']
    document = {
        'schema_version': SCHEMA_VERSION,
        'generated_at': utc_text(generated_at),
        'data_as_of': utc_text(data_as_of),
        'stale': generated_at - data_as_of > STALE_AFTER,
        'season': SEASON,
        'attribution': ATTRIBUTION,
        'disclaimer': DISCLAIMER,
        'model': {'model_id': reference['model_id'][:8], 'type': MODEL_TYPE, 'features': list(MODEL_FEATURES),
                  'training_seasons': TRAINING_SEASONS, 'holdout': holdout,
                  'baseline': {'description': 'Gives every game the training home-win rate, so it always picks the home team.',
                               'home_win_probability': BASELINE_HOME_PROBABILITY,
                               'holdout': {'brier_score': round(constant['brier_score'], 4),
                                           'log_loss': round(constant['log_loss'], 4),
                                           'accuracy': round(constant['accuracy'], 4)}}},
        'season_summary': {'overall': summary(every, [p for w in WINDOWS for p in window_pairs[w]]),
                           'windows': window_summaries},
        'weeks': weeks,
        'notes': list(NOTES),
    }
    check_public(document)
    return document


# ------------------------------------------------------------------------------------------- checks

def forbidden_keys(value, path=''):
    """Paths of keys a public document must not contain."""
    found = []
    if isinstance(value, dict):
        for key, item in value.items():
            lowered = key.lower()
            if lowered in FORBIDDEN_KEYS or any(part in lowered for part in FORBIDDEN_KEY_PARTS) or (
                    lowered.endswith('_id') and lowered != 'model_id'):
                found.append(path + '/' + key)
            found += forbidden_keys(item, path + '/' + key)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            found += forbidden_keys(item, f'{path}/{index}')
    return found


def leak_findings(text, private_values=()):
    """Names of leak patterns found in text; private values are compared, never returned or printed."""
    found = [name for name, pattern in LEAK_PATTERNS if pattern.search(text)]
    lowered = text.lower()
    if any(value and str(value).lower() in lowered for value in private_values):
        found.append('private_value')
    return found


def check_public(document, private_values=()):
    if forbidden_keys(document):
        raise DashboardError('Public document contains a forbidden key.')
    if leak_findings(json.dumps(document), private_values):
        raise DashboardError('Public document failed the leak scan.')
    return document


def render(document, private_values=()):
    """Compact JSON bytes for the response body, after the final checks."""
    check_public(document, private_values)
    return json.dumps(document, separators=(',', ':'), ensure_ascii=False).encode()
