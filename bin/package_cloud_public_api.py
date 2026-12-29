"""Build the public dashboard API package and validate its template; never deploy.

The ZIP is deterministic: fixed entry order, timestamps, permissions and compression. It holds the
two public API modules, the package markers and the derived Week 13 outcome bundle (built here from
the private outcomes.json after checking its recorded SHA-256; it is never committed). The function
uses the Lambda runtime's own boto3, so no dependencies are vendored.

The validator refuses a template with anything but exactly one GET /v1/dashboard route, a CORS
wildcard or a method other than GET/OPTIONS, missing stage throttling (burst 10, rate 5), access
logging, any write or non-read permission, or a missing Manual v118 runtime pin.
"""

import argparse
import ast
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import re
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.pipeline import public_dashboard

spec = importlib.util.spec_from_file_location('weekly_packaging', ROOT / 'bin/package_cloud_weekly.py')
weekly = importlib.util.module_from_spec(spec)
spec.loader.exec_module(weekly)
# Python 3.14.10 (python:3.14.mainline.v118); defined once in the weekly packager.
RUNTIME_PIN = weekly.RUNTIME_PIN
TEMPLATE = ROOT / 'infra/cloud-public-api.yaml'
SOURCE_FILES = ('src/__init__.py', 'src/pipeline/__init__.py', 'src/pipeline/public_dashboard.py',
                'src/pipeline/cloud_public_api.py')
WEEK13_OUTCOMES = ROOT / 'data/processed/pm18-week13-evaluation/outcomes.json'
ROUTE = 'GET /v1/dashboard'
ALLOWED_ACTIONS = {'s3:GetObject', 's3:ListBucket', 'logs:CreateLogStream', 'logs:PutLogEvents'}
ALLOWED_IMPORTS = {'__future__', 'argparse', 'concurrent.futures', 'csv', 'datetime', 'hashlib', 'io', 'json', 'math', 'os', 'pathlib', 're',
                   'time', 'boto3', 'botocore', 'botocore.config', 'src.pipeline', 'src.pipeline.public_dashboard'}
RESOURCE_TYPES = {'AWS::Logs::LogGroup': 1, 'AWS::IAM::Role': 1, 'AWS::Lambda::Function': 1, 'AWS::ApiGatewayV2::Api': 1,
                  'AWS::ApiGatewayV2::Integration': 1, 'AWS::ApiGatewayV2::Route': 1, 'AWS::ApiGatewayV2::Stage': 1,
                  'AWS::Lambda::Permission': 1, 'AWS::Logs::MetricFilter': 1, 'AWS::CloudWatch::Alarm': 1}
TOPIC = {'Ref': 'AlertTopicArn'}
FIXED_TIME = (1980, 1, 1, 0, 0, 0)
WILDCARD_ORIGINS = ('*', 'https://*', 'https://*.vercel.app', 'http://hamptonabbott.com', 'https://hamptonabbott.com,*',
                    'null', 'https://hamptonabbott.com/')


class TemplateError(ValueError):
    """The template breaks a public API invariant; do not deploy it."""


def require(condition, message):
    if not condition:
        raise TemplateError(message)


def _of_type(resources, kind):
    return {name: item for name, item in resources.items() if item['Type'] == kind}


def _statements(role):
    return [s for p in role['Properties'].get('Policies', []) for s in p['PolicyDocument']['Statement']]


def _as_list(value):
    return value if isinstance(value, list) else [value]


def validate_template(template=None):
    """Return the template, or raise TemplateError naming the first broken invariant."""
    template = json.loads(TEMPLATE.read_text()) if template is None else template
    resources = template['Resources']
    counts = {}
    for item in resources.values():
        counts[item['Type']] = counts.get(item['Type'], 0) + 1
    routes = _of_type(resources, 'AWS::ApiGatewayV2::Route')
    require(len(routes) == 1, 'Exactly one API route is allowed.')
    (route,) = routes.values()
    require(route['Properties']['RouteKey'] == ROUTE and route['Properties'].get('AuthorizationType', 'NONE') == 'NONE',
            'The only route must be GET /v1/dashboard.')
    require(counts == RESOURCE_TYPES, 'Unexpected resource set for the public API stack.')

    (api,) = _of_type(resources, 'AWS::ApiGatewayV2::Api').values()
    cors = api['Properties'].get('CorsConfiguration')
    require(api['Properties'].get('ProtocolType') == 'HTTP' and cors is not None, 'The API must be an HTTP API with CORS.')
    require(cors.get('AllowOrigins') == {'Ref': 'AllowedOrigins'}, 'CORS origins must come from AllowedOrigins.')
    require(sorted(cors.get('AllowMethods', [])) == ['GET', 'OPTIONS'], 'CORS methods must be GET and OPTIONS only.')
    require(cors.get('AllowCredentials') is not True, 'CORS must not allow credentials.')
    origins = template['Parameters']['AllowedOrigins']
    defaults = origins.get('Default', '').split(',')
    require(defaults == ['https://hamptonabbott.com', 'https://www.hamptonabbott.com'], 'AllowedOrigins default changed.')
    pattern = origins.get('AllowedPattern', '')
    require(pattern and all(re.fullmatch(pattern, v) for v in ('https://hamptonabbott.com', origins['Default']))
            and not any(re.fullmatch(pattern, v) for v in WILDCARD_ORIGINS),
            'AllowedOrigins needs a pattern that accepts exact HTTPS origins and refuses wildcards.')
    flat = json.dumps(cors)
    require('*' not in flat and not any('*' in d for d in defaults), 'CORS must not use a wildcard.')

    (stage,) = _of_type(resources, 'AWS::ApiGatewayV2::Stage').values()
    settings = stage['Properties'].get('DefaultRouteSettings', {})
    require(settings.get('ThrottlingBurstLimit') == 10 and settings.get('ThrottlingRateLimit') == 5,
            'Stage throttling must be burst 10, rate 5.')
    require('AccessLogSettings' not in stage['Properties'], 'Access logging must stay off.')

    (function,) = _of_type(resources, 'AWS::Lambda::Function').values()
    p = function['Properties']
    require(p.get('RuntimeManagementConfig') == RUNTIME_PIN and p['RuntimeManagementConfig'].get('UpdateRuntimeOn') == 'Manual',
            'The function must carry the Manual v118 runtime pin.')
    require(p['Runtime'] == 'python3.14' and p['Handler'] == 'src.pipeline.cloud_public_api.handler', 'Wrong runtime or handler.')
    require(p['ReservedConcurrentExecutions'] == 10 and p['Timeout'] == 20 and p['MemorySize'] == 256,
            'Concurrency 10, timeout 20 s and 256 MB are required.')
    (integration,) = _of_type(resources, 'AWS::ApiGatewayV2::Integration').values()
    wait = integration['Properties'].get('TimeoutInMillis', 30000)
    require(p['Timeout'] * 1000 < wait <= 30000,
            'The integration timeout must outlast the function timeout and stay within the 30 s HTTP API limit.')
    require(set(p['Environment']['Variables']) == {'FBS_S3_BUCKET', 'FBS_S3_PREFIX', 'APPROVED_MODEL_REFERENCE'},
            'The function takes only the bucket, prefix and approved model reference.')

    (role,) = _of_type(resources, 'AWS::IAM::Role').values()
    for statement in _statements(role):
        actions = _as_list(statement['Action'])
        if statement['Effect'] != 'Allow':
            continue
        require(set(actions) <= ALLOWED_ACTIONS and not any('*' in a for a in actions),
                'The role may only read objects, list the results prefix and write its own logs.')
        if 's3:ListBucket' in actions:
            require(statement.get('Condition', {}).get('StringEquals', {}).get('s3:prefix')
                    == [{'Fn::Sub': '${ProjectPrefix}/results/2026/'}], 'Listing must be limited to the results prefix.')
        if 's3:GetObject' in actions:
            for resource in _as_list(statement['Resource']):
                require('/${ProjectPrefix}/' in resource['Fn::Sub'] and not resource['Fn::Sub'].endswith('${ProjectPrefix}/*'),
                        'Object reads must be limited to named prefixes.')
        if any(a.startswith('logs:') for a in actions):
            require(statement['Resource']['Fn::Sub'].endswith(':log-group:/aws/lambda/fbs-public-api:*'),
                    'Log writes must be limited to the function log group.')
    require('secretsmanager' not in json.dumps([s for s in _statements(role) if s['Effect'] == 'Allow']), 'No secret access.')

    (alarm,) = _of_type(resources, 'AWS::CloudWatch::Alarm').values()
    a = alarm['Properties']
    require(a['AlarmName'] == 'fbs-public-api-errors' and a['ActionsEnabled'] is True and a['AlarmActions'] == [TOPIC]
            and a['OKActions'] == [TOPIC] and a['InsufficientDataActions'] == [], 'The alarm must email the alert topic.')
    for name in SOURCE_FILES:
        _check_imports(name)
    return template


def _check_imports(name):
    tree = ast.parse((ROOT / name).read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            modules = [node.module] + [f'{node.module}.{alias.name}' for alias in node.names if node.module == 'src.pipeline']
        else:
            continue
        for module in modules:
            require(module in ALLOWED_IMPORTS, f'{name} imports a module outside the public API package.')


def archive_bytes(entries):
    """Deterministic ZIP bytes for {name: content}: sorted names, fixed time, mode and compression."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        for name in sorted(entries):
            info = zipfile.ZipInfo(name, date_time=FIXED_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, entries[name], compresslevel=9)
    return buffer.getvalue()


def package_entries(outcomes_path=WEEK13_OUTCOMES):
    bundle = public_dashboard.week13_outcome_bundle(Path(outcomes_path).read_bytes())
    if public_dashboard.digest(bundle) != public_dashboard.WEEK13_OUTCOMES_SHA256:
        raise ValueError('Derived Week 13 bundle differs from the pinned hash.')
    entries = {name: (ROOT / name).read_bytes() for name in SOURCE_FILES}
    entries[public_dashboard.WEEK13_BUNDLE_NAME] = bundle
    return entries


def build(output, outcomes_path=WEEK13_OUTCOMES):
    validate_template()
    output = Path(output).absolute()
    processed = (ROOT / 'data/processed').resolve()
    if (any(p.is_symlink() for p in (output, *output.parents)) or output.exists()
            or not output.resolve().is_relative_to(processed) or output.resolve() == processed):
        raise ValueError('Select a new non-symlink ignored output directory under data/processed.')
    entries = package_entries(outcomes_path)
    content = archive_bytes(entries)
    if content != archive_bytes(package_entries(outcomes_path)):
        raise ValueError('Package build is not deterministic.')
    output.mkdir(parents=True, exist_ok=False)
    path = output / 'cloud-public-api.zip'
    with open(path, 'xb') as handle:
        handle.write(content)
    with zipfile.ZipFile(path) as archive:
        if archive.testzip() is not None or {n: archive.read(n) for n in archive.namelist()} != entries:
            raise ValueError('Package contents differ from their sources.')
    report = {'runtime': 'python3.14', 'handler': 'src.pipeline.cloud_public_api.handler', 'files': sorted(entries),
              'zip_bytes': len(content), 'sha256': hashlib.sha256(content).hexdigest(),
              'week13_bundle_sha256': public_dashboard.WEEK13_OUTCOMES_SHA256, 'vendored_dependencies': [],
              'deployed': False}
    with open(output / 'package-report.json', 'x') as handle:
        handle.write(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--validate-only', action='store_true')
    parser.add_argument('--output-dir', type=Path)
    parser.add_argument('--week13-outcomes', type=Path, default=WEEK13_OUTCOMES)
    args = parser.parse_args()
    validate_template()
    if args.validate_only:
        print('Public API template invariants: OK; not deployed')
    elif args.output_dir:
        build(args.output_dir, args.week13_outcomes)
    else:
        parser.error('Select --validate-only or a new --output-dir.')


if __name__ == '__main__':
    main()
