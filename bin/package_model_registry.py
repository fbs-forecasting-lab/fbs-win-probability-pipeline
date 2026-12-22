"""Build the Model Registry archive from the weekly worker's model bundle and check the registry template; never deploy.

The registered artifact is the approved model 13af20a7 exactly as the weekly worker loads it: the seven files
cloud_modeling.trusted_model publishes into the worker's model directory, each checked against its pinned
SHA-256. SageMaker needs a single .tar.gz for ModelDataUrl, so those exact bytes are wrapped deterministically
(sorted names, fixed mtime, owner 0/0, mode 0644, ustar, gzip mtime 0) and the archive must hash to the value
recorded in the template. Uploading the archive is a deploy step; this script only writes local files.
"""

import argparse
import gzip
import io
import json
from pathlib import Path
import re
import sys
import tarfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.pipeline.run_contract import digest, encode  # noqa: E402

TEMPLATE = ROOT/'infra/cloud-model-registry.yaml'
GROUP = 'fbs-win-probability'
MODEL_ID = '13af20a74852d68281c9c904162c494ca1f96f2f444f43ad01192a0b19eb9439'
# model_contract.MODEL_FILES[:7] as published by trusted_model, with the SHA-256 recorded in training receipt eb744f91.
FILES = {
    'calibration.json': '990d9d5a6f2f20d8b1ab08686de71ed4fbf5104647c8e96af258f46043570df4',
    'evaluation.json': 'f76cc9fa4f43b5ddc431a5d6a83666dc20ae516a82ae2deaa4edf0fbe46f445e',
    'exclusions.json': '4f72e89724cb5766acb5ed8c16e4fb0d9fcff1cec215a18f3cabf0b2a571f179',
    'holdout_predictions.csv': 'bbc33c7cd5cf2fc2a6f78ed450ad68c6c96ccc75b542315afd3d34bad157f5b7',
    'model.joblib': '61089670844143a8fe999ad662cd343482b8c4f793f425a73155b73aa73b2882',
    'model_metadata.json': '66dd52b70a08abfd4e0563774f70a3e6f1d010cc5cb7e0248252bbd623459a88',
    'sample_predictions.csv': 'e640c6dcc2691b5981418436b4d6942ffb0296bf068e134c5757fd312c06eb95',
}
ARTIFACT = 'model.joblib'
MTIME = 1795219200  # 2026-11-21T00:00:00Z, fixed so the archive bytes never depend on when it is built.
ARCHIVE_SHA256 = 'a7f33d66b474c1d07e9e3c50eb0b1729b015f00e2f46f02c6e69b86b0b4a4eac'
IMAGE_DIGEST = 'sha256:52832ca633d3cc49864feb5946b34aa9526d327991a874633ecbc0d9d6b3be00'  # fbs-final-training image
ARCHIVE_KEY = f'model-registry/{GROUP}/{MODEL_ID}/model.tar.gz'
METADATA = {
    'model_id': MODEL_ID,
    'model_artifact_file': ARTIFACT,
    'model_artifact_sha256': FILES[ARTIFACT],
    'model_archive_sha256': ARCHIVE_SHA256,
    'bundle_manifest_sha256': digest(encode(FILES)),
    'bundle_file_count': str(len(FILES)),
    'artifact_source': 'weekly worker model bundle exactly as loaded',
    'dataset_id': 'f2f5554015ec973e2d027607d6c30c1b28241eede91842dab60932b5a15c843c',
    'holdout_rows': '740',
    'holdout_brier_score': '0.21061287148858282',
    'holdout_log_loss': '0.6096025525960278',
    'holdout_accuracy': '0.6648648648648648',
    'reproduction': 'independently reproduced by a SageMaker training job',
    'reproduction_training_job': 'fbs-final-training-20261121',
    'reproduction_max_abs_difference': '2.220446049250313e-16',
    'reproduction_predictions': '776',
    'reproduction_rows_differing_at_4_decimals': '0',
    'reproduction_evidence_sha256': '8f4d0c7741fc3e6af7734725847beddf388ca6b1bab02e467e6700cd11083d8e',
}
DESCRIPTION = ('FBS win probability scoring model 13af20a7 exactly as the weekly worker loads it. '
               'Independently reproduced by a SageMaker training job; see the customer metadata.')
APPROVAL_STATES = ('PendingManualApproval', 'Approved')
METADATA_TEXT = re.compile(r'[\w\s.:/=+\-@]*')  # SageMaker CustomerMetadataProperties character set.
FORBIDDEN = ('trained in sagemaker', 'sagemaker-trained', 'sagemaker trained', 'trained by sagemaker',
             'trained with sagemaker', 'trained on sagemaker')


def check_files(files):
    """Refuse anything but the seven pinned files with their pinned SHA-256."""
    if set(files) != set(FILES):
        raise ValueError('The registry archive needs exactly the seven files the weekly worker loads.')
    for name, content in files.items():
        if digest(content) != FILES[name]:
            raise ValueError(f'{name} differs from the approved model bundle.')
    return files


def build_archive(files):
    """Return deterministic .tar.gz bytes for the checked files."""
    check_files(files)
    raw = io.BytesIO()
    with gzip.GzipFile(filename='', mode='wb', fileobj=raw, mtime=0, compresslevel=9) as gz:
        with tarfile.open(fileobj=gz, mode='w', format=tarfile.USTAR_FORMAT) as tar:
            for name in sorted(files):
                info = tarfile.TarInfo(name)
                info.size, info.mtime, info.mode = len(files[name]), MTIME, 0o644
                info.uid = info.gid = 0
                info.uname = info.gname = ''
                tar.addfile(info, io.BytesIO(files[name]))
    return raw.getvalue()


def read_archive(content):
    """Return {name: bytes} from an archive, refusing anything but plain files at the archive root."""
    files = {}
    with tarfile.open(fileobj=io.BytesIO(content), mode='r:gz') as tar:
        for member in tar.getmembers():
            if not member.isreg() or '/' in member.name or member.name in files:
                raise ValueError('Registry archive members must be plain files at the root.')
            files[member.name] = tar.extractfile(member).read()
    return check_files(files)


def validate_template():
    template = json.loads(TEMPLATE.read_text())
    assert set(template['Parameters']) == {'ProjectBucket', 'ProjectPrefix'}
    resources = template['Resources']
    assert set(resources) == {'ModelGroup', 'ModelVersion'}, 'Registry stack holds one group and one version only.'
    group, version = resources['ModelGroup'], resources['ModelVersion']
    assert group['Type'] == 'AWS::SageMaker::ModelPackageGroup'
    assert group['Properties']['ModelPackageGroupName'] == GROUP
    assert version['Type'] == 'AWS::SageMaker::ModelPackage' and version['DependsOn'] == 'ModelGroup'
    for resource in (group, version):
        assert resource['DeletionPolicy'] == resource['UpdateReplacePolicy'] == 'Retain'
    props = version['Properties']
    assert set(props) == {'ModelPackageGroupName', 'ModelPackageDescription', 'ModelApprovalStatus',
                          'CustomerMetadataProperties', 'InferenceSpecification'}
    assert props['ModelPackageGroupName'] == GROUP and props['ModelPackageDescription'] == DESCRIPTION
    # Approval is a literal in git: a reviewed commit changes it, and no later update can quietly reset it.
    assert props['ModelApprovalStatus'] in APPROVAL_STATES, 'Approval status must be a literal, not a parameter.'
    assert props['CustomerMetadataProperties'] == METADATA, 'Registry metadata differs from the packager record.'
    assert len(METADATA) <= 50
    for key, value in METADATA.items():
        assert 1 <= len(key) <= 128 and 1 <= len(value) <= 256
        assert METADATA_TEXT.fullmatch(key) and METADATA_TEXT.fullmatch(value), key
    for text in [DESCRIPTION, *METADATA.values()]:
        assert not any(phrase in text.lower() for phrase in FORBIDDEN)
    spec = props['InferenceSpecification']
    assert spec['SupportedContentTypes'] == ['text/csv'] and spec['SupportedResponseMIMETypes'] == ['text/csv']
    (container,) = spec['Containers']
    assert container == {
        'Image': {'Fn::Sub': '${AWS::AccountId}.dkr.ecr.${AWS::Region}.amazonaws.com/fbs-final-training@' + IMAGE_DIGEST},
        'ModelDataUrl': {'Fn::Sub': 's3://${ProjectBucket}/${ProjectPrefix}/' + ARCHIVE_KEY}}
    assert 'Endpoint' not in TEMPLATE.read_text() and 'Outputs' not in template
    return template


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--model-dir', type=Path, required=True, help='The seven worker model files.')
    parser.add_argument('--output-dir', type=Path, required=True)
    args = parser.parse_args()
    validate_template()
    files = {p.name: p.read_bytes() for p in args.model_dir.iterdir() if p.is_file()}
    archive = build_archive(files)
    if archive != build_archive(files) or read_archive(archive) != files:
        raise SystemExit('Registry archive is not reproducible.')
    if digest(archive) != ARCHIVE_SHA256:
        raise SystemExit('Registry archive SHA-256 differs from the template record; nothing written.')
    args.output_dir.mkdir(parents=True, exist_ok=True)
    (args.output_dir/'model.tar.gz').write_bytes(archive)
    print(json.dumps({'archive_key': ARCHIVE_KEY, 'archive_sha256': digest(archive),
                      'model_artifact_sha256': FILES[ARTIFACT], 'bundle_manifest_sha256': METADATA['bundle_manifest_sha256'],
                      'files': FILES}, indent=2, sort_keys=True))


if __name__ == '__main__':
    main()
