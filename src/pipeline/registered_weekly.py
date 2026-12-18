"""Weekly worker entry point: require the planner's registered-model pin, check it, then run the unchanged worker.

A weekly request must carry registered_model, the pin of the one Approved fbs-win-probability Model Registry
version (group, version, ARN, model ID and model artifact SHA-256). The run is refused unless the pinned model
ID equals the requested model reference and the training receipt the worker will load, and the pinned
artifact SHA-256 equals that receipt's model.joblib hash. cloud_modeling.trusted_model then refuses any
model.joblib whose bytes differ from the same receipt, so the loaded bytes are the pinned bytes.

The pin is removed before the request reaches cloud_weekly. weekly_contract.identity hashes the request with
weekly_contract.py and cloud_weekly.py, and monitoring and results recompute that identity for every stored
run; keeping both files and the request unchanged keeps every run identity unchanged. The pin is recorded once,
write-once, at weekly/runs/<run token SHA-256>/registered_model.json, and returned with the worker's result.
"""

import json
import os
import re

import boto3

from src.pipeline import cloud_weekly, weekly_contract
from src.pipeline.run_contract import ContractError, STATUS, digest, encode

GROUP = 'fbs-win-probability'
FIELDS = ('model_package_group', 'model_package_version', 'model_package_arn', 'model_id', 'model_artifact_sha256')
ARTIFACT = 'model.joblib'
MODEL_PACKAGE_ARN = (r'arn:aws(-[a-z]+)*:sagemaker:[a-z0-9-]{1,32}:[0-9]{12}:model-package/fbs-win-probability/'
                     r'(?P<version>[1-9][0-9]{0,5})')
HEX = r'[0-9a-f]{64}'


def read_pin(event):
    """Return (pin, request without the pin); refuse a missing or malformed pin."""
    if not isinstance(event, dict) or 'registered_model' not in event:
        raise ContractError('A weekly request must carry the registered model pin from the Approved registry version.')
    pin = event['registered_model']
    if not isinstance(pin, dict) or set(pin) != set(FIELDS):
        raise ContractError('The registered model pin needs exactly its group, version, ARN, model ID and artifact SHA-256.')
    match = re.fullmatch(MODEL_PACKAGE_ARN, pin['model_package_arn']) if isinstance(pin['model_package_arn'], str) else None
    if (pin['model_package_group'] != GROUP or match is None or type(pin['model_package_version']) is not int
            or int(match.group('version')) != pin['model_package_version']):
        raise ContractError('The registered model pin must name one version of the fbs-win-probability group.')
    for name in ('model_id', 'model_artifact_sha256'):
        if not isinstance(pin[name], str) or not re.fullmatch(HEX, pin[name]):
            raise ContractError('Registered model identities must be lowercase SHA-256 hex.')
    return pin, {k: v for k, v in event.items() if k != 'registered_model'}


def check_loaded_model(store, request, pin):
    """Refuse unless the pin names the model and model.joblib bytes the worker will load for this request."""
    reference = request['model_reference']
    if reference['model_id'] != pin['model_id']:
        raise ContractError('Registered model ID differs from the requested model reference.')
    ledger = f"{store.prefix}/cloud-modeling/training/{reference['training_token_sha256']}"
    content = store._get(ledger + '/complete.json')
    if digest(content) != reference['training_receipt_sha256']:
        raise ContractError('Training receipt hash mismatch; the registered model pin was not checked.')
    receipt = json.loads(content)
    if not isinstance(receipt, dict):
        raise ContractError('Training receipt is malformed; the registered model pin was not checked.')
    hashes = receipt.get('artifact_sha256')
    if receipt.get('model_id') != pin['model_id']:
        raise ContractError('Registered model ID differs from the model the worker loads.')
    if not isinstance(hashes, dict) or hashes.get(ARTIFACT) != pin['model_artifact_sha256']:
        raise ContractError('Registered model artifact SHA-256 differs from the model the worker loads.')


def record_pin(store, request, pin):
    """Write the pin once per run token; the same pin is reused, a different pin is refused."""
    token = digest(request['run_token'].encode())
    key = f'{store.prefix}/weekly/runs/{token}/registered_model.json'
    content = encode({'schema_version': 1, 'run_token_sha256': token, 'registered_model': pin})
    existing = store._get(key, optional=True)
    if existing is None:
        store._put(key, content)  # conditional write: a concurrent different pin still fails
    elif existing != content:
        raise ContractError('A different registered model pin is already recorded for this run token.')


def make_store():
    approved = json.loads(os.environ['APPROVED_TRAINING_REFERENCE'])
    return cloud_weekly.WeeklyStore(boto3.client('s3', config=cloud_weekly.CLIENT_CONFIG), os.environ['FBS_S3_BUCKET'],
                                    os.environ['FBS_S3_PREFIX'], approved)


def handler(event, context):
    try:
        pin, request = read_pin(event)
        validated = weekly_contract.validate(request)
        if validated['model_reference'] != json.loads(os.environ['APPROVED_MODEL_REFERENCE']):
            raise ContractError('Model reference differs from the approved weekly deployment.')
        store = make_store()
        check_loaded_model(store, validated, pin)
        record_pin(store, validated, pin)
    except Exception as exc:
        return dict(STATUS, state='failed', stage='registered_model', error_type=type(exc).__name__,
                    message=str(exc) if isinstance(exc, ContractError) else
                    'Registered model pin check stopped; no stage started.')
    return dict(cloud_weekly.handler(request, context), registered_model=pin)
