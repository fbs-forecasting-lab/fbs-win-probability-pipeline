"""Turn one EventBridge Scheduler firing into one pinned weekly StartExecution.

The planner never looks up a "latest" week, source or model. A regular firing
selects a week only from the fixed UTC table below; a postseason firing (input
season_type "postseason") selects postseason week 1 inside the fixed postseason
window. Every other request field is pinned at deployment, except the registered
model pin, which is read at plan time from the one Approved version in the
fbs-win-probability Model Registry group and must name the pinned model. All input
is validated before any AWS client exists, and each invocation attempts at most
one StartExecution. Every refusal raises, so the
asynchronous invocation fails visibly and nothing chooses a new identity.

Only the standard library and boto3/botocore are used, so the package stays three
files. encode and digest are copied from run_contract on purpose: importing the
weekly contract would pull preparation and dataset code into this function.
"""

from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
import re

import boto3
from botocore.config import Config

SEASON = 2026
# Fixed CFBD week windows, half-open [start, end) in UTC, confirmed on 2026-11-28
# against the CFBD 2026 calendar, file sha256
# 94f31795379709068f63b4e3740eea11d2f13c4d5f6b8223b9764bdd3146e00a. Week 14 runs Monday 03:00 to Monday 03:00
# America/New_York. Week 15 is shorter: it ends Saturday 03:00 because postseason
# begins 2026-12-12T08:00Z. Both weeks are in EST (UTC-5), with no DST change.
# Do not extend this table or derive weeks at runtime.
WEEKS = {
    14: ('2026-11-30T08:00:00Z', '2026-12-07T08:00:00Z'),
    15: ('2026-12-07T08:00:00Z', '2026-12-12T08:00:00Z'),
}
WINDOWS = {week: tuple(datetime.fromisoformat(edge) for edge in span) for week, span in WEEKS.items()}
# Postseason (bowls and the College Football Playoff), half-open [start, end) in UTC. CFBD files every
# postseason game under week 1. It starts where Week 15 ends (Saturday 2026-12-12 03:00 New York) and
# ends Tuesday 2027-01-26 03:00 New York, after the last scheduled Monday run on January 25.
# The whole window is EST (UTC-5) with no DST change, so the fixed offset below gives the New York
# calendar date used in postseason run tokens without a time zone database.
POSTSEASON = ('2026-12-12T08:00:00Z', '2027-01-26T08:00:00Z')
POSTSEASON_WINDOW = tuple(datetime.fromisoformat(edge) for edge in POSTSEASON)
POSTSEASON_WEEK = 1
NEW_YORK_STANDARD = timezone(timedelta(hours=-5))
CUTOFF_DELAY = timedelta(seconds=2700)
MAX_LATE = timedelta(seconds=300)
MAX_EARLY = timedelta(seconds=60)
MAX_ATTEMPT = 186  # Scheduler's ceiling: one attempt plus at most 185 retries.
STATE_MACHINE_NAME = 'fbs-weekly-pipeline'

EVENT_FIELDS = frozenset({'scheduled_time', 'schedule_arn', 'execution_id', 'attempt'})
PINNED_FIELDS = frozenset({'schema_version', 'season', 'allow_retrospective_demo', 'history_sources', 'model_reference'})
SOURCE_FIELDS = frozenset({'season', 'manifest_name', 'raw_sha256', 'manifest_sha256',
                           'capture_token_sha256', 'capture_receipt_sha256'})
MODEL_FIELDS = frozenset({'model_id', 'training_token_sha256', 'training_receipt_sha256'})
HISTORY_SEASONS = (2021, 2022, 2023, 2024, 2025)
SEASON_TYPES = ('postseason',)  # Omit season_type for a regular-season firing.
LOG_FIELDS = ('outcome', 'scheduled_time', 'schedule_arn', 'scheduler_execution_id', 'attempt', 'label', 'week',
              'run_token', 'forecast_cutoff', 'model_package_version', 'request_sha256', 'execution_arn', 'refusal_reason')
MODEL_PACKAGE_GROUP = 'fbs-win-probability'
REGISTERED_FIELDS = ('model_package_group', 'model_package_version', 'model_package_arn', 'model_id', 'model_artifact_sha256')
MAX_REGISTRY_PAGES = 5

# Explicit [0-9] classes: a bare \d would also accept non-ASCII digits. Hours stop at 23
# because fromisoformat would otherwise read T24:00:00 as the next day's midnight.
SCHEDULED_TIME = r'[0-9]{4}-[0-9]{2}-[0-9]{2}T([01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9](\.[0-9]{1,6})?Z'
SCHEDULE_ARN = r'arn:aws(-[a-z]+)*:scheduler:[a-z0-9-]{1,32}:[0-9]{12}:schedule/default/fbs-weekly-planner-[a-z0-9-]{1,45}'
STATE_MACHINE_ARN = r'arn:aws(-[a-z]+)*:states:[a-z0-9-]{1,32}:[0-9]{12}:stateMachine:' + STATE_MACHINE_NAME
EXECUTION_ID = r'[A-Za-z0-9-]{1,128}'
TOKEN = r'[a-z0-9][a-z0-9-]{7,63}'
LABEL = r'[a-z0-9]{1,8}'
HEX = r'[0-9a-f]{64}'
MANIFEST = r'[0-9a-f]{32}\.manifest\.json'
MODEL_PACKAGE_ARN = (r'arn:aws(-[a-z]+)*:sagemaker:[a-z0-9-]{1,32}:[0-9]{12}:model-package/fbs-win-probability/'
                     r'(?P<version>[1-9][0-9]{0,5})')
MAX_EXECUTION_NAME = 80

# One attempt only: a repeated StartExecution is never sent behind the caller's back.
CLIENT_CONFIG = Config(connect_timeout=5, read_timeout=10, retries={'mode': 'standard', 'total_max_attempts': 1})


class PlannerError(ValueError):
    """A safe refusal whose message never echoes event, credential or account values."""


def encode(value):
    return (json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False) + '\n').encode()


def digest(content):
    return hashlib.sha256(content).hexdigest()


def utcnow():
    return datetime.now(timezone.utc)


def utc_text(moment):
    return moment.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')


def parse_scheduled_time(value):
    """Accept only the scheduler's UTC form ending in Z; refuse naive, offset or malformed values."""
    if not isinstance(value, str) or not re.fullmatch(SCHEDULED_TIME, value):
        raise PlannerError('scheduled_time must be a UTC ISO-8601 timestamp ending in Z.')
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        raise PlannerError('scheduled_time is not a valid calendar instant.') from None


def week_for(moment):
    for week, (start, end) in WINDOWS.items():
        if start <= moment < end:
            return week
    raise PlannerError('scheduled_time is outside the fixed Week 14/15 windows; no other week is planned.')


def postseason_date(moment):
    """Return the New York calendar date (YYYYMMDD) of a firing inside the fixed postseason window."""
    start, end = POSTSEASON_WINDOW
    if not start <= moment < end:
        raise PlannerError('scheduled_time is outside the fixed 2026 postseason window; no other week is planned.')
    return moment.astimezone(NEW_YORK_STANDARD).strftime('%Y%m%d')


def check_timing(scheduled, now):
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise PlannerError('Planner clock must be timezone-aware.')
    if now > scheduled + MAX_LATE:
        raise PlannerError('Invocation is more than 300 s after its scheduled time; late starts are refused.')
    if now < scheduled - MAX_EARLY:
        raise PlannerError('Invocation is more than 60 s before its scheduled time; early starts are refused.')


def tokens(week, label=None, date=None):
    """Return the deterministic (run token, capture token) pair for one week and optional label.

    A postseason run passes its New York calendar date and gets fbs-sched-2026-p01-YYYYMMDD: one run
    per date, never equal to a regular fbs-sched-2026-wNN token.
    """
    stem = f'fbs-sched-{SEASON}-w{week:02d}' if date is None else f'fbs-sched-{SEASON}-p{week:02d}-{date}'
    if date is not None and not re.fullmatch(r'20[0-9]{6}', date):
        raise PlannerError('Derived tokens violate the weekly token contract.')
    run = stem + (f'-{label}' if label is not None else '')
    capture = run + '-capture'
    if (run == capture or len(run) > MAX_EXECUTION_NAME
            or not all(re.fullmatch(TOKEN, token) for token in (run, capture))):
        raise PlannerError('Derived tokens violate the weekly token contract.')
    return run, capture


def read_event(event, record):
    """Validate the four scheduler context attributes and optional label, recording only checked values."""
    if not isinstance(event, dict):
        raise PlannerError('Scheduler input must be a JSON object.')
    keys = set(event)
    if not EVENT_FIELDS <= keys or keys - EVENT_FIELDS - {'label', 'season_type'}:
        raise PlannerError('Expected only scheduled_time, schedule_arn, execution_id, attempt, optional label '
                           'and optional season_type.')
    scheduled = parse_scheduled_time(event['scheduled_time'])
    record['scheduled_time'] = event['scheduled_time']
    arn = event['schedule_arn']
    if not isinstance(arn, str) or not re.fullmatch(SCHEDULE_ARN, arn):
        raise PlannerError('schedule_arn must name a default-group fbs-weekly-planner schedule.')
    record['schedule_arn'] = arn
    execution_id = event['execution_id']
    if not isinstance(execution_id, str) or not re.fullmatch(EXECUTION_ID, execution_id):
        raise PlannerError('execution_id must be a short scheduler identifier.')
    record['scheduler_execution_id'] = execution_id
    attempt = event['attempt']
    if isinstance(attempt, str) and re.fullmatch(r'[1-9][0-9]{0,2}', attempt):
        attempt = int(attempt)
    if type(attempt) is not int or not 1 <= attempt <= MAX_ATTEMPT:
        raise PlannerError('attempt must be a positive scheduler attempt number.')
    record['attempt'] = attempt
    label = event.get('label')
    if 'label' in event and (not isinstance(label, str) or not re.fullmatch(LABEL, label)):
        raise PlannerError('label must be 1-8 lowercase letters or digits; omit it for no suffix.')
    record['label'] = label
    if 'season_type' in event and event['season_type'] not in SEASON_TYPES:
        raise PlannerError('season_type must be postseason; omit it for a regular-season week.')
    return scheduled, label, event.get('season_type', 'regular')


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise PlannerError('PINNED_REQUEST repeats a key.')
        result[key] = value
    return result


def _no_constant(name):
    raise PlannerError('PINNED_REQUEST must not contain NaN or Infinity.')


def _hex(value):
    if not isinstance(value, str) or not re.fullmatch(HEX, value):
        raise PlannerError('Pinned identities must be lowercase SHA-256 hex.')


def read_pinned(text):
    """Parse the deployment-pinned request values; refuse anything per-week or loosely typed."""
    if not isinstance(text, str):
        raise PlannerError('Configure PINNED_REQUEST as a JSON object.')
    try:
        pinned = json.loads(text, object_pairs_hook=_unique_keys, parse_constant=_no_constant)
    except PlannerError:
        raise
    except (ValueError, RecursionError):
        raise PlannerError('PINNED_REQUEST is not valid JSON.') from None
    if not isinstance(pinned, dict):
        raise PlannerError('PINNED_REQUEST must be a JSON object.')
    if 'previous_run' in pinned:
        raise PlannerError('PINNED_REQUEST must not carry previous_run; a new week starts without one.')
    if set(pinned) != PINNED_FIELDS:
        raise PlannerError('PINNED_REQUEST needs exactly schema_version, season, allow_retrospective_demo, '
                           'history_sources and model_reference.')
    if type(pinned['schema_version']) is not int or pinned['schema_version'] != 1:
        raise PlannerError('Pinned schema_version must be 1.')
    if type(pinned['season']) is not int or pinned['season'] != SEASON:
        raise PlannerError('Pinned season must be 2026.')
    if pinned['allow_retrospective_demo'] is not True:
        raise PlannerError('Pinned retrospective-demo permission must be true.')
    sources = pinned['history_sources']
    if not isinstance(sources, list) or len(sources) != len(HISTORY_SEASONS):
        raise PlannerError('Pin exactly five full-season history sources, 2021-2025.')
    for year, source in zip(HISTORY_SEASONS, sources):
        if not isinstance(source, dict) or set(source) != SOURCE_FIELDS:
            raise PlannerError('Each history source needs exactly its season, manifest, hashes and capture receipt.')
        if type(source['season']) is not int or source['season'] != year:
            raise PlannerError('History sources must be seasons 2021-2025 in order.')
        if not isinstance(source['manifest_name'], str) or not re.fullmatch(MANIFEST, source['manifest_name']):
            raise PlannerError('History manifest must be a hashed manifest filename, not a path.')
        for name in SOURCE_FIELDS - {'season', 'manifest_name'}:
            _hex(source[name])
    model = pinned['model_reference']
    if not isinstance(model, dict) or set(model) != MODEL_FIELDS:
        raise PlannerError('Pin exactly the model, training token and training receipt identities.')
    for name in MODEL_FIELDS:
        _hex(model[name])
    return pinned


def read_state_machine(arn):
    if not isinstance(arn, str) or not re.fullmatch(STATE_MACHINE_ARN, arn):
        raise PlannerError('Configure STATE_MACHINE_ARN as the fbs-weekly-pipeline state machine.')
    return arn


def plan(event, environ, now, record):
    """Validate everything and return (state machine ARN, execution name, input string); no AWS calls.

    The input string has no registered model pin; run() adds the pin after its registry lookup.
    """
    machine, run, request = plan_request(event, environ, now, record)
    body = encode(request)
    record['request_sha256'] = digest(body)
    return machine, run, body.decode()


def plan_request(event, environ, now, record):
    """Validate everything and return (state machine ARN, execution name, request without the pin); no AWS calls."""
    scheduled, label, season_type = read_event(event, record)
    if season_type == 'postseason':
        week, date = POSTSEASON_WEEK, postseason_date(scheduled)
        run, capture = tokens(week, label, date)
        end = POSTSEASON_WINDOW[1]
    else:
        week = week_for(scheduled)
        run, capture = tokens(week, label)
        end = WINDOWS[week][1]
    cutoff = scheduled + CUTOFF_DELAY
    record.update(week=week, run_token=run, forecast_cutoff=utc_text(cutoff))
    if cutoff >= end:
        raise PlannerError('Forecast cutoff would fall after the scheduled week ends.')
    check_timing(scheduled, now)
    pinned = read_pinned(environ.get('PINNED_REQUEST'))
    machine = read_state_machine(environ.get('STATE_MACHINE_ARN'))
    request = {'schema_version': 1, 'season': SEASON, 'week': week, 'forecast_cutoff': utc_text(cutoff),
               'run_token': run, 'history_sources': pinned['history_sources'],
               'model_reference': pinned['model_reference'],
               'scoring_source': {'mode': 'capture', 'capture_token': capture},
               'previous_run': None, 'allow_retrospective_demo': True}
    if season_type == 'postseason':
        request['season_type'] = 'postseason'
    return machine, run, request


def registered_model(client, model_id):
    """Return the pin of the one Approved fbs-win-probability version; refuse unless it names model_id.

    Fail closed: an error, zero or several Approved versions, an incomplete version or missing or malformed
    metadata all raise, so no execution starts and the planner Errors alarm fires. There is no fallback.
    """
    summaries, token = [], None
    for _ in range(MAX_REGISTRY_PAGES):
        request = {'ModelPackageGroupName': MODEL_PACKAGE_GROUP, 'ModelApprovalStatus': 'Approved',
                   'ModelPackageType': 'Versioned', 'MaxResults': 10}
        if token is not None:
            request['NextToken'] = token
        page = client.list_model_packages(**request)
        listed = page.get('ModelPackageSummaryList') if isinstance(page, dict) else None
        if not isinstance(listed, list):
            raise PlannerError('Model registry listing is malformed; no execution is started.')
        summaries += listed
        token = page.get('NextToken')
        if not token:
            break
    else:
        raise PlannerError('Model registry listing did not end; no execution is started.')
    if len(summaries) != 1:
        raise PlannerError(f'Exactly one Approved model version is required in {MODEL_PACKAGE_GROUP}; '
                           f'found {len(summaries)}. No execution is started.')
    summary = summaries[0]
    arn = summary.get('ModelPackageArn') if isinstance(summary, dict) else None
    match = re.fullmatch(MODEL_PACKAGE_ARN, arn) if isinstance(arn, str) else None
    if (match is None or summary.get('ModelApprovalStatus') != 'Approved'
            or summary.get('ModelPackageGroupName') != MODEL_PACKAGE_GROUP):
        raise PlannerError('The Approved registry entry is not a version of the fbs-win-probability group.')
    version = int(match.group('version'))
    detail = client.describe_model_package(ModelPackageName=arn)
    if (not isinstance(detail, dict) or detail.get('ModelPackageArn') != arn
            or detail.get('ModelPackageGroupName') != MODEL_PACKAGE_GROUP or detail.get('ModelPackageVersion') != version
            or detail.get('ModelApprovalStatus') != 'Approved' or detail.get('ModelPackageStatus') != 'Completed'):
        raise PlannerError('The registry version is not a completed Approved version; no execution is started.')
    metadata = detail.get('CustomerMetadataProperties')
    values = [metadata.get(name) if isinstance(metadata, dict) else None for name in ('model_id', 'model_artifact_sha256')]
    if not all(isinstance(value, str) and re.fullmatch(HEX, value) for value in values):
        raise PlannerError('Registry metadata must carry model_id and model_artifact_sha256 as lowercase SHA-256 hex.')
    if values[0] != model_id:
        raise PlannerError('The Approved registry model differs from the pinned model reference; no execution is started.')
    return dict(zip(REGISTERED_FIELDS, (MODEL_PACKAGE_GROUP, version, arn, *values)))


def _error_code(exc):
    response = getattr(exc, 'response', None)
    error = response.get('Error') if isinstance(response, dict) else None
    code = error.get('Code') if isinstance(error, dict) else None
    return code if isinstance(code, str) and re.fullmatch(r'[A-Za-z0-9.]{1,64}', code) else type(exc).__name__


def run(event, environ, now, client_factory, log=print, registry_factory=None):
    """Plan, read the registry pin, then send exactly one StartExecution. Log one JSON line; raise on any refusal."""
    record = dict.fromkeys(LOG_FIELDS)
    try:
        machine, name, request = plan_request(event, environ, now, record)
        if registry_factory is None:
            raise PlannerError('No model registry client is configured; no execution is started.')
        try:
            pin = registered_model(registry_factory(), request['model_reference']['model_id'])
        except PlannerError:
            raise
        except Exception as exc:
            raise PlannerError(f'Model registry lookup failed ({_error_code(exc)}); no execution is started.') from None
        request['registered_model'] = pin
        record['model_package_version'] = pin['model_package_version']
        body = encode(request).decode()
        record['request_sha256'] = digest(body.encode())
        client = client_factory()
        try:
            response = client.start_execution(stateMachineArn=machine, name=name, input=body)
        except Exception as exc:
            code = _error_code(exc)
            if code == 'ExecutionAlreadyExists':
                raise PlannerError('ExecutionAlreadyExists: this run token already has a closed execution or '
                                   'different input; no new identity is chosen.') from None
            raise PlannerError(f'StartExecution failed ({code}); check the execution by name before any '
                               'manual action.') from None
        # Same name and input while still running returns the original execution: that is success.
        arn = response.get('executionArn') if isinstance(response, dict) else None
        if arn != machine.replace(':stateMachine:', ':execution:', 1) + ':' + name:
            raise PlannerError('StartExecution returned an unexpected execution identity.')
        record.update(outcome='started', execution_arn=arn)
        return {'state': 'started', 'week': record['week'], 'run_token': name,
                'execution_arn': arn, 'request_sha256': record['request_sha256']}
    except PlannerError as exc:
        record.update(outcome='refused', refusal_reason=str(exc))
        raise
    except Exception as exc:
        record.update(outcome='refused', refusal_reason='unexpected ' + type(exc).__name__)
        raise PlannerError('Planner stopped unexpectedly; no execution is assumed.') from None
    finally:
        log(json.dumps(record, sort_keys=True, separators=(',', ':')))


def handler(event, context):
    return run(event, os.environ, utcnow(), lambda: boto3.client('stepfunctions', config=CLIENT_CONFIG),
               registry_factory=lambda: boto3.client('sagemaker', config=CLIENT_CONFIG))
