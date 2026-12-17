"""Reviewed source bridge for the one approved saved model, 13af20a7….

Model identities hash ten source files (model_contract.source_hashes). The approved model was
trained with the original bytes of those files. After reviewed edits to some of them, this bridge
returns the original training release hash, but only when all of these hold:

- the model reference being verified is exactly the recorded model, training token and receipt;
- the record file is present and its bytes match RECORD_SHA256;
- the recorded training hashes reproduce the recorded training release, and that release with the
  training request reproduces the recorded model ID;
- every file the record names has exactly its recorded new hash, and every other hashed file is
  byte-identical to training.

Anything else returns None, and the caller refuses exactly as it did before this bridge existed.
There is no wildcard, no other model and no "latest" lookup. A later source change needs a new,
reviewed record; it never inherits this one.
"""

import json
from pathlib import Path
import re

from src.pipeline.run_contract import digest, encode

RECORD_PATH = Path(__file__).with_name('model_identity_bridge_v1.json')
RECORD_SHA256 = 'b079cdba86c879a4bae1d67ccf6c14cafb214942094557ccab52c5883a83ab03'
MODEL_ID = '13af20a74852d68281c9c904162c494ca1f96f2f444f43ad01192a0b19eb9439'
RECORD_FIELDS = {'bridge_version', 'model_id', 'training_token_sha256', 'training_receipt_sha256',
                 'training_implementation_sha256', 'training_source_sha256', 'changed_files'}
CHANGE_FIELDS = {'old_sha256', 'new_sha256', 'reason'}
HEX = re.compile(r'[0-9a-f]{64}')


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('Bridge record repeats a key.')
        result[key] = value
    return result


def read_record():
    """Return the reviewed record, or None if it is missing, edited or malformed."""
    try:
        content = RECORD_PATH.read_bytes()
    except OSError:
        return None
    if digest(content) != RECORD_SHA256:
        return None
    try:
        record = json.loads(content, object_pairs_hook=_unique_keys)
    except ValueError:
        return None
    if not isinstance(record, dict) or set(record) != RECORD_FIELDS or record['bridge_version'] != 1:
        return None
    return record


def legacy_release(request, reference, sources):
    """Return the recorded training release for the one bridged model, or None.

    Args:
        request: The validated training request stored in the model's training receipt.
        reference: The inference model reference being verified (model_id, training token and
            receipt hashes).
        sources: The current {path: SHA-256} of the ten model-identity source files.
    """
    record = read_record()
    if record is None or not isinstance(reference, dict) or not isinstance(sources, dict):
        return None
    training, changed, release = (record['training_source_sha256'], record['changed_files'],
                                  record['training_implementation_sha256'])
    if (record['model_id'] != MODEL_ID or reference.get('model_id') != MODEL_ID
            or reference.get('training_token_sha256') != record['training_token_sha256']
            or reference.get('training_receipt_sha256') != record['training_receipt_sha256']
            or digest(request['training_token'].encode()) != record['training_token_sha256']):
        return None
    if (not isinstance(training, dict) or set(training) != set(sources)
            or digest(encode(training)) != release
            or digest(encode({'request': request, 'implementation_sha256': release})) != MODEL_ID):
        return None
    if not isinstance(changed, dict) or not changed or not set(changed) <= set(training):
        return None
    for name, change in changed.items():
        if (not isinstance(change, dict) or set(change) != CHANGE_FIELDS
                or change['old_sha256'] != training[name] or not HEX.fullmatch(change['new_sha256'])
                or change['new_sha256'] == change['old_sha256']
                or not isinstance(change['reason'], str) or not change['reason'].strip() or '\n' in change['reason']):
            return None
    for name, actual in sources.items():
        expected = changed[name]['new_sha256'] if name in changed else training[name]
        if actual != expected:
            return None
    return release
