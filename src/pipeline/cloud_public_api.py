"""Lambda for the public dashboard API: exactly one route, GET /v1/dashboard. Read-only.

The handler serves one fixed, curated JSON document built by public_dashboard from our own verified
objects. It reads no query parameters (any are ignored), never writes anything, never calls CFBD and
holds no secret. The built document is cached in memory for five minutes. Any failure returns a
generic 503 with no internal details; the failure is logged server-side as one JSON line that the
stack's metric filter counts for the fbs-public-api-errors alarm.
"""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import time

import boto3
from botocore.config import Config

from src.pipeline import public_dashboard

ROUTE = 'GET /v1/dashboard'
CACHE_SECONDS = 300
MAX_OBJECT_BYTES = 8 * 1024 * 1024
WEEK13_BUNDLE = Path(__file__).resolve().parents[2] / public_dashboard.WEEK13_BUNDLE_NAME
# Short timeouts and one retry keep a cold build well inside the function's 10-second limit.
CLIENT_CONFIG = Config(connect_timeout=2, read_timeout=4, retries={'mode': 'standard', 'total_max_attempts': 2})
OK_HEADERS = {'Content-Type': 'application/json', 'Cache-Control': 'public, max-age=300',
              'X-Content-Type-Options': 'nosniff'}
ERROR_HEADERS = {'Content-Type': 'application/json', 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff'}
UNAVAILABLE = {'error': 'temporarily_unavailable', 'message': 'The dashboard is temporarily unavailable. Please try again later.'}
NOT_FOUND = {'error': 'not_found', 'message': 'Not found.'}
FAILURE_EVENT = 'dashboard_build_failed'
HEX = '[0-9a-f]{64}'
# The only objects the function reads, relative to the project prefix (the IAM policy matches these).
READABLE = tuple(re.compile(p) for p in (
    r'results/2026/fbs-results-2026-[0-9]{8}(-[a-z0-9]{1,8})?/(complete|results)\.json',
    rf'weekly/runs/{HEX}/(complete\.json|inference/predictions\.csv|preparation/dataset/prediction\.csv|preparation/eligibility\.json)',
    rf'cloud-modeling/training/{HEX}/complete\.json',
    rf'cloud-modeling/models/{HEX}/evaluation\.json'))
LISTABLE = 'results/2026/'

_cache = {'body': None, 'built': None}


def stored_text(moment):
    """S3 storage time as UTC text ending in Z, formatted exactly as the results job formats it."""
    return moment.astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')


class S3Reader:
    """Read-only access to a fixed set of objects; callers use keys relative to the project prefix."""

    def __init__(self, client, bucket, prefix):
        self.client, self.bucket, self.prefix = client, bucket, prefix

    def get(self, relative):
        if not any(p.fullmatch(relative) for p in READABLE):
            raise public_dashboard.DashboardError('Read outside the public API scope.')
        response = self.client.get_object(Bucket=self.bucket, Key=self.prefix + '/' + relative)
        body = response['Body']
        try:
            if response.get('ContentLength', 0) > MAX_OBJECT_BYTES:
                raise public_dashboard.DashboardError('Stored object is too large.')
            content = body.read(MAX_OBJECT_BYTES + 1)
        finally:
            body.close()
        if len(content) > MAX_OBJECT_BYTES or ('ContentLength' in response and len(content) != response['ContentLength']):
            raise public_dashboard.DashboardError('Stored object length is inconsistent.')
        return content, stored_text(response['LastModified'])

    def list(self, relative_prefix):
        if relative_prefix != LISTABLE:
            raise public_dashboard.DashboardError('List outside the public API scope.')
        base, found, token = self.prefix + '/', [], None
        while True:
            kwargs = {'Bucket': self.bucket, 'Prefix': base + relative_prefix}
            if token:
                kwargs['ContinuationToken'] = token
            page = self.client.list_objects_v2(**kwargs)
            found += [(item['Key'][len(base):], stored_text(item['LastModified'])) for item in page.get('Contents', [])]
            if not page.get('IsTruncated'):
                return found
            token = page['NextContinuationToken']


def week13_rows(path=WEEK13_BUNDLE):
    return public_dashboard.week13_outcomes(Path(path).read_bytes())


def build_body(client, bucket, prefix, model_reference, week13, now=None):
    """Build, check and render the document from live objects (the handler and the preview share this)."""
    reader = S3Reader(client, bucket, prefix)
    sources = public_dashboard.collect(reader, model_reference, week13)
    document = public_dashboard.build_document(sources, now or datetime.now(timezone.utc))
    return document, public_dashboard.render(document, private_values=(bucket, prefix))


def dashboard_body(clock=None):
    """The cached response body, rebuilt when older than CACHE_SECONDS. A failed build is never cached."""
    clock = clock or time.monotonic
    if _cache['body'] is not None and clock() - _cache['built'] < CACHE_SECONDS:
        return _cache['body']
    bucket, prefix = os.environ['FBS_S3_BUCKET'], os.environ['FBS_S3_PREFIX']
    model_reference = json.loads(os.environ['APPROVED_MODEL_REFERENCE'])
    client = boto3.client('s3', config=CLIENT_CONFIG)
    _, body = build_body(client, bucket, prefix, model_reference, week13_rows())
    _cache.update(body=body, built=clock())
    return body


def response(status, payload, headers):
    body = payload if isinstance(payload, (bytes, str)) else json.dumps(payload, separators=(',', ':')).encode()
    return {'statusCode': status, 'headers': dict(headers), 'isBase64Encoded': False,
            'body': body.decode() if isinstance(body, bytes) else body}


def log_failure(exc):
    """One server-side JSON line: the failure type, and the message only for our own (generic) errors."""
    line = {'event': FAILURE_EVENT, 'error_type': type(exc).__name__}
    if isinstance(exc, public_dashboard.DashboardError):
        line['detail'] = str(exc)
    code = getattr(exc, 'response', {}).get('Error', {}).get('Code') if isinstance(getattr(exc, 'response', None), dict) else None
    if code:
        line['aws_error_code'] = str(code)
    print(json.dumps(line, sort_keys=True))


def handler(event, context):
    if not isinstance(event, dict) or event.get('routeKey') != ROUTE:
        return response(404, NOT_FOUND, ERROR_HEADERS)
    try:
        return response(200, dashboard_body(), OK_HEADERS)
    except Exception as exc:  # any failure: generic 503, details only in the private log
        log_failure(exc)
        return response(503, UNAVAILABLE, ERROR_HEADERS)
