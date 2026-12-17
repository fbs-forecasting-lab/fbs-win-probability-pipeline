"""Offline checks for the reviewed model-identity bridge and the preparation version 2 record."""

import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from src.pipeline import cloud_modeling, cloud_monitoring, model_bridge, model_contract, preparation_contract
from src.pipeline.run_contract import STATUS, ContractError, digest, encode

ROOT = Path(__file__).resolve().parents[1]
TRAINING_COMMIT = '8239619'  # last commit whose model-identity files match the approved model's training
MODEL_ID = '13af20a74852d68281c9c904162c494ca1f96f2f444f43ad01192a0b19eb9439'
RELEASE = '8d27677fa88b206577b518a0d709a48ff09a1676e6644f859ae20445ce06a0e4'
# The training request stored in the approved model's receipt: public identities only.
REQUEST = {'allow_retrospective_demo': True, 'schema_version': 1, 'training_token': 'pm04-model-smoke-20261120-01',
           'dataset_id': 'f2f5554015ec973e2d027607d6c30c1b28241eede91842dab60932b5a15c843c',
           'preparation_receipt_sha256': 'f30bfaa1fbf845c43fcdd878404341682a056e80c3fbe9729fb5a448329ed1fe',
           'preparation_selection_id': 'e73c119969a2b23e88217e00d507a0bcb609c29e0ab9da014e93773a96b984b7'}
REFERENCE = {'model_id': MODEL_ID,
             'training_token_sha256': '039a44034f86a367212170b1c2348b87a3b45709c74dc509f15dfd22b0a585fd',
             'training_receipt_sha256': 'eb744f91bed0f3ebe8d3f294ed2a1f2870b152c2e3a6b18b0a5550120e426d18'}
BRIDGED = {'src/features/games.py', 'src/pipeline/cloud_modeling.py', 'src/pipeline/model_contract.py',
           'src/pipeline/run_contract.py'}


class Stop(Exception):
    """Raised right after the identity check so a test can inspect it without loading a model."""


class BridgeTests(unittest.TestCase):
    def test_bridge_accepts_exactly_the_reviewed_hashes(self):
        token, model_id, release = model_contract.identities(REQUEST, REFERENCE)
        self.assertEqual((token, model_id, release), (REFERENCE['training_token_sha256'], MODEL_ID, RELEASE))

    def test_record_matches_training_bytes_and_names_only_the_reviewed_files(self):
        record = model_bridge.read_record()
        training = {n: digest(subprocess.run(['git', 'show', f'{TRAINING_COMMIT}:{n}'], cwd=ROOT, check=True,
                                             capture_output=True).stdout) for n in model_contract.source_hashes()}
        self.assertEqual(record['training_source_sha256'], training)
        self.assertEqual(digest(encode(training)), RELEASE)
        self.assertEqual(set(record['changed_files']), BRIDGED)
        current = model_contract.source_hashes()
        for name in current:
            change = record['changed_files'].get(name)
            self.assertEqual(current[name], change['new_sha256'] if change else training[name], name)
            if change:
                self.assertEqual(change['old_sha256'], training[name])
                self.assertTrue(change['reason'].strip())

    def test_training_never_uses_the_bridge(self):
        token, model_id, release = model_contract.identities(REQUEST)
        self.assertEqual(release, model_contract.implementation_hash())
        self.assertNotEqual(release, RELEASE)
        self.assertNotEqual(model_id, MODEL_ID)

    def test_one_byte_change_to_any_hashed_file_is_refused(self):
        real = model_contract.source_hashes()
        for name in real:
            content = bytearray((ROOT/name).read_bytes())
            content[len(content)//2] ^= 1
            with self.subTest(name=name), patch.object(model_contract, 'source_hashes',
                                                       return_value=dict(real, **{name: digest(bytes(content))})):
                self.assertIsNone(model_bridge.legacy_release(REQUEST, REFERENCE, model_contract.source_hashes()))
                self.assertNotEqual(model_contract.identities(REQUEST, REFERENCE)[1], MODEL_ID)

    def test_any_other_model_reference_or_request_is_refused(self):
        sources = model_contract.source_hashes()
        for field in REFERENCE:
            with self.subTest(field=field):
                self.assertIsNone(model_bridge.legacy_release(REQUEST, dict(REFERENCE, **{field: 'e'*64}), sources))
        for field, value in (('training_token', 'pm04-model-smoke-20261120-02'), ('dataset_id', 'e'*64)):
            with self.subTest(field=field):
                request = dict(REQUEST, **{field: value})
                self.assertIsNone(model_bridge.legacy_release(request, REFERENCE, sources))
                self.assertNotEqual(model_contract.identities(request, REFERENCE)[1], MODEL_ID)
        self.assertIsNone(model_bridge.legacy_release(REQUEST, None, sources))

    def test_missing_or_edited_record_is_refused(self):
        original = model_bridge.RECORD_PATH.read_bytes()
        record = json.loads(original)
        edits = {
            'reason': lambda r: r['changed_files']['src/features/games.py'].update(reason='edited'),
            'extra file': lambda r: r['changed_files'].update({'src/features/dataset.py': {
                'old_sha256': r['training_source_sha256']['src/features/dataset.py'], 'new_sha256': 'f'*64, 'reason': 'x'}}),
            'model': lambda r: r.update(model_id='e'*64),
        }
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary)/'record.json'
            with patch.object(model_bridge, 'RECORD_PATH', path):
                self.assertIsNone(model_bridge.read_record())  # missing
                self.assertNotEqual(model_contract.identities(REQUEST, REFERENCE)[1], MODEL_ID)
                path.write_bytes(original + b' ')
                self.assertIsNone(model_bridge.read_record())  # one extra byte
                for name, edit in edits.items():
                    with self.subTest(edit=name):
                        changed = json.loads(original)
                        edit(changed)
                        path.write_text(json.dumps(changed, indent=2, sort_keys=True) + '\n')
                        self.assertIsNone(model_bridge.legacy_release(REQUEST, REFERENCE, model_contract.source_hashes()))
                path.write_bytes(original)
                self.assertEqual(model_contract.identities(REQUEST, REFERENCE)[2], RELEASE)
        self.assertEqual(record['bridge_version'], 1)

    def test_scoring_and_monitoring_pass_the_reference_to_the_same_check(self):
        receipt = encode(dict(STATUS, state='completed', request=REQUEST))
        reference = dict(REFERENCE, training_receipt_sha256=digest(receipt))

        class Store:
            prefix, approved_reference = 'project', None
            def _get(self, key, **kwargs):
                if key.endswith('/complete.json'): return receipt
                raise Stop

        calls = []
        def spy(request, ref=None):
            calls.append(ref)
            return original(request, ref)
        original = model_contract.identities
        # This synthetic receipt is not the recorded one, so the bridge itself must refuse here too.
        with patch.object(model_contract, 'identities', side_effect=spy):
            with self.assertRaisesRegex(ContractError, 'trusted training implementation'):
                cloud_modeling.trusted_model(Store(), dict(reference, schema_version=1, mode='saved_sample',
                                                           allow_retrospective_demo=True), None)
            with self.assertRaisesRegex(ContractError, 'Protected model identity differs'):
                cloud_monitoring.model_evidence(Store(), reference)
        self.assertEqual(len(calls), 2)
        self.assertTrue(all(ref is not None and ref['model_id'] == MODEL_ID for ref in calls))


class PreparationRecordTests(unittest.TestCase):
    def test_v2_keeps_the_original_preparation_identity(self):
        self.assertEqual(preparation_contract.implementation_hash(), preparation_contract.LEGACY_IMPLEMENTATION_SHA256)
        record = json.loads(preparation_contract.COMPATIBILITY_PATH.read_bytes())
        self.assertEqual(set(record['changes']), set(preparation_contract.COMPATIBLE_CHANGES))
        v1 = json.loads(preparation_contract.COMPATIBILITY_PATH.with_name('preparation_identity_v1.json').read_bytes())
        self.assertEqual(record['identity_source_sha256'], v1['identity_source_sha256'])

    def test_edited_or_missing_v2_record_or_changed_source_is_refused(self):
        original = json.loads(preparation_contract.COMPATIBILITY_PATH.read_bytes())
        edits = {
            'empty reason': lambda r: r['changes']['games.py'].update(reason=' '),
            'runtime': lambda r: r['runtime_source_sha256'].update({'games.py': 'f'*64}),
            'version': lambda r: r.update(compatibility_version=1),
            'dropped change': lambda r: r['changes'].pop('run_contract.py'),
        }
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary)/'v2.json'
            with patch.object(preparation_contract, 'COMPATIBILITY_PATH', path):
                for name, edit in edits.items():
                    with self.subTest(edit=name):
                        record = json.loads(json.dumps(original)); edit(record)
                        path.write_text(json.dumps(record))
                        with self.assertRaises(ContractError):
                            preparation_contract.implementation_hash()
                path.unlink()
                with self.assertRaises(Exception):
                    preparation_contract.implementation_hash()
        real = Path.read_bytes
        def flipped(self):
            content = real(self)
            return content + b'#' if self.name == 'storage.py' else content
        with patch.object(Path, 'read_bytes', flipped), self.assertRaises(ContractError):
            preparation_contract.implementation_hash()


if __name__ == '__main__':
    unittest.main()
