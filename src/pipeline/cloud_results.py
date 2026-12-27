"""Daily results job: capture final scores, score stored forecasts, publish one immutable results object.

Final scores come only through the existing ingestion Lambda and capture contract, with this job's
own tokens. Regular weeks 14 and 15 are captured once: the first completed dated capture is reused
on later days. The postseason is captured once per day. A capture with no records at all is treated as
failed, because every window has scheduled games. Forecasting runs are found only from the
planner's deterministic run tokens; nothing lists the bucket or picks a "latest" object. Forecasts
are read from hash-checked weekly summaries, never recomputed, and no model is loaded.

The results for one day live at <prefix>/results/2026/<results token>/ and are never overwritten.
A claim fixes the observation time, so a repeat invocation for the same day returns the same object.
"""

from datetime import date, datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import tempfile

import boto3
from botocore.config import Config

from src.features import games
from src.ingestion.s3_storage import S3Store
from src.models import baseline
from src.pipeline import alert_notice, results
from src.pipeline.cloud_ingestion import create_once
from src.pipeline.cloud_monitoring import csv_rows
from src.pipeline.cloud_preparation import verify_origin
from src.pipeline.monitor_storage import alert, verified_object
from src.pipeline.run_contract import ContractError, STATUS, digest, encode, now

SEASON = 2026
# New York dates. The whole range is EST (UTC-5) with no DST change, as in weekly_planner.
NEW_YORK_STANDARD = timezone(timedelta(hours=-5))
FIRST_DATE, LAST_DATE = date(2026, 12, 17), date(2027, 1, 26)
POSTSEASON_RUN_DATES = (date(2026, 12, 12), date(2027, 1, 25))  # planner postseason firing dates
# window: (CFBD week, season type, token stem, fixed planner run tokens or None for dated postseason runs)
WINDOWS = {'week14': (14, 'regular', 'w14', ('fbs-sched-2026-w14', 'fbs-sched-2026-w14-r2')),
           'week15': (15, 'regular', 'w15', ('fbs-sched-2026-w15', 'fbs-sched-2026-w15-r2')),
           'postseason': (1, 'postseason', 'p01', None)}
EVENT_FIELDS = {'scheduled_time', 'schedule_arn', 'execution_id', 'attempt'}
SCHEDULED_TIME = r'[0-9]{4}-[0-9]{2}-[0-9]{2}T([01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9](\.[0-9]{1,6})?Z'
SCHEDULE_ARN = r'arn:aws(-[a-z]+)*:scheduler:[a-z0-9-]{1,32}:[0-9]{12}:schedule/default/fbs-results-daily'
LABEL = r'[a-z0-9]{1,8}'
CLIENT_CONFIG = Config(connect_timeout=5, read_timeout=200, retries={'mode': 'standard', 'total_max_attempts': 1})


class ResultsStore(S3Store):
    """Read pinned evidence; write only results objects and alert records (never data, models or runs)."""
    READ = ('weekly/runs/', 'cloud-ingestion/runs/', 'raw/cfbd/games/season=2026/', 'cloud-modeling/training/',
            'cloud-modeling/models/', 'results/', 'monitoring/alerts/')

    def _get(self, key, *, optional=False):
        if not isinstance(key, str) or not key.startswith(tuple(self.prefix+'/'+p for p in self.READ)):
            raise ContractError('Results read outside approved project domains.')
        if optional and self._listed(key) is None:
            return None
        return super()._get(key, optional=False)

    def _put(self, key, content):
        if not (key.startswith(self.prefix+'/results/') or re.fullmatch(
                re.escape(self.prefix)+r'/monitoring/alerts/[0-9a-f]{64}/alert\.json', key)):
            raise ContractError('Results cannot write pipeline, source or model data.')
        self._private_bucket()
        return super()._put(key, content)

    def _listed(self, key):
        result = self.client.list_objects_v2(Bucket=self.bucket, Prefix=key, MaxKeys=1)
        return next((item for item in result.get('Contents', []) if item.get('Key') == key), None)

    def stored_at(self, key):
        """S3 storage time of an existing immutable object, as UTC text ending in Z."""
        item = self._listed(key)
        if item is None or not isinstance(item.get('LastModified'), datetime):
            raise ContractError('Stored object time is unavailable.')
        return item['LastModified'].astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')


def new_york_date(moment):
    return moment.astimezone(NEW_YORK_STANDARD).date()


def read_event(event, clock):
    """Return (results date, label). Scheduler input or an explicit manual run with a required label."""
    if not isinstance(event, dict):
        raise ContractError('Results input must be a JSON object.')
    if set(event) == EVENT_FIELDS:
        if not isinstance(event['scheduled_time'], str) or not re.fullmatch(SCHEDULED_TIME, event['scheduled_time']):
            raise ContractError('scheduled_time must be UTC text ending in Z.')
        if not isinstance(event['schedule_arn'], str) or not re.fullmatch(SCHEDULE_ARN, event['schedule_arn']):
            raise ContractError('schedule_arn must name the fbs-results-daily schedule.')
        scheduled = datetime.fromisoformat(event['scheduled_time'])
        if scheduled > clock + timedelta(seconds=60):
            raise ContractError('Scheduled time is in the future.')
        day, label = new_york_date(scheduled), None
    elif set(event) == {'operation', 'schema_version', 'label'} and event['operation'] == 'manual':
        if type(event['schema_version']) is not int or event['schema_version'] != 1:
            raise ContractError('Manual results runs need schema_version 1.')
        if not isinstance(event['label'], str) or not re.fullmatch(LABEL, event['label']):
            raise ContractError('A manual run needs a 1-8 character lowercase label, so it never takes a scheduled token.')
        day, label = new_york_date(clock), event['label']
    else:
        raise ContractError('Expected scheduler context or an explicit manual run.')
    if not FIRST_DATE <= day <= LAST_DATE:
        raise ContractError('The results job runs only from 2026-12-17 through 2027-01-26 (New York).')
    return day, label


def token(stem, day, label=None):
    value = f'fbs-results-{SEASON}' + (f'-{stem}' if stem else '') + f'-{day:%Y%m%d}' + (f'-{label}' if label else '')
    if not re.fullmatch(r'[a-z0-9][a-z0-9-]{7,63}', value):
        raise ContractError('Derived results token violates the token contract.')
    return value


def capture_event(window, capture_token):
    week, season_type, _, _ = WINDOWS[window]
    event = {'schema_version': 1, 'season': SEASON, 'week': week, 'idempotency_token': capture_token}
    if season_type == 'postseason':
        event['season_type'] = 'postseason'
    return event


def receipt_reference(store, capture_token):
    """('completed', source reference), ('failed', None) or ('absent', None) for one capture token.

    An empty CFBD response is stored as a completed capture, but it holds no final scores, so it counts as
    failed here. It is never reused or refetched; the next day's token makes the next capture. A response
    with games but no finished ones is still completed.
    """
    hashed = digest(capture_token.encode())
    base = store.prefix+'/cloud-ingestion/runs/'+hashed
    receipt = store._get(base+'/complete.json', optional=True)
    if receipt is None:
        return ('failed' if store._get(base+'/failure.json', optional=True) is not None else 'absent'), None
    completed = baseline.read_json(receipt)
    if completed['record_count'] == 0:
        return 'failed', None
    return 'completed', {'season': SEASON, 'manifest_name': completed['manifest_key'].rsplit('/', 1)[1],
                         'raw_sha256': completed['raw_sha256'], 'manifest_sha256': completed['manifest_sha256'],
                         'capture_token_sha256': hashed, 'capture_receipt_sha256': digest(receipt)}


def final_scores(store, window, day, label, invoke_capture):
    """Return (capture token, state, reference). Regular weeks reuse their first completed dated capture."""
    _, season_type, stem, _ = WINDOWS[window]
    if season_type == 'regular':
        for offset in range((day - FIRST_DATE).days):
            earlier = token(stem, FIRST_DATE + timedelta(days=offset))
            state, reference = receipt_reference(store, earlier)
            if state == 'completed':
                return earlier, state, reference
    capture_token = token(stem, day, label)
    state, reference = receipt_reference(store, capture_token)
    if state == 'absent':
        # The ingestion Lambda's own claim makes a repeat invocation observe, never refetch.
        result = invoke_capture(capture_event(window, capture_token))
        state, reference = receipt_reference(store, capture_token)
        if state == 'absent':
            state = 'failed' if result.get('state') == 'failed' else 'pending'
    return capture_token, state, reference


def outcome_rows(store, reference, window, directory):
    """Verified, normalized final-score records for one capture, built exactly as later_outcomes builds them."""
    week, season_type, _, _ = WINDOWS[window]
    path = store.download_raw(SEASON, reference['manifest_name'], directory)
    snapshot = games.load_snapshot(path)
    source = snapshot.source
    if any(source[k] != reference[k] for k in ('raw_sha256', 'manifest_sha256')):
        raise ContractError('Final-score snapshot hash mismatch.')
    params = source['request_parameters']
    if params.get('year') != SEASON or params.get('week') != week or params.get('seasonType') != season_type:
        raise ContractError('Final-score capture does not match its results window.')
    verify_origin(store, reference, source, (path.parent/source['raw_file']).read_bytes(), path.read_bytes())
    normalized, _, quality = games._normalize(snapshot)
    rows = [dict(row, game_id=str(row['id']), observed_at=source['retrieved_at']) for row in normalized]
    return rows, {'capture_token_sha256': reference['capture_token_sha256'],
                  'capture_receipt_sha256': reference['capture_receipt_sha256'],
                  'raw_sha256': reference['raw_sha256'], 'manifest_sha256': reference['manifest_sha256'],
                  'retrieved_at': source['retrieved_at'], 'counts': quality['counts']}


def run_tokens(window, day):
    fixed = WINDOWS[window][3]
    if fixed is not None:
        return fixed
    first, last = POSTSEASON_RUN_DATES
    tokens, current = [], first
    while current <= min(day, last):
        stem = f'fbs-sched-{SEASON}-p01-{current:%Y%m%d}'
        tokens += [stem, stem+'-r2']
        current += timedelta(days=1)
    return tuple(tokens)


def forecast_run(store, run_token, window, model_reference, as_of):
    """Rows of one finished forecasting run, or None if that run does not exist or was stored after as_of."""
    week, season_type, _, _ = WINDOWS[window]
    base = store.prefix+'/weekly/runs/'+digest(run_token.encode())
    raw = store._get(base+'/complete.json', optional=True)
    if raw is None or results.instant(store.stored_at(base+'/complete.json')) > results.instant(as_of):
        return None
    summary = baseline.read_json(raw)
    request = summary.get('request', {})
    if (summary.get('workflow_completed') is not True or summary.get('state') != 'withheld'
            or request.get('run_token') != run_token or request.get('season') != SEASON or request.get('week') != week
            or request.get('season_type', 'regular') != season_type):
        raise ContractError('Forecasting run summary does not match its planner token.')
    if summary['model_reference'] != model_reference or request['model_reference'] != model_reference:
        raise ContractError('Forecasting run used a model other than the approved one.')
    def read(name):
        key = base+'/'+name
        if key not in summary['artifact_sha256']:
            raise ContractError('Forecast input is not bound by the weekly summary.')
        return verified_object(store, key, summary['artifact_sha256'][key])
    predictions = csv_rows(read('inference/predictions.csv'))
    stored_at = store.stored_at(base+'/inference/predictions.csv')
    eligibility = baseline.read_json(read('preparation/eligibility.json'))
    rows = []
    for row in predictions:
        if (str(row['season']), str(row['week'])) != (str(SEASON), str(week)):
            raise ContractError('Prediction row is outside its run week.')
        rows.append(dict(row, run_token=run_token, stored_at=stored_at, window=window))
    excluded = [{'game_id': str(r['game_id']), 'window': window, 'kickoff': r['cutoff'], 'run_token': run_token,
                 'reasons': sorted(r['reasons'])} for r in eligibility['rejected']]
    meta = {'run_token': run_token, 'window': window, 'summary_sha256': digest(raw),
            'predictions_sha256': summary['artifact_sha256'][base+'/inference/predictions.csv'],
            'predictions_stored_at': stored_at, 'forecast_cutoff': request['forecast_cutoff'], 'forecasts': len(rows)}
    return rows, excluded, meta


def holdout(store, model_reference):
    """Holdout metrics from the approved model's evaluation.json, by hash chain from the pinned receipt."""
    ledger = store.prefix+'/cloud-modeling/training/'+model_reference['training_token_sha256']
    receipt = baseline.read_json(verified_object(store, ledger+'/complete.json', model_reference['training_receipt_sha256']))
    if receipt.get('model_id') != model_reference['model_id'] or receipt.get('state') != 'completed':
        raise ContractError('Training receipt does not belong to the approved model.')
    key = store.prefix+'/cloud-modeling/models/'+model_reference['model_id']+'/evaluation.json'
    evaluation = baseline.read_json(verified_object(store, key, receipt['artifact_sha256']['evaluation.json']))
    if evaluation['constant_training_home_win_rate'] != results.BASELINE_HOME_PROBABILITY:
        raise ContractError('Constant baseline differs from the approved model evaluation.')
    return {'brier_score': evaluation['model']['brier_score'], 'log_loss': evaluation['model']['log_loss']}


def results_run(day, label, store, invoke_capture, model_reference, send, clock=now):
    """Capture, score and publish one day's results; record and send an alert on failure."""
    stage, results_token = 'request_validation', token(None, day, label)
    try:
        store._private_bucket()
        base = store.prefix+'/results/'+str(SEASON)+'/'+results_token
        stage = 'completed_replay'
        completed = store._get(base+'/complete.json', optional=True)
        if completed is not None:
            facts = baseline.read_json(completed)
            for key, value in facts['artifact_sha256'].items():
                verified_object(store, key, value)
            return facts
        stage = 'final_score_capture'
        captures = {w: final_scores(store, w, day, label, invoke_capture) for w in results.WINDOWS}
        stage = 'claim'
        claim = encode({'schema_version': 1, 'results_token': results_token, 'model_reference': model_reference,
                        'captures': {w: c[0] for w, c in captures.items()}, 'as_of': clock()})
        create_once(store, base+'/claim.json', claim)
        claim = baseline.read_json(store._get(base+'/claim.json'))
        if claim['results_token'] != results_token or claim['model_reference'] != model_reference:
            raise ContractError('Results claim conflicts with this request.')
        as_of = claim['as_of']
        stage = 'holdout'
        reference_metrics = holdout(store, model_reference)
        stage = 'forecasts'
        forecasts, excluded, runs = [], [], []
        for window in results.WINDOWS:
            for run_token in run_tokens(window, day):
                found = forecast_run(store, run_token, window, model_reference, as_of)
                if found:
                    forecasts += found[0]; excluded += found[1]; runs.append(found[2])
        stage = 'final_scores'
        outcomes, sources, pending, issues = {}, {}, [], []
        with tempfile.TemporaryDirectory(prefix='results-') as temp:
            for window, (capture_token, state, reference) in captures.items():
                sources[window] = {'capture_token': capture_token, 'state': state}
                if state != 'completed':
                    pending.append(window)
                    if state == 'failed':
                        issues.append({'code': 'results_capture_failed', 'severity': 'warning', 'count': 1, 'window': window})
                    continue
                rows, lineage = outcome_rows(store, reference, window, Path(temp)/window)
                outcomes[window] = rows
                sources[window].update(lineage)
        stage = 'scoring'
        scored = results.score(forecasts, outcomes, as_of, reference_metrics, pending_windows=tuple(pending))
        # A game rejected by a run and never forecast is excluded once, with the reasons of the last run
        # that rejected it (runs are read in date order).
        forecast_ids = {g['game_id'] for g in scored['games']} | {u['game_id'] for u in scored['unscored']}
        excluded = sorted({e['game_id']: e for e in excluded if e['game_id'] not in forecast_ids}.values(),
                          key=lambda e: (e['kickoff'], e['game_id']))
        document = results.document(results_token, as_of, model_reference, reference_metrics, scored, sources, runs, excluded)
        stage = 'alerts'
        references = []
        for issue in scored['issues'] + issues:
            references.append(alert(store, {'results_token': results_token, 'as_of': as_of, 'measure': issue},
                                    issue['code'], issue['severity'],
                                    'Investigate the results object and its inputs. Human review required; do not retrain or approve forecasts automatically.'))
        document['alert_references'] = [{k: r[k] for k in ('alert_id', 'sha256', 'code', 'severity')} for r in references]
        stage = 'publication'
        content = encode(document)
        facts = dict(STATUS, schema_version=results.SCHEMA_VERSION, state='completed', results_token=results_token,
                     as_of=as_of, results_sha256=digest(content), artifact_sha256={base+'/results.json': digest(content)},
                     alert_count=len(references), operational_forecast_approved=False)
        store._upload(base, {'results.json': content, 'complete.json': encode(facts)}, 'complete.json')
        stage = 'notices'
        for reference in references:
            send(results_token, reference)
        return facts
    except Exception as exc:
        failure = dict(STATUS, state='failed', stage=stage, results_token=results_token, error_type=type(exc).__name__,
                       message='Results job stopped; existing evidence preserved; no forecasts or models changed.')
        try:
            reference = alert(store, {'results_token': results_token, 'stage': stage, 'error_type': type(exc).__name__},
                              'results_processing_failure', 'critical',
                              'Inspect the named stage and its verified inputs; never bypass integrity checks.')
            failure['alert_reference'] = {k: reference[k] for k in ('alert_id', 'code', 'severity')}
            failure['notice'] = send(results_token, reference)
        except Exception:
            failure['notice'] = 'failed'
        return failure


def handler(event, context):
    try:
        day, label = read_event(event, datetime.now(timezone.utc))
        model_reference = json.loads(os.environ['APPROVED_MODEL_REFERENCE'])
        store = ResultsStore(boto3.client('s3', config=CLIENT_CONFIG), os.environ['FBS_S3_BUCKET'], os.environ['FBS_S3_PREFIX'])
        sns, topic = boto3.client('sns', config=CLIENT_CONFIG), os.environ['ALERT_TOPIC_ARN']
        private = (store.bucket, store.prefix)
        def send(run_token, reference):
            return alert_notice.notify(store, sns, topic, run_token, reference, private)
        def invoke_capture(payload):
            client = boto3.client('lambda', config=CLIENT_CONFIG)
            response = client.invoke(FunctionName=os.environ['INGESTION_FUNCTION_ARN'], InvocationType='RequestResponse',
                                     Payload=encode(payload))
            try:
                body = response['Payload'].read()
            finally:
                response['Payload'].close()
            if response.get('FunctionError') or response.get('StatusCode') != 200:
                raise ContractError('Capture invocation failed or is ambiguous; do not retry it.')
            return baseline.read_json(body)
        result = results_run(day, label, store, invoke_capture, model_reference, send)
        if result['state'] == 'failed' and result.get('notice') not in ('sent', 'already_sent'):
            raise ContractError('Results failed and no alert notice was sent.')
        return {k: result.get(k) for k in ('state', 'stage', 'results_token', 'as_of', 'results_sha256', 'alert_count')}
    except Exception:
        raise RuntimeError('Results job failed or request/configuration rejected; inspect private evidence.') from None
