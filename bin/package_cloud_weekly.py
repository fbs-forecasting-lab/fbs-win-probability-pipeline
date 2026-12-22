"""Package the weekly worker with the reviewed modeling dependency closure; never deploy."""

import argparse
import importlib.util
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
spec = importlib.util.spec_from_file_location('model_packaging', ROOT/'bin/package_cloud_modeling.py')
packaging = importlib.util.module_from_spec(spec)
spec.loader.exec_module(packaging)
SOURCE_FILES = (*packaging.SOURCE_FILES, 'src/pipeline/cloud_preparation.py', 'src/pipeline/preparation_contract.py',
                'src/pipeline/prior_season_features.sql', 'src/pipeline/preparation_identity_v2.json',
                'src/pipeline/weekly_contract.py', 'src/pipeline/cloud_weekly.py')
# Python 3.14.10 (python:3.14.mainline.v118): the model claim check compares the training Python version.
# The monitoring packager reuses this pin, so every model-loading function shares one value.
# The worker's entry point checks the registered model pin, then calls cloud_weekly.handler unchanged. It is
# not in SOURCE_FILES (which the monitoring and results packages extend) and not in any identity hash.
WORKER_FILES = (*SOURCE_FILES, 'src/pipeline/registered_weekly.py')
HANDLER = 'src.pipeline.registered_weekly.handler'
RUNTIME_PIN = {'UpdateRuntimeOn':'Manual','RuntimeVersionArn':'arn:aws:lambda:us-east-1::runtime:eaebdc1115476ede1dce9876df554dcaaae527c20c43bd19bfeaa754e9eafb4d'}


def validate_template():
    template = json.loads((ROOT/'infra/cloud-weekly.yaml').read_text())
    resources = template['Resources']
    assert len(resources) == 8
    assert resources['Schedule']['Properties']['State'] == 'DISABLED'
    assert resources['Schedule']['Properties']['Target']['RetryPolicy']['MaximumRetryAttempts'] == 0
    assert resources['Weekly']['Properties']['Runtime'] == 'python3.14'
    assert resources['Weekly']['Properties']['RuntimeManagementConfig'] == RUNTIME_PIN
    assert resources['Weekly']['Properties']['Handler'] == HANDLER
    assert resources['WeeklyAsync']['Properties']['MaximumRetryAttempts'] == 0
    states = resources['Workflow']['Properties']['Definition']['States']
    assert 'Retry' not in states['Advance'] and states['Budget']['Choices'][0]['NumericGreaterThanEquals'] == 7
    assert states['Wait']['Seconds'] == 15 and states['Advance']['TimeoutSeconds'] == 310
    return template


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', type=Path)
    parser.add_argument('--dependencies-dir', type=Path)
    parser.add_argument('--validate-only', action='store_true')
    args = parser.parse_args()
    validate_template()
    if args.validate_only:
        print('Weekly template invariants: OK; not deployed')
    elif args.output_dir:
        packaging.SOURCE_FILES = WORKER_FILES
        packaging.validate_template = validate_template
        archive = packaging.build(args.output_dir, args.dependencies_dir)
        archive.rename(archive.with_name('cloud-weekly.zip'))
    else:
        parser.error('Select --validate-only or a new --output-dir.')


if __name__ == '__main__':
    main()
