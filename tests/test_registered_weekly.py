"""Offline checks for the weekly worker entry point that enforces the registered model pin."""

import copy
import json
import os
import unittest
from unittest.mock import Mock, patch

from src.pipeline import registered_weekly as entry, weekly_contract
from src.pipeline.run_contract import digest, encode
from tests import test_cloud_weekly as weekly_fixtures

ARTIFACT = 'e'*64
ARN = 'arn:aws:sagemaker:us-east-1:000000000000:model-package/fbs-win-probability/1'


class RegisteredWeeklyTests(unittest.TestCase):
    def setUp(self):
        self.fixture = weekly_fixtures.WeeklyTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.objects = self.fixture.client.objects
        self.ledger = 'project/cloud-modeling/training/' + 'b'*64 + '/complete.json'
        self.write_receipt({'model_id': 'a'*64, 'artifact_sha256': {'model.joblib': ARTIFACT, 'evaluation.json': 'f'*64}})
        self.pin = {'model_package_group': 'fbs-win-probability', 'model_package_version': 1, 'model_package_arn': ARN,
                    'model_id': 'a'*64, 'model_artifact_sha256': ARTIFACT}
        self.enterContext(patch.object(entry, 'make_store', return_value=self.fixture.store))
        self.enterContext(patch.dict(os.environ, {'APPROVED_MODEL_REFERENCE': json.dumps(self.fixture.model_ref)}))
        self.worker = self.enterContext(patch.object(entry.cloud_weekly, 'handler',
                                                     return_value={'state': 'pending', 'pending_stage': 'preparation'}))
        self.record_key = 'project/weekly/runs/' + digest(self.fixture.event['run_token'].encode()) + '/registered_model.json'

    def write_receipt(self, receipt):
        self.objects[self.ledger] = encode(receipt)
        self.fixture.model_ref['training_receipt_sha256'] = digest(self.objects[self.ledger])

    def event(self, pin=None):
        return dict(copy.deepcopy(self.fixture.event), registered_model=self.pin if pin is None else pin)

    def refused(self, event, message):
        before = dict(self.objects)
        result = entry.handler(event, None)
        self.assertEqual((result['state'], result['stage']), ('failed', 'registered_model'), result)
        self.assertIn(message, result['message'])
        self.worker.assert_not_called()
        self.assertNotIn(self.record_key, self.objects)
        self.assertEqual(before, self.objects)
        return result

    def test_matching_pin_is_recorded_once_and_the_worker_gets_the_unchanged_request(self):
        result = entry.handler(self.event(), None)
        self.assertEqual(result, {'state': 'pending', 'pending_stage': 'preparation', 'registered_model': self.pin})
        (request, context), _ = self.worker.call_args
        self.assertEqual(request, self.fixture.event)
        self.assertNotIn('registered_model', request)
        self.assertEqual(json.loads(self.objects[self.record_key]),
                         {'schema_version': 1, 'run_token_sha256': digest(b'weekly-test-01'), 'registered_model': self.pin})
        self.fixture.client.calls.clear()
        entry.handler(self.event(), None)  # the next Step Functions poll reuses the record
        self.assertFalse(any(call[0] == 'put' for call in self.fixture.client.calls))

    def test_run_identity_and_summary_are_unchanged_by_the_pin(self):
        _, stripped = entry.read_pin(self.event())
        self.assertEqual(weekly_contract.identity(weekly_contract.validate(stripped)),
                         weekly_contract.identity(weekly_contract.validate(self.fixture.event)))
        summary = self.fixture.finish(stripped)
        self.assertEqual(summary['state'], 'withheld', summary)
        self.assertNotIn('registered_model', summary['request'])

    def test_a_request_without_a_pin_is_refused(self):
        self.refused(copy.deepcopy(self.fixture.event), 'must carry the registered model pin')

    def test_malformed_pins_are_refused(self):
        bad = {'group': dict(self.pin, model_package_group='other-group'),
               'version': dict(self.pin, model_package_version=2),
               'text version': dict(self.pin, model_package_version='1'),
               'arn': dict(self.pin, model_package_arn=ARN.replace('fbs-win-probability', 'other-group')),
               'extra': dict(self.pin, note='x'),
               'missing': {k: v for k, v in self.pin.items() if k != 'model_artifact_sha256'},
               'upper hex': dict(self.pin, model_artifact_sha256='E'*64),
               'not a dict': 'fbs-win-probability/1'}
        for name, pin in bad.items():
            with self.subTest(pin=name):
                self.refused(self.event(pin), 'egistered model')

    def test_a_pinned_model_id_that_differs_from_the_request_is_refused(self):
        self.refused(self.event(dict(self.pin, model_id='c'*64)), 'differs from the requested model reference')

    def test_a_receipt_for_another_model_is_refused(self):
        self.write_receipt({'model_id': 'c'*64, 'artifact_sha256': {'model.joblib': ARTIFACT}})
        os.environ['APPROVED_MODEL_REFERENCE'] = json.dumps(self.fixture.model_ref)
        self.refused(self.event(), 'differs from the model the worker loads')

    def test_a_different_model_artifact_is_refused(self):
        self.refused(self.event(dict(self.pin, model_artifact_sha256='d'*64)), 'artifact SHA-256 differs')
        self.write_receipt({'model_id': 'a'*64, 'artifact_sha256': {'evaluation.json': ARTIFACT}})
        os.environ['APPROVED_MODEL_REFERENCE'] = json.dumps(self.fixture.model_ref)
        self.refused(self.event(), 'artifact SHA-256 differs')

    def test_a_changed_receipt_is_refused(self):
        self.objects[self.ledger] = encode({'model_id': 'a'*64, 'artifact_sha256': {'model.joblib': 'd'*64}})
        self.refused(self.event(), 'Training receipt hash mismatch')

    def test_a_model_reference_other_than_the_approved_deployment_is_refused(self):
        os.environ['APPROVED_MODEL_REFERENCE'] = json.dumps(dict(self.fixture.model_ref, model_id='c'*64))
        self.refused(self.event(), 'differs from the approved weekly deployment')

    def test_a_different_pin_already_recorded_for_the_run_is_refused(self):
        entry.handler(self.event(), None)
        self.worker.reset_mock()
        other = dict(self.pin, model_package_version=2, model_package_arn=ARN[:-1] + '2')
        result = entry.handler(self.event(other), None)
        self.assertEqual(result['state'], 'failed')
        self.assertIn('different registered model pin', result['message'])
        self.worker.assert_not_called()

    def test_storage_errors_fail_without_echoing_details(self):
        store = Mock(prefix='project')
        store._get.side_effect = RuntimeError('private detail')
        with patch.object(entry, 'make_store', return_value=store):
            result = entry.handler(self.event(), None)
        self.assertEqual(result['state'], 'failed')
        self.assertNotIn('private detail', json.dumps(result))
        self.worker.assert_not_called()


if __name__ == '__main__':
    unittest.main()
