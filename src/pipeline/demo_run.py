"""Start, watch and show one Week 14 demo run of the deployed weekly workflow.

notebooks/demo/weekly_cloud_demo.ipynb calls these functions. All the work runs
in AWS: this module builds the request the planner would build, sends one
StartExecution, reads the execution history, and reads the stored results back
through the worker's hash-checked path. It reuses the planner's Week 14 window,
cutoff delay, pinned-value checks and encoding, the weekly contract, and
cloud_weekly.checked_stage, so there is no second validation or storage path.

Nothing sensitive reaches the screen. The display helpers pass every string
through redact(), which masks ARNs, account IDs, access keys and the configured
bucket and prefix. Error messages name only an AWS error code.
"""

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import html
import io
import json
import math
import re
import time

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
import pandas as pd

from src.ingestion import s3_storage
from src.models import baseline
from src.pipeline import cloud_weekly, weekly_contract, weekly_planner as planner
from src.pipeline.monitor_storage import verified_object
from src.pipeline.notebook_views import _plain_reason, et_time
from src.pipeline.run_contract import ContractError

REGION = 'us-east-1'
WEEK = 14
PLANNER_FUNCTION = 'fbs-weekly-planner'
DEMO_TOKEN = r'fbs-demo-2026-w14-[0-9]{8}t[0-9]{4}z'
# One attempt only, like the planner: a StartExecution is never repeated behind the caller's back.
CLIENT_CONFIG = Config(connect_timeout=5, read_timeout=30, retries={'mode': 'standard', 'total_max_attempts': 1})
WATCH_LIMIT_SECONDS = 1900  # The workflow's own timeout is 1800 s.
READ_FAILURES_ALLOWED = 3

MASK = '[hidden]'
_ARN = re.compile(r'arn:aws[a-z-]*:[^\s"\'<>,;)\]}]*', re.IGNORECASE)
_ACCESS_KEY = re.compile(r'(?<![A-Z0-9])(?:AKIA|ASIA|AROA|AIDA)[A-Z0-9]{16}(?![A-Z0-9])')
_LONG_SECRET = re.compile(r'[A-Za-z0-9/+=]{100,}')  # session tokens
_SECRET = re.compile(r'(?<![A-Za-z0-9/+=])[A-Za-z0-9/+=]{40}(?![A-Za-z0-9/+=])')  # secret access keys
_ACCOUNT = re.compile(r'(?<![0-9])[0-9]{12}(?![0-9])')
_ACCOUNT_DASHED = re.compile(r'(?<![0-9])[0-9]{4}-[0-9]{4}-[0-9]{4}(?![0-9])')
_protected = set()

# What each Advance result means for the viewer: the stage that just finished.
DONE_BEFORE = {'preparation': 'Capture', 'inference': 'Prepare', 'summary': 'Score'}
NOTES = {'Capture': 'Week 14 schedule pulled from CFBD and saved',
         'Prepare': 'features built from 2021–2025 history',
         'Score': 'saved model scored every eligible game',
         'Store': 'summary verified and stored in S3'}
FAILED_AT = {'ingestion': 'Capture', 'preparation': 'Prepare', 'inference': 'Score', 'verified_summary': 'Store'}
FINAL = {'ExecutionSucceeded': 'Succeeded', 'ExecutionFailed': 'Failed',
         'ExecutionTimedOut': 'Timed out', 'ExecutionAborted': 'Stopped'}
REASONS = {
    'completed': 'Game already played',
    'prediction_target_completed': 'Game already played',
    'kickoff_tbd': 'Kickoff time not announced (TBD)',
    'scheduled_start_not_after_cutoff': 'Kicks off before the forecast cutoff',
    'stale_schedule_observation': 'Schedule capture is more than 24 hours old',
    'missing_home_history': 'Home team has no 2025 FBS history',
    'missing_away_history': 'Away team has no 2025 FBS history',
    'home_history_not_before_cutoff': 'Home team history is not complete before kickoff',
    'away_history_not_before_cutoff': 'Away team history is not complete before kickoff',
    'home_history_not_before_forecast_cutoff': 'Home team history is not complete before the cutoff',
    'away_history_not_before_forecast_cutoff': 'Away team history is not complete before the cutoff',
    'previous_schedule_started_before_cutoff': 'Earlier schedule shows the game already started',
    'revised_matchup_identity': 'Matchup changed since the earlier schedule',
}

# Chart colors: one series on a light surface, text in ink colors, a muted reference line.
SURFACE, SERIES, INK, SECONDARY, MUTED, GRID = '#fcfcfb', '#2a78d6', '#0b0b0b', '#52514e', '#898781', '#e1e0d9'
FONT = "system-ui, -apple-system, 'Segoe UI', sans-serif"
MONO = 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace'


class DemoError(ValueError):
    """A safe refusal whose message names no ARN, account, bucket, prefix or credential."""


class DemoStopped(Exception):
    """A notebook step stopped. The message is shown above; the error box shows one short line."""

    def _render_traceback_(self):
        return ['Stopped: see the message above.']


# ---- Redaction ------------------------------------------------------------------------------

def protect(*values):
    """Register configured values (the bucket and prefix) that redact() must mask."""
    for value in values:
        if isinstance(value, str) and len(value) >= 3:
            _protected.add(value)


def redact(text):
    """Mask ARNs, access keys, secrets, 12-digit account IDs and the configured bucket and prefix."""
    text = _ARN.sub(MASK, str(text))
    for value in sorted(_protected, key=len, reverse=True):
        text = re.sub(re.escape(value), MASK, text, flags=re.IGNORECASE)
    for pattern in (_ACCESS_KEY, _LONG_SECRET, _SECRET, _ACCOUNT, _ACCOUNT_DASHED):
        text = pattern.sub(MASK, text)
    return text


# ---- Settings and clients -------------------------------------------------------------------

@dataclass(repr=False, eq=False)
class Demo:
    """Settings and clients for one notebook session. Its repr shows nothing sensitive."""
    live: bool
    region: str
    store: object
    sfn: object = None
    lam: object = None
    pinned: dict = None
    state_machine_arn: str = None
    run: object = None
    forecasts: object = None

    def __repr__(self):
        return f'Demo(live={self.live}, region={self.region!r}, started={self.run is not None})'


def connect(live, *, settings=None, session_factory=None):
    """Load .env settings; when live, create clients and read the planner's pinned inputs (read-only).

    A dry run creates no boto3 session or client at all, so it can make no AWS call.
    """
    settings = s3_storage.configuration() if settings is None else settings
    bucket, prefix, profile = (settings.get(k) for k in ('FBS_S3_BUCKET', 'FBS_S3_PREFIX', 'FBS_AWS_PROFILE'))
    protect(bucket, prefix)
    region = settings.get('FBS_S3_REGION') or REGION
    if region != REGION:
        raise DemoError('The weekly stack runs in us-east-1; set FBS_S3_REGION to us-east-1 in .env.')
    try:
        store = cloud_weekly.WeeklyStore(None, bucket, prefix)
    except s3_storage.S3StorageError:
        raise DemoError('Set FBS_S3_BUCKET and FBS_S3_PREFIX in the project .env file.') from None
    if not live:
        return Demo(False, region, store)
    session = (boto3.Session if session_factory is None else session_factory)(profile_name=profile, region_name=REGION)
    store.client = session.client('s3', config=s3_storage.SDK_CONFIG)
    sfn = session.client('stepfunctions', config=CLIENT_CONFIG)
    lam = session.client('lambda', config=CLIENT_CONFIG)
    pinned, machine = read_planner(lam)
    return Demo(True, region, store, sfn, lam, pinned, machine)


def read_planner(lambda_client):
    """One read-only GetFunctionConfiguration on the deployed planner: (pinned values, state machine ARN).

    Both values are checked with the planner's own rules. Neither is ever printed.
    """
    try:
        response = lambda_client.get_function_configuration(FunctionName=PLANNER_FUNCTION)
    except (ClientError, BotoCoreError) as exc:
        raise DemoError(f'Could not read the planner configuration ({planner._error_code(exc)}).') from None
    environment = response.get('Environment') if isinstance(response, dict) else None
    variables = environment.get('Variables') if isinstance(environment, dict) else None
    if not isinstance(variables, dict):
        raise DemoError('The planner configuration has no readable environment.')
    return (planner.read_pinned(variables.get('PINNED_REQUEST')),
            planner.read_state_machine(variables.get('STATE_MACHINE_ARN')))


def read_pinned(lambda_client):
    """Return the scheduler's PINNED_REQUEST from the deployed planner, validated by the planner's rules."""
    return read_planner(lambda_client)[0]


# ---- Request and start ----------------------------------------------------------------------

def utcnow():
    return planner.utcnow()


def demo_tokens(minute):
    """(run token, capture token) for one UTC minute, e.g. fbs-demo-2026-w14-20261130t1915z."""
    run = f'fbs-demo-{planner.SEASON}-w{WEEK:02d}-{minute:%Y%m%dt%H%Mz}'
    return run, run + '-capture'


def build_demo_request(now, pinned):
    """Build and validate a Week 14 request exactly as the planner would, with a demo run token.

    The cutoff is now (floored to the minute) plus the planner's 45 minutes. Refuses a
    time outside the planner's Week 14 window or a cutoff after the week ends.
    """
    if not isinstance(now, datetime) or now.utcoffset() is None:
        raise DemoError('The demo clock must be timezone-aware.')
    now = now.astimezone(timezone.utc)
    start, end = planner.WINDOWS[WEEK]
    if not start <= now < end:
        raise DemoError('Now is outside the planner Week 14 window (Nov 30 08:00Z to Dec 7 08:00Z); '
                        'no demo run was built.')
    minute = now.replace(second=0, microsecond=0)
    cutoff = minute + planner.CUTOFF_DELAY
    if cutoff >= end:
        raise DemoError('The forecast cutoff would fall after Week 14 ends; no demo run was built.')
    try:
        text = json.dumps(pinned)
    except (TypeError, ValueError):
        raise DemoError('Pinned values must be a JSON object.') from None
    pinned = planner.read_pinned(text)
    run, capture = demo_tokens(minute)
    if not re.fullmatch(DEMO_TOKEN, run) or len(run) > planner.MAX_EXECUTION_NAME:
        raise DemoError('The demo run token does not fit the execution-name rules.')
    request = {'schema_version': 1, 'season': planner.SEASON, 'week': WEEK, 'forecast_cutoff': planner.utc_text(cutoff),
               'run_token': run, 'history_sources': pinned['history_sources'],
               'model_reference': pinned['model_reference'],
               'scoring_source': {'mode': 'capture', 'capture_token': capture},
               'previous_run': None, 'allow_retrospective_demo': True}
    weekly_contract.validate(request)
    return request


@dataclass(frozen=True, repr=False)
class DemoRun:
    """One started demo execution. Its repr shows only the run name."""
    name: str
    request: dict
    execution_arn: str

    def __repr__(self):
        return f'DemoRun(name={self.name!r})'


def execution_arn(machine, name):
    return machine.replace(':stateMachine:', ':execution:', 1) + ':' + name


def start_demo(sfn_client, state_machine_arn, request):
    """Send exactly one StartExecution named after the run token. Refuse if that name already exists."""
    machine = planner.read_state_machine(state_machine_arn)
    weekly_contract.validate(request)
    name = request['run_token']
    if (not re.fullmatch(DEMO_TOKEN, name)
            or request['scoring_source'] != {'mode': 'capture', 'capture_token': name + '-capture'}):
        raise DemoError('Only a request from build_demo_request can be started here.')
    expected = execution_arn(machine, name)
    try:
        sfn_client.describe_execution(executionArn=expected)
    except ClientError as exc:
        if planner._error_code(exc) != 'ExecutionDoesNotExist':
            raise DemoError(f'Could not check for an existing run ({planner._error_code(exc)}); '
                            'nothing was started.') from None
    except BotoCoreError as exc:
        raise DemoError(f'Could not check for an existing run ({planner._error_code(exc)}); '
                        'nothing was started.') from None
    else:
        raise DemoError(f'An execution named {name} already exists; nothing was started.')
    try:
        response = sfn_client.start_execution(stateMachineArn=machine, name=name,
                                              input=planner.encode(request).decode())
    except (ClientError, BotoCoreError) as exc:
        raise DemoError(f'StartExecution failed ({planner._error_code(exc)}). Do not start again until '
                        f'the run named {name} has been checked.') from None
    arn = response.get('executionArn') if isinstance(response, dict) else None
    if arn != expected:
        raise DemoError('StartExecution returned an unexpected execution identity.')
    return DemoRun(name, request, arn)


# ---- Watch ----------------------------------------------------------------------------------

def _history(sfn_client, arn):
    events, token = [], None
    while True:
        kwargs = {'executionArn': arn, 'includeExecutionData': True, 'maxResults': 1000}
        if token:
            kwargs['nextToken'] = token
        page = sfn_client.get_execution_history(**kwargs)
        events.extend(page.get('events', []))
        token = page.get('nextToken')
        if not token:
            return events


def _line(stage, mark, seconds, note=''):
    return f'{stage:<8}{mark}  {seconds:>4} s' + (f'   {note}' if note else '')


def _progress(progress, seconds):
    """Turn one Advance result into (stage, mark, line) for the stage that just finished, or None."""
    if not isinstance(progress, dict):
        return None
    state = progress.get('state')
    if state == 'pending':
        stage = DONE_BEFORE.get(progress.get('pending_stage'))
        if stage:
            return stage, '✓', _line(stage, '✓', seconds, NOTES[stage])
        if progress.get('pending_stage') == 'ingestion':
            return 'Capture', '…', _line('Capture', '…', seconds, 'waiting for the CFBD capture')
        return None
    if state in ('withheld', 'completed'):
        count = progress.get('prediction_count')
        note = f'{count} forecasts verified and stored in S3' if type(count) is int else NOTES['Store']
        return 'Store', '✓', _line('Store', '✓', seconds, note)
    if state == 'failed':
        stage = FAILED_AT.get(progress.get('stage'), 'Setup')
        return stage, '✗', _line(stage, '✗', seconds, 'stopped; stored evidence kept')
    return None


def watch(sfn_client, execution_arn, poll_seconds=3, *, sleep=None, clock=None, limit_seconds=WATCH_LIMIT_SECONDS):
    """Yield redacted progress lines (stage, elapsed seconds, final status) until the execution ends.

    Reads only the execution history. Payloads are parsed in memory for the stage state
    and count; no ARN or raw payload is ever yielded.
    """
    sleep = time.sleep if sleep is None else sleep
    clock = time.monotonic if clock is None else clock
    began, seen, started, last, failures = clock(), 0, None, None, 0
    while True:
        try:
            events = _history(sfn_client, execution_arn)
            failures = 0
        except (ClientError, BotoCoreError) as exc:
            failures += 1
            if failures >= READ_FAILURES_ALLOWED:
                raise DemoError(f'Could not read run progress ({planner._error_code(exc)}); '
                                'the run continues in AWS.') from None
            events = []
        for event in sorted(events, key=lambda e: e.get('id', 0)):
            if event.get('id', 0) <= seen:
                continue
            seen = event.get('id', 0)
            kind, moment = event.get('type'), event.get('timestamp')
            if kind == 'ExecutionStarted':
                started = moment
                yield redact('Running in AWS')
                continue
            seconds = (round((moment - started).total_seconds())
                       if isinstance(moment, datetime) and isinstance(started, datetime) else 0)
            if kind in FINAL:
                line = f'{FINAL[kind]} in {seconds} s'
                error = (event.get('executionFailedEventDetails') or {}).get('error')
                if kind == 'ExecutionFailed' and isinstance(error, str) and re.fullmatch(r'[A-Za-z0-9.]{1,64}', error):
                    line += f' ({error})'
                yield redact(line)
                return
            details = event.get('stateExitedEventDetails') or {}
            if kind == 'TaskStateExited' and details.get('name') == 'Advance':
                try:
                    progress = json.loads(details.get('output') or '{}').get('progress')
                except (ValueError, AttributeError):
                    progress = None
                result = _progress(progress, seconds)
                if result and result[:2] != last:  # a repeated "still waiting" poll adds no line
                    last = result[:2]
                    yield redact(result[2])
        if clock() - began > limit_seconds:
            yield redact(f'Still running after {limit_seconds} s; check the run by name later.')
            return
        sleep(poll_seconds)


# ---- Results --------------------------------------------------------------------------------

@dataclass(frozen=True)
class Forecasts:
    """Scored games sorted by kickoff, excluded games with reasons, and how many stored files were hash-checked."""
    games: list
    excluded: list
    verified_files: int


def plain_reasons(codes):
    """Plain-language reasons, in order and without repeats."""
    result = []
    for code in codes:
        code = str(code)
        if code in REASONS:
            text = REASONS[code]
        elif code.endswith('_observed_at_or_after_cutoff'):
            text = 'Source data observed after the forecast cutoff'
        elif code.endswith('_published_at_or_after_cutoff'):
            text = 'Source data published after the forecast cutoff'
        else:
            text = _plain_reason(code)
        if text not in result:
            result.append(text)
    return result


def _true(value):
    return value is True or str(value).lower() == 'true'


def _kickoff(value, tbd=False):
    return (weekly_contract.instant(value), et_time(value, tbd=tbd)) if value else (None, '—')


def load_forecasts(store, request):
    """Read the run's predictions and exclusions through the hash-checked summary path.

    The weekly summary is read with cloud_weekly.checked_stage, which checks the SHA-256 of
    every artifact it binds; each file used here is then read again with verified_object
    against that summary.
    """
    validated = weekly_contract.validate(request)
    token, _ = weekly_contract.identity(validated)
    base = f'{store.prefix}/weekly/runs/{token}'
    store._private_bucket()
    summary = cloud_weekly.checked_stage(store, base)
    if summary is None:
        raise DemoError('This run has no stored summary yet; wait until it shows Succeeded.')
    if (summary.get('request') != validated or summary.get('workflow_completed') is not True
            or summary.get('state') not in ('withheld', 'completed')):
        raise DemoError('The stored summary does not belong to this demo run.')
    hashes = summary['artifact_sha256']

    def read(name):
        key = base + '/' + name
        if key not in hashes:
            raise DemoError('A result file is not bound by the run summary.')
        return verified_object(store, key, hashes[key])

    predictions = baseline.read_csv(read('inference/predictions.csv'), baseline.PREDICTION_COLUMNS)
    rows = baseline.read_json(read('preparation/rows.json'))['rows']
    eligibility = baseline.read_json(read('preparation/eligibility.json'))
    if (len(predictions) != len(rows) or len(predictions) != summary.get('prediction_count')
            or any(str(p['game_id']) != str(r['game_id']) for p, r in zip(predictions, rows))):
        raise DemoError('Stored predictions do not match the prepared games.')
    games = []
    for prediction, row in zip(predictions, rows):
        probability = float(prediction['home_win_probability'])
        if not math.isfinite(probability) or not 0 <= probability <= 1:
            raise DemoError('A stored probability is outside 0 to 1.')
        moment, eastern = _kickoff(prediction['cutoff'])
        games.append({'kickoff_utc': moment, 'kickoff_et': eastern, 'away_team': prediction['away_team'],
                      'home_team': prediction['home_team'], 'neutral_site': _true(row.get('neutral_site')),
                      'home_win_probability': probability})
    games.sort(key=lambda g: (g['kickoff_utc'], g['home_team']))
    excluded = []
    for item in eligibility.get('rejected', []):
        reasons = [str(r) for r in item.get('reasons', [])]
        moment, eastern = _kickoff(item.get('cutoff'), tbd='kickoff_tbd' in reasons)
        excluded.append({'kickoff_utc': moment, 'kickoff_et': eastern, 'away_team': item.get('away_team') or '—',
                         'home_team': item.get('home_team') or '—', 'reasons': plain_reasons(reasons)})
    normalization = eligibility.get('normalization') or {}
    for kind in ('excluded', 'quarantined'):
        for item in normalization.get(kind, []):
            excluded.append({'kickoff_utc': None, 'kickoff_et': '—', 'away_team': '—',
                             'home_team': f"Game {item.get('game_id')}",
                             'reasons': plain_reasons(item.get('reasons', []))})
    latest = datetime.max.replace(tzinfo=timezone.utc)
    excluded.sort(key=lambda g: (g['kickoff_utc'] or latest, g['home_team']))
    return Forecasts(games, excluded, len(hashes))


# ---- Display (every string goes through redact) ---------------------------------------------

def say(text, *, size=20, mono=False):
    """Show one large line of text, redacted."""
    from IPython.display import display
    text = redact(text)
    family = MONO if mono else FONT
    style = f'font-size: {size}px; line-height: 1.5; font-family: {family}; white-space: pre-wrap;'
    display({'text/html': f'<div style="{style}">{html.escape(text)}</div>', 'text/plain': text}, raw=True)
    return text


@contextmanager
def guard(step):
    """Run one notebook step; on failure show one redacted line instead of a traceback."""
    try:
        yield
    except DemoStopped:
        raise
    except Exception as exc:
        if isinstance(exc, (DemoError, ContractError, planner.PlannerError, s3_storage.S3StorageError,
                            baseline.BaselineError)):
            detail = str(exc)
        elif isinstance(exc, (ClientError, BotoCoreError)):
            detail = f'AWS call failed ({planner._error_code(exc)}); details suppressed.'
        else:
            detail = f'unexpected {type(exc).__name__}; details suppressed.'
        message = say(f'{step} stopped: {detail}')
        raise DemoStopped(message) from None


def eastern(timestamp):
    return et_time(timestamp) + ' ET'


def games_frame(forecasts):
    return pd.DataFrame([{'Kickoff (ET)': g['kickoff_et'], 'Away': g['away_team'], 'Home': g['home_team'],
                          'Site': 'Neutral' if g['neutral_site'] else 'Home',
                          'Home win': f"{g['home_win_probability']:.0%}"} for g in forecasts.games],
                        columns=['Kickoff (ET)', 'Away', 'Home', 'Site', 'Home win'])


def excluded_frame(forecasts):
    return pd.DataFrame([{'Kickoff (ET)': g['kickoff_et'], 'Away': g['away_team'], 'Home': g['home_team'],
                          'Why it was excluded': '; '.join(g['reasons'])} for g in forecasts.excluded],
                        columns=['Kickoff (ET)', 'Away', 'Home', 'Why it was excluded'])


def table_html(frame, *, size=18):
    """A large, theme-neutral HTML table with no index; every cell is redacted and escaped."""
    right = {'Home win'}
    cell = 'padding: 6px 14px; vertical-align: top;'
    head = ''.join(f'<th style="{cell} text-align: {"right" if c in right else "left"}; font-weight: 600; '
                   f'border-bottom: 1px solid currentColor;">{html.escape(redact(c))}</th>' for c in frame.columns)
    body = ''.join(
        f'<tr style="background: {"rgba(127,127,127,0.08)" if i % 2 else "transparent"};">'
        + ''.join(f'<td style="{cell} text-align: {"right" if c in right else "left"};">{html.escape(redact(v))}</td>'
                  for c, v in zip(frame.columns, row)) + '</tr>'
        for i, row in enumerate(frame.itertuples(index=False, name=None)))
    return (f'<div style="font-size: {size}px; font-family: {FONT}; overflow-x: auto;">'
            f'<table style="border-collapse: collapse; color: inherit; background: transparent;">'
            f'<thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>')


def show_table(frame):
    from IPython.display import display
    text = redact(frame.to_string(index=False)) if len(frame) else '(none)'
    display({'text/html': table_html(frame), 'text/plain': text}, raw=True)


def show_forecasts(forecasts):
    """Headline counts, the scored games by kickoff, then excluded games with reasons."""
    say(f'{len(forecasts.games)} games scored · {len(forecasts.excluded)} excluded · '
        f'{forecasts.verified_files} of {forecasts.verified_files} stored files hash-verified')
    if forecasts.games:
        show_table(games_frame(forecasts))
    else:
        say('No games were eligible to score.')
    say('Excluded games', size=22)
    if forecasts.excluded:
        show_table(excluded_frame(forecasts))
    else:
        say('None: every captured game was scored.')


def probability_figure(forecasts):
    """One horizontal bar per game (earliest kickoff on top), home-win probability in percent."""
    from matplotlib.figure import Figure
    games = forecasts.games
    labels = [redact(f"{g['away_team']} vs {g['home_team']} (neutral)" if g['neutral_site']
                     else f"{g['away_team']} at {g['home_team']}") for g in games]
    values = [g['home_win_probability'] * 100 for g in games]
    figure = Figure(figsize=(13, max(3.2, 0.62 * len(games) + 1.8)), facecolor=SURFACE)
    axes = figure.add_subplot()
    axes.set_facecolor(SURFACE)
    positions = list(range(len(games)))
    axes.barh(positions, values, height=0.62, color=SERIES, zorder=2)
    axes.axvline(50, color=MUTED, linestyle=(0, (4, 4)), linewidth=1.5, zorder=3)
    for position, value in zip(positions, values):
        axes.text(value + 1.2, position, f'{value:.0f}%', va='center', fontsize=16, color=INK, zorder=4,
                  bbox={'facecolor': SURFACE, 'edgecolor': 'none', 'pad': 1.5})  # stays legible over the 50% line
    axes.set_yticks(positions, labels, fontsize=17, color=INK)
    axes.invert_yaxis()
    axes.set_xlim(0, 109)
    axes.set_xticks([0, 25, 50, 75, 100], ['0%', '25%', '50%', '75%', '100%'], fontsize=15, color=MUTED)
    axes.xaxis.grid(True, color=GRID, linewidth=1, zorder=0)
    axes.tick_params(axis='both', length=0)
    for side in ('top', 'right', 'left'):
        axes.spines[side].set_visible(False)
    axes.spines['bottom'].set_color(GRID)
    axes.set_title('Home-team win probability, Week 14 (earliest kickoff on top)',
                   loc='left', fontsize=20, color=INK, pad=30)
    axes.text(0, 1.01, 'Dashed line = 50% toss-up · retrospective demo model, not approved for live forecasting',
              transform=axes.transAxes, fontsize=14, color=SECONDARY, va='bottom')
    return figure


def show_chart(forecasts):
    """Render the bar chart as a PNG (no pyplot backend needed)."""
    from IPython.display import Image, display
    if not forecasts.games:
        say('No games were scored, so there is no chart.')
        return None
    buffer = io.BytesIO()
    probability_figure(forecasts).savefig(buffer, format='png', dpi=110, bbox_inches='tight', facecolor=SURFACE)
    image = Image(data=buffer.getvalue(), format='png')
    display(image)
    return image
