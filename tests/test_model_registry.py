"""Offline checks for the Model Registry template and its deterministic archive; nothing is deployed."""

import copy
import gzip
import importlib.util
import io
import json
from pathlib import Path
import re
import tarfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('package_model_registry', ROOT/'bin/package_model_registry.py')
registry = importlib.util.module_from_spec(spec)
spec.loader.exec_module(registry)

SYNTHETIC = {name: f'synthetic {name}\n'.encode() for name in registry.FILES}
SYNTHETIC_HASHES = {name: registry.digest(content) for name, content in SYNTHETIC.items()}


def broken(change):
    template = json.loads(registry.TEMPLATE.read_text())
    change(template)
    return json.dumps(template)


class RegistryTemplateTests(unittest.TestCase):
    def test_template_holds_one_group_and_one_pending_version_with_no_compute(self):
        template = registry.validate_template()
        version = template['Resources']['ModelVersion']['Properties']
        self.assertEqual(version['ModelApprovalStatus'], 'PendingManualApproval')
        self.assertEqual(version['ModelPackageGroupName'], 'fbs-win-probability')
        types = {r['Type'] for r in template['Resources'].values()}
        self.assertEqual(types, {'AWS::SageMaker::ModelPackageGroup', 'AWS::SageMaker::ModelPackage'})

    def test_metadata_records_the_model_artifact_metrics_and_reproduction(self):
        metadata = registry.validate_template()['Resources']['ModelVersion']['Properties']['CustomerMetadataProperties']
        self.assertEqual(metadata['model_id'], '13af20a74852d68281c9c904162c494ca1f96f2f444f43ad01192a0b19eb9439')
        self.assertEqual(metadata['model_artifact_sha256'], registry.FILES['model.joblib'])
        self.assertEqual(metadata['model_archive_sha256'], registry.ARCHIVE_SHA256)
        self.assertEqual(metadata['dataset_id'], 'f2f5554015ec973e2d027607d6c30c1b28241eede91842dab60932b5a15c843c')
        self.assertEqual((metadata['holdout_brier_score'], metadata['holdout_log_loss'], metadata['holdout_accuracy']),
                         ('0.21061287148858282', '0.6096025525960278', '0.6648648648648648'))
        self.assertEqual(metadata['reproduction'], 'independently reproduced by a SageMaker training job')
        self.assertEqual((metadata['reproduction_training_job'], metadata['reproduction_max_abs_difference'],
                          metadata['reproduction_predictions'], metadata['reproduction_rows_differing_at_4_decimals']),
                         ('fbs-final-training-20261121', '2.220446049250313e-16', '776', '0'))
        self.assertTrue(metadata['reproduction_evidence_sha256'].startswith('8f4d0c77'))

    def test_approval_is_a_literal_and_approved_is_accepted(self):
        def approve(t): t['Resources']['ModelVersion']['Properties']['ModelApprovalStatus'] = 'Approved'
        with patch.object(Path, 'read_text', return_value=broken(approve)):
            registry.validate_template()
        def parameter(t):
            t['Parameters']['ApprovalStatus'] = {'Type': 'String', 'Default': 'PendingManualApproval'}
            t['Resources']['ModelVersion']['Properties']['ModelApprovalStatus'] = {'Ref': 'ApprovalStatus'}
        def rejected(t): t['Resources']['ModelVersion']['Properties']['ModelApprovalStatus'] = 'Rejected'
        for change in (parameter, rejected):
            with self.subTest(change=change.__name__), patch.object(Path, 'read_text', return_value=broken(change)):
                with self.assertRaises(AssertionError):
                    registry.validate_template()

    def test_template_refuses_edited_metadata_extra_resources_and_wrong_wording(self):
        def edited(t): t['Resources']['ModelVersion']['Properties']['CustomerMetadataProperties']['model_id'] = 'a'*64
        def endpoint(t): t['Resources']['Endpoint'] = {'Type': 'AWS::SageMaker::Endpoint', 'Properties': {}}
        def replaceable(t): t['Resources']['ModelVersion']['DeletionPolicy'] = 'Delete'
        def image(t): t['Resources']['ModelVersion']['Properties']['InferenceSpecification']['Containers'][0]['Image'] = 'x'
        for change in (edited, endpoint, replaceable, image):
            with self.subTest(change=change.__name__), patch.object(Path, 'read_text', return_value=broken(change)):
                with self.assertRaises(AssertionError):
                    registry.validate_template()
        claim = registry.DESCRIPTION + ' Trained in SageMaker.'
        def wording(t): t['Resources']['ModelVersion']['Properties']['ModelPackageDescription'] = claim
        with (patch.object(registry, 'DESCRIPTION', claim),
              patch.object(Path, 'read_text', return_value=broken(wording))):
            with self.assertRaises(AssertionError):
                registry.validate_template()

    def test_metadata_fits_sagemaker_limits_and_character_set(self):
        self.assertLessEqual(len(registry.METADATA), 50)
        for key, value in registry.METADATA.items():
            self.assertTrue(1 <= len(key) <= 128 and 1 <= len(value) <= 256)
            self.assertRegex(key + value, r'^[A-Za-z0-9 _.:/=+\-@]*$')
        self.assertIsNone(registry.METADATA_TEXT.fullmatch('trained (sagemaker), yes'))

    def test_template_has_no_account_bucket_or_prefix_values(self):
        text = registry.TEMPLATE.read_text()
        self.assertNotRegex(re.sub(r'[0-9a-f]{64}', '', text), r'(?<![0-9.])[0-9]{12}(?![0-9])')  # hashes and decimals aside
        self.assertIn('${AWS::AccountId}', text)
        self.assertIn('${ProjectBucket}/${ProjectPrefix}', text)


class RegistryArchiveTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(registry, 'FILES', SYNTHETIC_HASHES))

    def test_archive_is_deterministic_and_holds_the_exact_files(self):
        archive = registry.build_archive(dict(reversed(list(SYNTHETIC.items()))))
        self.assertEqual(archive, registry.build_archive(SYNTHETIC))
        self.assertEqual(registry.read_archive(archive), SYNTHETIC)
        self.assertEqual(archive[4:8], b'\0\0\0\0')  # gzip header mtime
        with tarfile.open(fileobj=io.BytesIO(archive), mode='r:gz') as tar:
            members = tar.getmembers()
        self.assertEqual([m.name for m in members], sorted(SYNTHETIC))
        for member in members:
            self.assertEqual((member.mtime, member.uid, member.gid, member.uname, member.gname, member.mode),
                             (registry.MTIME, 0, 0, '', '', 0o644))

    def test_archive_refuses_changed_missing_or_extra_files(self):
        changed = dict(SYNTHETIC, **{'model.joblib': b'other bytes'})
        missing = {k: v for k, v in SYNTHETIC.items() if k != 'model.joblib'}
        extra = dict(SYNTHETIC, **{'notes.txt': b'x'})
        for files in (changed, missing, extra):
            with self.assertRaises(ValueError):
                registry.build_archive(files)

    def test_reading_refuses_nested_or_non_file_members(self):
        raw = io.BytesIO()
        with gzip.GzipFile(fileobj=raw, mode='wb', mtime=0) as gz, tarfile.open(fileobj=gz, mode='w') as tar:
            for name, content in SYNTHETIC.items():
                info = tarfile.TarInfo('nested/' + name); info.size = len(content)
                tar.addfile(info, io.BytesIO(content))
        with self.assertRaises(ValueError):
            registry.read_archive(raw.getvalue())


if __name__ == '__main__':
    unittest.main()
