"""Ingestion entry point: one bounded CFBD retry and a safe failure reason around the unchanged capture.

cloud_ingestion.capture_run asks its fetch for one HTTP attempt. The fetch built here calls the unchanged
fetch_games with up to two attempts instead. fetch_games retries only timeouts, connection errors, HTTP 429
and HTTP 5xx, and it does so before any response bytes are returned or saved, so a retry can never replace
a stored response. The claim is still written once, before the fetch: a later invocation with the same token
finds the claim and never fetches again.

The wrapper logs one line per fetch: outcome, elapsed seconds and, on failure, a reason that is one of
timeout, connection, http_<status> or other. It never logs the exception text, key, headers, URL parameters
or response body. The exception is raised again, so capture_run writes the same failure receipt as before.

cloud_ingestion.py and cfbd.py are part of stored identities, so this module wraps them and is packaged
only in the ingestion ZIP. The timing numbers below are checked against both callers in the tests.
"""

import logging
import os
import re
import time

import boto3

from src.ingestion import cfbd
from src.pipeline import cloud_ingestion
from src.pipeline.run_contract import ContractError, receipt, validate

LOGGER = logging.getLogger(__name__)
LOGGER.setLevel(logging.INFO)
ATTEMPTS = 2
# Two connect and read timeouts, and the longest wait fetch_games accepts between two attempts.
WORST_FETCH_SECONDS = ATTEMPTS * sum(cfbd.TIMEOUT) + (ATTEMPTS - 1) * cfbd.MAX_RETRY_DELAY
PUBLISH_RESERVE_SECONDS = 40  # Left for saving, publishing and verifying the capture after the fetch.
SECRET_ARN = r'arn:[a-z0-9-]+:secretsmanager:[a-z0-9-]+:[0-9]{12}:secret:[A-Za-z0-9/_+=.@-]+'


def failure_reason(error):
    """Return a fixed label for a fetch failure; no part of the error text is ever returned."""
    text = str(error) if isinstance(error, cfbd.CFBDError) else ''
    if text.startswith('CFBD request timed out'):
        return 'timeout'
    if text.startswith('CFBD connection failed'):
        return 'connection'
    status = re.match(r'CFBD HTTP ([1-5][0-9]{2}): ', text)
    return f'http_{status.group(1)}' if status else 'other'


def attempts_allowed(context):
    """Two attempts, or one when too little Lambda time is left for the slowest retry and the publish steps."""
    remaining = getattr(context, 'get_remaining_time_in_millis', None)
    if remaining is not None and remaining() < (WORST_FETCH_SECONDS + PUBLISH_RESERVE_SECONDS) * 1000:
        return 1
    return ATTEMPTS


def make_fetch(context=None):
    """Build the fetch for capture_run. Its max_attempts=1 is accepted and deliberately not used."""
    def fetch(season, week=None, *, api_key, max_attempts=1, **extra):
        allowed = attempts_allowed(context)
        started = time.monotonic()
        try:
            response = cfbd.fetch_games(season, week, api_key=api_key, max_attempts=allowed, **extra)
        except Exception as error:
            LOGGER.warning('cfbd_fetch outcome=failed elapsed_seconds=%.1f max_attempts=%d reason=%s',
                           time.monotonic() - started, allowed, failure_reason(error))
            raise
        LOGGER.info('cfbd_fetch outcome=succeeded elapsed_seconds=%.1f max_attempts=%d',
                    time.monotonic() - started, allowed)
        return response
    return fetch


def handler(event, context):
    """Same checks, clients and receipts as cloud_ingestion.handler; only the fetch differs."""
    try:
        validate(event)
        store = cloud_ingestion.CloudS3Store(None, os.environ.get('FBS_S3_BUCKET'), os.environ.get('FBS_S3_PREFIX'))
        secret_id = os.environ.get('CFBD_SECRET_ARN', '')
        if not re.fullmatch(SECRET_ARN, secret_id):
            raise ContractError('Configure one explicit CFBD secret ARN.')
        store.client = boto3.client('s3', config=cloud_ingestion.CLIENT_CONFIG)

        def secret():
            client = boto3.client('secretsmanager', config=cloud_ingestion.CLIENT_CONFIG)
            return client.get_secret_value(SecretId=secret_id)['SecretString']
        return cloud_ingestion.capture_run(event, store, secret, fetch=make_fetch(context))
    except Exception:
        return receipt('failed', stage='request_or_configuration',
                       message='Invalid request or cloud configuration; no capture started.')
