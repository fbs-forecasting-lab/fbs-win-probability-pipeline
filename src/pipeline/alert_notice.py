"""Short plain-text alert emails through the fbs-pipeline-alerts topic; at most one per alert record.

A notice carries only the run token, alert code, severity, alert record ID, what to check and the
runbook section. It never carries bucket names, prefixes, account IDs, ARNs, keys or email addresses,
and it is refused if its text looks like any of them. Sending a notice changes no data, model or
schedule; a person reads it and reviews the alert.
"""

import re

from src.pipeline.cloud_ingestion import create_once
from src.pipeline.run_contract import ContractError, encode

RUNBOOK = 'docs/weekly-cloud-runbook.md, section "Monitoring, alerts and results"'
SEVERITIES = ('warning', 'critical')
# What a person checks first, by alert-code prefix. The runbook has the full review steps.
CHECKS = (
    ('application_failure', 'Open the execution history and the failed stage receipt for this run.'),
    ('orchestration_failure', 'Open the execution history: the workflow failed, timed out or was stopped.'),
    ('monitoring_processing_failure', 'Monitoring could not verify this run; check its stage receipts and hashes.'),
    ('invalid_', 'Scored rows had invalid features or probabilities; check the preparation and inference outputs.'),
    ('quarantine_rate', 'Too many games were quarantined; check kickoff and team fields in the capture.'),
    ('exclusion_rate', 'Too many games were excluded; check the eligibility reasons for this run.'),
    ('missing_history_rate', 'Too many teams lacked prior-season history; check the history sources.'),
    ('stale_observation', 'The schedule capture was old at forecast time; check the capture time.'),
    ('distribution_change_', 'A feature distribution moved away from training; compare this week with training.'),
    ('performance_change_', 'Scored games are worse than the holdout; review the monitoring report.'),
    ('results_performance_change_', 'Results are worse than the holdout by more than the policy limit; review the results object.'),
    ('results_capture_failed', 'The final-score capture failed; check the capture receipt. The next day uses a new token.'),
    ('results_processing_failure', 'The results job stopped; check its stage and the inputs it names.'),
)
FORBIDDEN_PATTERNS = (re.compile(r'(?<![0-9A-Za-z])[0-9]{12}(?![0-9A-Za-z])'), re.compile(r'arn:', re.I),
                      re.compile(r'@'), re.compile(r's3://', re.I), re.compile(r'AKIA|ASIA'))
CODE = re.compile(r'[a-z0-9_]{1,80}')
TOKEN = re.compile(r'[a-z0-9][a-z0-9-]{7,63}')
HEX = re.compile(r'[0-9a-f]{64}')


def what_to_check(code):
    for prefix, text in CHECKS:
        if code.startswith(prefix):
            return text
    return 'Review the alert record and its evidence.'


def message(run_token, reference):
    """Return (subject, body) for one alert reference {alert_id, code, severity}."""
    code, severity, alert_id = reference['code'], reference['severity'], reference['alert_id']
    if (not CODE.fullmatch(code) or severity not in SEVERITIES or not HEX.fullmatch(alert_id)
            or not TOKEN.fullmatch(run_token)):
        raise ContractError('Alert notice fields are malformed.')
    subject = f'[fbs-pipeline] {severity}: {code}'[:100]
    body = '\n'.join([
        'FBS pipeline alert. A person must review it.', '',
        f'Run token: {run_token}', f'Alert type: {code}', f'Severity: {severity}', f'Alert record: {alert_id}',
        f'What to check: {what_to_check(code)}', f'Runbook: {RUNBOOK}', '',
        'Nothing was retrained, approved or changed automatically.'])
    return subject, body


def check_private(text, private_values):
    """Refuse text that contains a configured private value or looks like an account, ARN, email or key."""
    if any(value and value in text for value in private_values) or any(p.search(text) for p in FORBIDDEN_PATTERNS):
        raise ContractError('Alert notice would expose private configuration; not sent.')


def notify(store, sns, topic_arn, run_token, reference, private_values):
    """Send one notice for a warning or critical alert, once: a no-overwrite marker claims it first.

    Returns 'sent', 'already_sent' or 'not_sent' (info alerts). A publish failure raises after the marker,
    so the Lambda error alarm reports it; the alert record itself stays for review.
    """
    if reference['severity'] not in SEVERITIES:
        return 'not_sent'
    subject, body = message(run_token, reference)
    check_private(subject + '\n' + body, private_values)
    store._private_bucket()
    key = store.prefix + '/monitoring/alerts/' + reference['alert_id'] + '/notice.json'
    marker = encode({'schema_version': 1, 'alert_id': reference['alert_id'], 'run_token': run_token,
                     'code': reference['code'], 'severity': reference['severity']})
    if not create_once(store, key, marker):
        if store._get(key) != marker:
            raise ContractError('Conflicting alert notice marker.')
        return 'already_sent'
    sns.publish(TopicArn=topic_arn, Subject=subject, Message=body)
    return 'sent'
