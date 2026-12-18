"""Score stored forecasts against final scores. Pure functions: no AWS, no CFBD, no model loading.

Selection: each game takes its latest forecast whose predictions were stored (S3 storage time)
strictly before that forecast's own kickoff. Two different forecasts stored at the same instant are
ambiguous and leave the game unscored.

Join: the Week 13 rule, with the same checks in the same order as monitoring_metrics.performance.
The latest observation per game is used (conflicting same-time observations and observations after
as_of are refused). A game is scored only when its final record is completed, has the same season,
week and sides, was observed after kickoff, has a kickoff exactly equal to the forecast's kickoff,
and is not tied. Anything else is unscored with a reason and stays in the coverage denominator.

Metrics reuse evaluate_probabilities, the evaluator behind the holdout and the Week 13 results. A
performance issue uses monitor_contract.POLICY exactly as the monitoring report does. An issue means
a person investigates; nothing here retrains or approves anything.
"""

from collections import defaultdict

from src.evaluation.metrics import evaluate_probabilities
from src.pipeline.monitor_contract import POLICY
from src.pipeline.monitoring_metrics import instant, probability_errors
from src.pipeline.run_contract import ContractError, STATUS

SCHEMA_VERSION = 1
# The training home-win rate (1,279 of 2,194 games), saved as constant_training_home_win_rate in the
# approved model's evaluation.json. The constant baseline predicts it for every game.
BASELINE_HOME_PROBABILITY = 0.5829535095715588
WINDOWS = ('week14', 'week15', 'postseason')
IDENTITY = ('season', 'week', 'home_id', 'away_id')
UNSCORED_REASONS = ('no_final_record', 'not_final', 'matchup_mismatch', 'observed_before_kickoff',
                    'kickoff_mismatch', 'tied_score', 'ambiguous_simultaneous_forecasts',
                    'forecast_stored_after_kickoff', 'outcome_capture_pending')
LIMITATIONS = ['Forecasts are retrospective and operational approval is withheld.',
               'Missing or unfinished games are unscored, never counted as errors.',
               'A few weeks of games are an early check, not proof; the 2025 holdout is a separate population.']


def _forecast_view(row):
    """Fields that decide a score; two rows equal here are the same forecast."""
    return (str(row['home_win_probability']), row['cutoff'], str(row['home_id']), str(row['away_id']),
            str(row['season']), str(row['week']))


def select(forecasts):
    """Return ({game_id: forecast}, [unscored]) from rows carrying stored_at, run_token and window.

    Raises ContractError on invalid or duplicate probabilities inside one run.
    """
    by_run = defaultdict(list)
    for row in forecasts:
        by_run[row['run_token']].append(row)
    for rows in by_run.values():
        if probability_errors(rows):
            raise ContractError('Invalid or duplicate predictions in one forecasting run.')
    candidates, late = defaultdict(list), {}
    for row in forecasts:
        key = str(row['game_id'])
        if instant(row['stored_at']) < instant(row['cutoff']):
            candidates[key].append(row)
        else:
            late[key] = row
    selected, unscored = {}, []
    for key, rows in candidates.items():
        latest = max(instant(r['stored_at']) for r in rows)
        top = [r for r in rows if instant(r['stored_at']) == latest]
        if len({_forecast_view(r) for r in top}) > 1:
            unscored.append(_unscored(top[0], 'ambiguous_simultaneous_forecasts'))
            continue
        selected[key] = sorted(top, key=lambda r: r['run_token'])[0]
    for key, row in late.items():
        if key not in candidates:
            unscored.append(_unscored(row, 'forecast_stored_after_kickoff'))
    return selected, unscored


def latest_outcomes(outcomes, as_of):
    """Latest observation per game, refusing conflicts and observations after as_of (as performance does)."""
    latest = {}
    for row in outcomes:
        key = str(row['game_id'])
        if instant(row['observed_at']) > instant(as_of):
            raise ContractError('Outcome observed after results as_of.')
        if key in latest:
            previous = latest[key]
            if row['observed_at'] == previous['observed_at'] and row != previous:
                raise ContractError('Conflicting same-time outcomes.')
        if key not in latest or instant(row['observed_at']) > instant(latest[key]['observed_at']):
            latest[key] = row
    return latest


def _unscored(row, reason):
    return {'game_id': str(row['game_id']), 'window': row.get('window'), 'kickoff': row['cutoff'],
            'forecast_run_token': row.get('run_token'), 'reason': reason}


def join(row, outcome):
    """Return (label, None) for a scored game or (None, reason); same checks and order as performance."""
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


def game_row(row, outcome, label):
    p = float(row['home_win_probability'])
    pick = int(p >= 0.5)
    return {'game_id': str(row['game_id']), 'window': row['window'],
            'matchup': {'away_team': row['away_team'], 'home_team': row['home_team'],
                        'away_id': str(row['away_id']), 'home_id': str(row['home_id'])},
            'kickoff': row['cutoff'], 'home_win_probability': p, 'forecast_run_token': row['run_token'],
            'forecast_stored_at': row['stored_at'],
            'final_score': {'away': int(outcome['away_points']), 'home': int(outcome['home_points'])},
            'home_won': bool(label), 'picked_home': bool(pick), 'correct': pick == label,
            'brier_contribution': (p - label) ** 2,
            'baseline_brier_contribution': (BASELINE_HOME_PROBABILITY - label) ** 2,
            'observed_at': outcome['observed_at']}


def _scores(labels, probabilities):
    scores, _ = evaluate_probabilities(labels, probabilities)
    correct = sum(int(p >= 0.5) == y for y, p in zip(labels, probabilities))
    return {'correct_picks': correct, 'accuracy': scores['accuracy'],
            'brier_score': scores['brier_score'], 'log_loss': scores['log_loss']}


def summarize(forecast_count, games):
    """Counts and metrics for one scope; metrics are None until at least one game is matched."""
    matched = len(games)
    result = {'forecasts': forecast_count, 'matched': matched,
              'coverage': matched / forecast_count if forecast_count else None, 'model': None, 'baseline': None}
    if matched:
        labels = [int(g['home_won']) for g in games]
        result['model'] = _scores(labels, [g['home_win_probability'] for g in games])
        result['baseline'] = _scores(labels, [BASELINE_HOME_PROBABILITY] * matched)
    return result


def performance_issue(scope, summary, holdout):
    """Return a warning issue when POLICY's sample and coverage gates pass and the change exceeds a limit."""
    if (summary['matched'] < POLICY['minimum_labels'] or summary['coverage'] is None
            or summary['coverage'] < POLICY['minimum_outcome_coverage'] or summary['model'] is None):
        return None
    brier = summary['model']['brier_score'] - holdout['brier_score']
    loss = summary['model']['log_loss'] - holdout['log_loss']
    if brier > POLICY['brier_increase'] or loss > POLICY['log_loss_increase']:
        return {'code': 'results_performance_change_' + scope, 'severity': 'warning', 'count': summary['matched'],
                'brier_increase': brier, 'log_loss_increase': loss}
    return None


def score(forecasts, outcomes_by_window, as_of, holdout, pending_windows=(), windows=WINDOWS):
    """Select, join and summarize. outcomes_by_window maps window -> observation records.

    Windows in pending_windows have no usable final-score capture yet: their forecasts are unscored as
    outcome_capture_pending rather than joined to nothing.
    """
    selected, unscored = select(forecasts)
    latest = {w: latest_outcomes(outcomes_by_window.get(w, []), as_of) for w in windows}
    games = []
    for key, row in sorted(selected.items(), key=lambda item: (item[1]['cutoff'], item[0])):
        if row['window'] in pending_windows:
            unscored.append(_unscored(row, 'outcome_capture_pending'))
            continue
        outcome = latest[row['window']].get(key)
        label, reason = join(row, outcome)
        if reason:
            unscored.append(_unscored(row, reason))
        else:
            games.append(game_row(row, outcome, label))
    unscored.sort(key=lambda u: (u['kickoff'], u['game_id']))
    # Denominators count selected forecasts only: an ambiguous or after-kickoff row is not a usable forecast.
    forecast_games = {w: {k for k, r in selected.items() if r['window'] == w} for w in windows}
    if set().union(*forecast_games.values()) != set(selected):
        raise ContractError('A forecast belongs to no results window.')
    summaries = {}
    for w in windows:
        summaries[w] = summarize(len(forecast_games[w]), [g for g in games if g['window'] == w])
        summaries[w]['final_records_without_forecast'] = len(set(latest[w]) - forecast_games[w])
    cumulative = summarize(len(selected), games)
    issues = [i for i in (performance_issue(w, summaries[w], holdout) for w in windows) if i]
    total = performance_issue('cumulative', cumulative, holdout)
    if total:
        issues.append(total)
    return {'windows': summaries, 'cumulative': cumulative, 'games': games, 'unscored': unscored, 'issues': issues}


def document(token, as_of, model_reference, holdout, scored, sources, runs, excluded):
    """The results object: everything the public API needs and nothing private (no bucket, prefix or account)."""
    return dict(STATUS, schema_version=SCHEMA_VERSION, results_token=token, season=2026, as_of=as_of,
                model_reference=model_reference, holdout={'brier_score': holdout['brier_score'],
                                                          'log_loss': holdout['log_loss']},
                baseline_home_probability=BASELINE_HOME_PROBABILITY, policy=POLICY,
                windows={w: dict(scored['windows'][w], outcome_source=sources.get(w)) for w in WINDOWS},
                cumulative=scored['cumulative'], games=scored['games'], unscored=scored['unscored'],
                excluded=excluded, forecast_runs=runs, issues=scored['issues'],
                operational_forecast_approved=False, retraining_authorized=False, limitations=LIMITATIONS)
