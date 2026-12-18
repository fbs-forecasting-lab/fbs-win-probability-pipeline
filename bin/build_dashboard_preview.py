"""Build the real public dashboard document from live S3 objects, read-only, into ignored evidence.

Reads the same objects, through the same code, as the deployed function would, then:

- cross-checks Week 13 against src.pipeline.results (the results job's own selection, join and
  scikit-learn metrics) and against the recorded group C result (43 of 66 correct);
- runs the leak scan on the written file, including the private bucket, prefix, account and alert
  address, compared without printing them.

Nothing is written to AWS and CFBD is never called. Configuration (bucket, prefix, approved model)
comes from FBS_S3_BUCKET, FBS_S3_PREFIX and APPROVED_MODEL_REFERENCE when set, otherwise from the
deployed fbs-results function's configuration (lambda:GetFunctionConfiguration, read-only).
"""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import boto3
from dotenv import dotenv_values

from src.pipeline import cloud_public_api, public_dashboard, results

OUTPUT = ROOT / 'data/processed/public-api-offline'
WEEK13_OUTCOMES = ROOT / 'data/processed/pm18-week13-evaluation/outcomes.json'
GROUP_C = {'forecasts': 67, 'scored': 66, 'correct': 43, 'brier_score': 0.2229, 'log_loss': 0.6338}


def configuration(region):
    keys = ('FBS_S3_BUCKET', 'FBS_S3_PREFIX', 'APPROVED_MODEL_REFERENCE')
    if all(os.environ.get(k) for k in keys):
        values = {k: os.environ[k] for k in keys}
    else:
        config = boto3.client('lambda', region_name=region).get_function_configuration(FunctionName='fbs-results')
        values = {k: config['Environment']['Variables'][k] for k in keys}
    return values['FBS_S3_BUCKET'], values['FBS_S3_PREFIX'], json.loads(values['APPROVED_MODEL_REFERENCE'])


def week13_check(sources, document):
    """The plain-Python Week 13 numbers must equal the results job's code and the recorded group C."""
    forecasts = [dict(row, stored_at=run['stored_at'], run_token=run['run_token'], window='week13')
                 for run in sources['week13_runs'] for row in run['predictions']]
    as_of = max(r['observed_at'] for r in sources['week13_outcomes'])
    holdout = {k: sources['evaluation']['model'][k] for k in ('brier_score', 'log_loss')}
    scored = results.score(forecasts, {'week13': sources['week13_outcomes']}, as_of, holdout, windows=('week13',))
    theirs = scored['windows']['week13']
    ours = document['season_summary']['windows']['week13']
    checks = {
        'forecasts_equal_results_code': ours['forecasts'] == theirs['forecasts'],
        'scored_equal_results_code': ours['scored'] == theirs['matched'],
        'correct_equal_results_code': ours['correct'] == theirs['model']['correct_picks'],
        'brier_equal_results_code': ours['brier_score'] == round(theirs['model']['brier_score'], 4),
        'log_loss_equal_results_code': ours['log_loss'] == round(theirs['model']['log_loss'], 4),
        'baseline_equal_results_code': (ours['baseline']['brier_score'] == round(theirs['baseline']['brier_score'], 4)
                                        and ours['baseline']['correct'] == theirs['baseline']['correct_picks']),
        'unscored_reasons_equal_results_code': sorted(u['reason'] for u in scored['unscored'])
            == sorted(c for g in document['weeks'][0]['games'] if g['status'] == 'unscored' and g['home_win_probability'] is not None
                      for c in g['reason_codes']),
        'equals_recorded_group_c': all(ours[k] == v for k, v in GROUP_C.items()),
    }
    return checks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--region', default='us-east-1')
    parser.add_argument('--output-dir', type=Path, default=OUTPUT, help='Ignored folder under data/processed.')
    args = parser.parse_args()
    output = args.output_dir.absolute()
    if not output.resolve().is_relative_to((ROOT / 'data/processed').resolve()) or output.resolve() == (ROOT / 'data/processed').resolve():
        raise SystemExit('Output must be a folder under ignored data/processed.')
    output.mkdir(parents=True, exist_ok=True)
    bucket, prefix, model_reference = configuration(args.region)
    week13 = public_dashboard.week13_outcomes(public_dashboard.week13_outcome_bundle(WEEK13_OUTCOMES.read_bytes()))
    reader = cloud_public_api.S3Reader(boto3.client('s3', region_name=args.region, config=cloud_public_api.CLIENT_CONFIG),
                                       bucket, prefix)
    sources = public_dashboard.collect(reader, model_reference, week13)
    document = public_dashboard.build_document(sources, datetime.now(timezone.utc))
    body = public_dashboard.render(document, private_values=(bucket, prefix))
    with open(output / 'dashboard-preview.json', 'x') as handle:
        handle.write(json.dumps(document, indent=2, ensure_ascii=False) + '\n')
    written = (output / 'dashboard-preview.json').read_text()
    account = boto3.client('sts', region_name=args.region).get_caller_identity()['Account']
    email = dotenv_values(ROOT / '.env').get('FBS_ALERT_EMAIL')
    private = [v for v in (bucket, prefix, account, email) if v]
    report = {
        'generated_at': document['generated_at'], 'data_as_of': document['data_as_of'], 'stale': document['stale'],
        'response_bytes': len(body), 'private_values_compared': len(private),
        'leak_scan_file': public_dashboard.leak_findings(written, private),
        'leak_scan_response': public_dashboard.leak_findings(body.decode(), private),
        'forbidden_keys': public_dashboard.forbidden_keys(document),
        'week13_checks': week13_check(sources, document),
        'windows': {w['window']: {s: sum(g['status'] == s for g in w['games']) for s in ('scored', 'unscored', 'upcoming')}
                    | {'games': len(w['games']), 'correct': sum(bool(g.get('correct')) for g in w['games']),
                       'scores_as_of': w['scores_as_of']}
                    for w in document['weeks']},
        'season_summary': document['season_summary'],
        'aws_writes': 0, 'cfbd_calls': 0,
    }
    with open(output / 'preview-report.json', 'x') as handle:
        handle.write(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))
    if report['leak_scan_file'] or report['leak_scan_response'] or report['forbidden_keys'] or not all(report['week13_checks'].values()):
        raise SystemExit('Preview failed a check; see preview-report.json.')


if __name__ == '__main__':
    main()
