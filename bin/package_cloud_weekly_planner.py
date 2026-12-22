"""Build the deterministic three-file weekly planner ZIP; never deploy, install packages or include data."""

import argparse
import ast
import hashlib
import io
import json
from pathlib import Path
import re
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = 'infra/cloud-weekly-planner.yaml'
SOURCE_FILES = ('src/__init__.py', 'src/pipeline/__init__.py', 'src/pipeline/weekly_planner.py')
# boto3/botocore come from the Lambda runtime; nothing else may be imported, including project modules.
ALLOWED_IMPORTS = frozenset({'datetime', 'hashlib', 'json', 'os', 're', 'boto3', 'botocore.config'})
ZIP_TIME = (1980, 1, 1, 0, 0, 0)
RESOURCES = {
    'PlannerLogs': 'AWS::Logs::LogGroup',
    'PlannerRole': 'AWS::IAM::Role',
    'Planner': 'AWS::Lambda::Function',
    'PlannerAsync': 'AWS::Lambda::EventInvokeConfig',
    'ScheduleRole': 'AWS::IAM::Role',
    'PostseasonFirstSchedule': 'AWS::Scheduler::Schedule',
    'PostseasonRecurringSchedule': 'AWS::Scheduler::Schedule',
    'PlannerErrorsAlarm': 'AWS::CloudWatch::Alarm',
}
CONTEXT_INPUT = {'scheduled_time': '<aws.scheduler.scheduled-time>', 'schedule_arn': '<aws.scheduler.schedule-arn>',
                 'execution_id': '<aws.scheduler.execution-id>', 'attempt': '<aws.scheduler.attempt-number>'}
# resource: (name, expression, state, label, start, end, season_type)
# Postseason schedules take their first-run time and both states from stack parameters (default DISABLED).
# EventBridge Scheduler accepts StartDate/EndDate only as yyyy-MM-ddTHH:mm:ss.SSSZ (milliseconds required);
# the first create rolled back on 2026-11-28 UTC because the bounds lacked them.
SCHEDULER_DATE = re.compile(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z')
# The recurring schedule has no StartDate. Scheduler sends the whole schedule on every update and refuses a
# StartDate more than 5 minutes in the past, so a fixed StartDate made the 2026-12-21 update roll back.
# Scheduler never fires a missed cron time, so without StartDate the first firing is the next cron time
# after the update; EndDate still bounds the last one.
SCHEDULES = {
    'PostseasonFirstSchedule': ('fbs-weekly-planner-postseason-first', {'Fn::Sub': 'at(${PostseasonFirstRunTime})'},
                                {'Ref': 'PostseasonFirstRunState'}, None, None, None, 'postseason'),
    'PostseasonRecurringSchedule': ('fbs-weekly-planner-postseason-monthu', 'cron(7 13 ? * MON,THU *)',
                                    {'Ref': 'PostseasonRecurringState'}, None,
                                    None, '2027-01-26T05:00:00.000Z', 'postseason'),
}
# Retired after they fired or expired (Week 14 proof Nov 30, Week 15 Tuesday Dec 8; the backup never ran).
# The planner still accepts their firings, but the template must not define them again.
RETIRED_SCHEDULES = frozenset({'Week14ProofSchedule', 'Week14BackupSchedule', 'TuesdaySchedule'})
POSTSEASON_PARAMETERS = {'PostseasonFirstRunState', 'PostseasonRecurringState'}
ROLE_ACTIONS = {'PlannerRole': {'states:StartExecution', 'logs:CreateLogStream', 'logs:PutLogEvents',
                                'sagemaker:ListModelPackages', 'sagemaker:DescribeModelPackage'},
                'ScheduleRole': {'lambda:InvokeFunction'}}


def check(condition, message):
    if not condition:
        raise ValueError(message)


def allowed_statements(role):
    statements = [s for p in role['Properties']['Policies'] for s in p['PolicyDocument']['Statement']]
    check(all(s['Effect'] == 'Allow' for s in statements), 'Planner roles use only explicit allows.')
    return statements


def validate_template():
    """Local structure and policy invariants; not CloudFormation service validation."""
    template = json.loads((ROOT/TEMPLATE).read_text())
    resources = template['Resources']
    check({n: r['Type'] for n, r in resources.items()} == RESOURCES, 'Planner stack must have exactly eight resources.')
    check(not RETIRED_SCHEDULES & set(resources), 'Retired Week 14/15 schedules must not be redefined.')
    parameters = template['Parameters']
    for name in POSTSEASON_PARAMETERS:
        check(parameters[name].get('Default') == 'DISABLED' and parameters[name].get('AllowedValues') == ['DISABLED', 'ENABLED'],
              f'{name} must default to DISABLED.')
    check('Default' not in parameters['PostseasonFirstRunTime'], 'The first postseason run time must be chosen explicitly.')
    fn = resources['Planner']['Properties']
    check(fn['Runtime'] == 'python3.14' and fn['Architectures'] == ['x86_64'], 'Planner runtime changed.')
    check(fn['Handler'] == 'src.pipeline.weekly_planner.handler', 'Planner handler changed.')
    check(fn['MemorySize'] == 128 and fn['Timeout'] == 30 and fn['ReservedConcurrentExecutions'] == 1,
          'Planner size, timeout or concurrency changed.')
    check(set(fn['Environment']['Variables']) == {'PINNED_REQUEST', 'STATE_MACHINE_ARN'}, 'Planner environment changed.')
    invoke = resources['PlannerAsync']['Properties']
    check(invoke['MaximumRetryAttempts'] == 0 and invoke['MaximumEventAgeInSeconds'] == 300,
          'Planner async invocation must not retry.')
    for resource, (name, expression, state, label, start, end, season_type) in SCHEDULES.items():
        props = resources[resource]['Properties']
        check(props['Name'] == name and props['ScheduleExpression'] == expression and props['State'] == state,
              f'{resource} identity, expression or state changed.')
        check(props['ScheduleExpressionTimezone'] == 'America/New_York' and props['FlexibleTimeWindow'] == {'Mode': 'OFF'},
              f'{resource} must use New York time with no flexible window.')
        check(props.get('StartDate') == start and props.get('EndDate') == end, f'{resource} date bounds changed.')
        check(all(SCHEDULER_DATE.fullmatch(props[k]) for k in ('StartDate', 'EndDate') if k in props),
              f'{resource} date bounds must use the millisecond yyyy-MM-ddTHH:mm:ss.SSSZ format.')
        check('ActionAfterCompletion' not in props and 'GroupName' not in props, f'{resource} must keep defaults.')
        target = props['Target']
        check(target['Arn'] == {'Fn::GetAtt': ['Planner', 'Arn']}, f'{resource} must invoke only the planner.')
        check(target['RetryPolicy'] == {'MaximumRetryAttempts': 2, 'MaximumEventAgeInSeconds': 300},
              f'{resource} retry policy changed.')
        check(json.loads(target['Input']) == dict(CONTEXT_INPUT, **({'label': label} if label else {}),
                                                  **({'season_type': season_type} if season_type else {})),
              f'{resource} input must carry only scheduler context attributes, its label and season type.')
    alarm = resources['PlannerErrorsAlarm']['Properties']
    topic = [{'Ref': 'AlertTopicArn'}]
    check(alarm['ActionsEnabled'] is True and alarm['AlarmActions'] == topic and alarm['OKActions'] == topic
          and alarm['InsufficientDataActions'] == [], 'Planner alarm must email only the alert topic.')
    for role, expected in ROLE_ACTIONS.items():
        actions = {a for s in allowed_statements(resources[role]) for a in s['Action']}
        check(actions == expected, f'{role} actions changed.')
    registry = {tuple(s['Action']): s['Resource'] for s in allowed_statements(resources['PlannerRole'])
                if s['Action'][0].startswith('sagemaker:')}
    # ListModelPackages has no resource-level scope (Service Authorization Reference), so it needs "*";
    # the group is chosen by the request filter. DescribeModelPackage is scoped to this group's versions.
    check(registry == {('sagemaker:ListModelPackages',): '*', ('sagemaker:DescribeModelPackage',): {'Fn::Sub':
          'arn:${AWS::Partition}:sagemaker:${AWS::Region}:${AWS::AccountId}:model-package/fbs-win-probability/*'}},
          'Planner registry permissions must be read-only and scoped to the fbs-win-probability group.')
    return template


def imported_modules(tree):
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            check(node.level == 0, 'Planner must not use relative imports.')
            names.add(node.module)
    return names


def validate_sources():
    imports = set()
    for name in SOURCE_FILES:
        imports |= imported_modules(ast.parse((ROOT/name).read_text()))
    check(imports <= ALLOWED_IMPORTS, 'Planner imports must be standard library or boto3 only.')


def archive_bytes():
    """Stored (uncompressed) entries with fixed metadata, so bytes depend only on the three sources."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', compression=zipfile.ZIP_STORED) as archive:
        for name in SOURCE_FILES:
            info = zipfile.ZipInfo(name, date_time=ZIP_TIME)
            info.compress_type = zipfile.ZIP_STORED
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, (ROOT/name).read_bytes())
    return buffer.getvalue()


def checked_archive():
    validate_template()
    validate_sources()
    content = archive_bytes()
    check(archive_bytes() == content, 'Planner archive bytes are not deterministic.')
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        check(archive.testzip() is None and archive.namelist() == list(SOURCE_FILES), 'Planner archive must hold exactly three files.')
        check(all(archive.read(n) == (ROOT/n).read_bytes() for n in SOURCE_FILES), 'Planner archive bytes differ from sources.')
    return content


def build(output):
    if sys.version_info[:2] != (3, 14):
        raise ValueError('Use Python 3.14.')
    content = checked_archive()
    out = Path(output).absolute()
    allowed = (ROOT/'data/processed').resolve()
    if (any(p.is_symlink() for p in (out, *out.parents)) or out.exists()
            or not out.resolve().is_relative_to(allowed) or out.resolve() == allowed):
        raise ValueError('Select a new non-symlink ignored output directory under data/processed.')
    out.mkdir(parents=True, exist_ok=False)
    archive_path = out/'cloud-weekly-planner.zip'
    with open(archive_path, 'xb') as handle:
        handle.write(content)
    report = {'runtime': 'python3.14', 'handler': 'src.pipeline.weekly_planner.handler',
              'source_files': SOURCE_FILES,
              'source_sha256': {n: hashlib.sha256((ROOT/n).read_bytes()).hexdigest() for n in SOURCE_FILES},
              'packaged_dependencies': [], 'runtime_dependencies': 'boto3/botocore provided by the Lambda runtime',
              'zip_bytes': len(content), 'sha256': hashlib.sha256(content).hexdigest(), 'deployed': False}
    (out/'package-report.json').write_text(json.dumps(report, indent=2)+'\n')
    print(json.dumps(report, indent=2))
    return archive_path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', type=Path)
    parser.add_argument('--validate-only', action='store_true')
    args = parser.parse_args()
    if args.validate_only:
        content = checked_archive()
        print(f'Planner template invariants, imports and deterministic 3-file archive: OK '
              f'({len(content)} bytes, sha256 {hashlib.sha256(content).hexdigest()}); not deployed')
    elif args.output_dir:
        build(args.output_dir)
    else:
        parser.error('Select --validate-only or a new --output-dir.')


if __name__ == '__main__':
    main()
