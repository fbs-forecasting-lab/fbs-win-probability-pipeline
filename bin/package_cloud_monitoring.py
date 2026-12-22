"""Build the private monitoring/review/results package; never deploy or include data.

The same ZIP serves the monitoring stack (monitoring and review functions) and the results stack.
"""

import argparse
import importlib.util
import json
from pathlib import Path
import re
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
spec=importlib.util.spec_from_file_location('weekly_packaging',ROOT/'bin/package_cloud_weekly.py')
weekly=importlib.util.module_from_spec(spec);spec.loader.exec_module(weekly)
# Monitoring and what it imports; the stakeholder package reuses this list (cloud_benchmark imports cloud_monitoring).
BASE_SOURCE_FILES=(*weekly.SOURCE_FILES,*(f'src/pipeline/{n}.py' for n in
    ('monitor_contract','monitoring_metrics','monitor_storage','monitoring_view','cloud_monitoring','cloud_review','alert_notice')))
SOURCE_FILES=(*BASE_SOURCE_FILES,*(f'src/pipeline/{n}.py' for n in ('results','cloud_results')))
# Python 3.14.10 (python:3.14.mainline.v118); defined once in the weekly packager.
RUNTIME_PIN=weekly.RUNTIME_PIN
TOPIC={'Ref':'AlertTopicArn'}
# Daily 12:37 New York (moved from 08:00 on 2026-12-21: morning CFBD fetches took 13-30 s, afternoon ~0.5 s).
# 12:37 plus the 900 s timeout ends before the 13:07 Monday/Thursday planner firing; the last firing, Jan 26,
# scores the Jan 25 championship.
# No StartDate: Scheduler refuses an update whose StartDate is more than 5 minutes in the past, and it never
# fires a missed cron time, so the first firing is the next 12:37 after the update. EndDate bounds the last.
RESULTS_SCHEDULE=('fbs-results-daily','cron(37 12 * * ? *)','America/New_York',{'Mode':'OFF'},
                  None,'2027-01-27T05:00:00.000Z')
SCHEDULER_DATE=re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z')


def check_alarms(resources):
    for item in resources.values():
        if item['Type']=='AWS::CloudWatch::Alarm':
            p=item['Properties']
            assert p['ActionsEnabled'] is True and p['AlarmActions']==[TOPIC] and p['OKActions']==[TOPIC] and p['InsufficientDataActions']==[]


def validate_template():
    template=json.loads((ROOT/'infra/cloud-monitoring.yaml').read_text());r=template['Resources']
    assert len(r)==14 and r['RunEndRule']['Properties']['State']=={'Ref':'RunEndRuleState'}
    assert template['Parameters']['RunEndRuleState']['Default']=='DISABLED'
    # Suppression of reviewed repeat warnings starts empty; it is set only by a reviewed parameter change.
    assert template['Parameters']['ReviewedWarnings']['Default']=='[]'
    assert r['Monitor']['Properties']['Environment']['Variables']['REVIEWED_WARNINGS']=={'Ref':'ReviewedWarnings'}
    for n in ('Monitor','Review'):
        assert r[n]['Properties']['Runtime']=='python3.14' and r[n]['Properties']['ReservedConcurrentExecutions']==1
        assert r[n]['Properties']['RuntimeManagementConfig']==RUNTIME_PIN
        assert r[n+'Async']['Properties']['MaximumRetryAttempts']==0
    check_alarms(r)
    results=json.loads((ROOT/'infra/cloud-results.yaml').read_text());q=results['Resources']
    assert len(q)==7 and q['ResultsSchedule']['Properties']['State']=={'Ref':'ResultsScheduleState'}
    s=q['ResultsSchedule']['Properties']
    assert tuple(s.get(k) for k in ('Name','ScheduleExpression','ScheduleExpressionTimezone','FlexibleTimeWindow',
                                    'StartDate','EndDate'))==RESULTS_SCHEDULE,'Results schedule identity, time or dates changed.'
    assert 'StartDate' not in s,'Results schedule must not set a StartDate.'
    assert SCHEDULER_DATE.fullmatch(s['EndDate']),'Results schedule EndDate must use yyyy-MM-ddTHH:mm:ss.SSSZ.'
    assert q['Results']['Properties']['Timeout']==900
    assert results['Parameters']['ResultsScheduleState']['Default']=='DISABLED'
    assert q['Results']['Properties']['RuntimeManagementConfig']==RUNTIME_PIN
    assert q['Results']['Properties']['Handler']=='src.pipeline.cloud_results.handler'
    assert q['ResultsAsync']['Properties']['MaximumRetryAttempts']==0
    check_alarms(q)
    alerts=json.loads((ROOT/'infra/cloud-alerts.yaml').read_text())
    assert 'Default' not in alerts['Parameters']['AlertEmail'] and len(alerts['Resources'])==3
    return template


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--validate-only',action='store_true');parser.add_argument('--output-dir',type=Path)
    parser.add_argument('--dependencies-dir',type=Path)
    args=parser.parse_args();validate_template()
    if args.validate_only:print('Monitoring template local invariants: OK; not deployed')
    elif args.output_dir:
        packaging=weekly.packaging;packaging.SOURCE_FILES=SOURCE_FILES;packaging.validate_template=validate_template
        path=packaging.build(args.output_dir,args.dependencies_dir);path.rename(path.with_name('cloud-monitoring.zip'))
    else:parser.error('Select --validate-only or a new --output-dir.')


if __name__=='__main__':main()
