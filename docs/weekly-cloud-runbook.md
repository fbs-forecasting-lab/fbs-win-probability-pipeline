# Weekly cloud orchestration runbook (PM-05)

**Deployed and verified in AWS on November 20, 2026; operational publication withheld.**
Read the [request/evidence contract](weekly-cloud-contract.md) and
[verification summary](archive/verification/weekly-cloud-verification.md) before deployment review.

## Preserved restrictions and new interface

The verified ingestion, recovery-only preparation and modeling deployments stay
unchanged. Preparation still denies StartQueryExecution. Existing saved-sample
inference still requires the exact original dataset. The new weekly worker does
not weaken either contract: it uses the existing Python normalization/builder
for a separate scoring input, then reloads the trusted original model. It checks
unchanged training/holdout/aggregate bytes, records scoring provenance separately
and never invokes training. There is no new Athena dependency or query permission.

Current support is explicit weeks in season 2026 with the approved PM-04 model,
not a generalized future-season forecast system. Historical availability remains
unknown. Technical eligibility and operational publication approval are separate;
all completed runs currently end withheld/unapproved, including zero-row runs.

## Deployed resources and permissions

Region us-east-1; stack `fbs-weekly-pipeline`; eight new resources:

- Python 3.14 x86_64 Lambda `fbs-weekly-pipeline`, role
  `fbs-weekly-pipeline-execution`, retained 14-day log group
  `/aws/lambda/fbs-weekly-pipeline`, and async retry configuration (zero retries).
- Standard Step Functions workflow `fbs-weekly-pipeline` and role
  `fbs-weekly-workflow-execution` (invoke only the new worker).
- EventBridge Scheduler schedule `fbs-weekly-pipeline`, initially **DISABLED**,
  and role `fbs-weekly-schedule-execution` (start only this workflow).

The worker has 1,536 MiB memory, 512 MiB temporary storage, 300-second timeout,
reserved concurrency one and single-thread numeric libraries. Runtime updates
occur on function update. It shares the existing 20 pinned modeling dependencies.
Before any smoke, compare its runtime-version ARN with the protected model
deployment and verify code hash, exact role policies, concurrency and retry
settings. The loader also checks actual Python/library versions. Stop on mismatch;
do not bypass loading checks, update predecessors or refit to force compatibility.

Worker reads are limited to project raw/capture history, its weekly ledger, the
explicit protected model/claim/completion and original approved dataset/preparation.
Only `<prefix>/weekly/runs/` permits worker writes, with conditional creation.
Only the existing ingestion function can be invoked. No secret access, model/data
overwrite, deletion, bucket-setting mutation, Athena query or training permission
is added. Prefix-conditioned list probes cover weekly/ingestion ledgers and the
already readable raw season prefixes 2021–2026 with MaxKeys=1. Other prefixes,
other buckets and larger listings remain denied; 403 stays fatal.

The recurring schedule is Tuesday 12:00 UTC with a fixed explicit request and
execution name, not a moving week/latest lookup. Its universal StartExecution
target receives a JSON-string input through `ScheduleInput`; the private parameters
encode that string inside the outer target JSON. It has zero retries. The smoke
payload is historical/fixed and must **not** be activated as a production schedule.
Future activation requires separate review of timing, cutoff, source/model
evidence, run token and execution name. A repeated fixed execution does not create
a new weekly forecast. No schedule is enabled in this task or proposed smoke.

## Local evidence and package

```bash
.venv/bin/python -B -m unittest tests.test_cloud_weekly tests.test_weekly_packaging -v
.venv/bin/python -B -m unittest discover -s tests -v
.venv/bin/python -B bin/package_cloud_weekly.py --validate-only
.venv/bin/python -B bin/package_cloud_weekly.py \
  --output-dir data/processed/weekly-package-new
```

The packager reuses the modeling packager's exact dependency/native checks and
source allowlist approach. Output must be a new ignored directory. It excludes
only dependency tests/bytecode/command entry points, keeps runtime libraries and
licenses, and enforces Lambda's 250 MiB uncompressed limit. Actual new worker
Linux imports, durations and end-to-end behavior subsequently passed the bounded
PM-05C smoke; previous PM-04 execution alone was not proof for this workflow.

## Approved deployment and recovery records

The original ignored proposal and approval hashes remain in
`data/processed/pm05-readiness-20261120-final/`. Corrected hashes, preserved prior
template, call trace and IAM simulations are in
`data/processed/pm05c-recovery-20261120/`. Exact account/bucket/profile,
parameters, reviewed artifact location and six smoke events are private there.
Artifact key: `<prefix>/cloud-artifacts/cloud-weekly/<ZIP_SHA256>.zip` in
`<FBS_S3_BUCKET>`. The schedule stays disabled. No existing resource/permission
changes were made beyond the approved worker raw-listing correction. For future
approved work, recompute proposal/template/ZIP/dependency/implementation
hashes and source equality before any approved write.

Read-only service access and official coverage support Step Functions on the
active Free plan; Scheduler metadata access also succeeded. No billing
investigation was reopened. Resource creation and execution subsequently passed
the bounded recovery verification below.
Use existing credits/allowances only; stop if an upgrade is required. No Paid-plan
activation, purchase, subscription or Organizations enrollment is authorized.
Billable scope is bounded workflow transitions, Lambda runtime/requests, S3
storage/requests and retained logs. Storage continues after the smoke; this is
not a promise of unlimited free operation.

After explicit approval, conditionally upload the reviewed ZIP once and verify
its full streamed readback hash, then deploy the eight-resource stack:

```bash
aws s3api put-object --region us-east-1 --bucket "$PROJECT_BUCKET" \
  --key "$REVIEWED_ARTIFACT_KEY" --body "$REVIEWED_ZIP" --if-none-match '*'
aws cloudformation create-stack --region us-east-1 \
  --stack-name fbs-weekly-pipeline --template-body file://infra/cloud-weekly.yaml \
  --parameters file://"$REVIEW/parameters.json" \
  --capabilities CAPABILITY_NAMED_IAM --on-failure DO_NOTHING
```

Verify all eight resources and runtime/IAM gates before execution. The controller
may submit the exact prepared event to StartExecution and inspect DescribeExecution;
all stage coordination and processing happen in AWS. Keep SDK automatic retries
disabled. Execution names and stable request/capture tokens come from the proposal.

```bash
aws stepfunctions start-execution --region us-east-1 \
  --state-machine-arn "$REVIEWED_WORKFLOW_ARN" --name "$REVIEWED_EXECUTION_NAME" \
  --input file://"$REVIEW/replay-event.json"
```

### Original smoke scope (executed with scoped recovery)

| Execution | Worker-call limit | Expected evidence |
| --- | ---: | --- |
| Week 12 replay of explicit existing captures/model | 4 | Complete stage chain; verified technically selected rows and withheld summary |
| Completed replay with identical request/token | 1 | Unchanged bytes/metadata; no ingestion invocation or model reload |
| Conflicting week under original token | 1 | Claim rejection, no external work |
| Missing historical season | 1 | Request rejection before stage I/O |
| Observation exactly at cutoff | 4 | Zero technically eligible rows, zero predictions, withheld summary |
| Fresh explicit 2026 Week 13 capture | 8 | At most one ingestion invocation/HTTP attempt; distinct scoring identity; same protected model |

Maximum: **six executions, 19 worker invocations, one ingestion invocation, one
CFBD HTTP attempt, zero Athena queries and zero fits**. Each execution also has
the template's eight-advance cap and overall timeout. Expected negative refusals
are successful checks; any unexpected failure stops the sequence. If preparation
is pending, only bounded same-request progress/publication checks are permitted.
An ambiguous capture response is never followed by another ingestion invocation.

The fresh-event cutoff is fixed at **2026-11-20T23:59:00Z**. If capture occurs at
or after that cutoff, observations remain ineligible; do not move the cutoff,
refetch or choose a fresh token automatically. No prediction-count promise is
made. The replay cutoff is 2026-11-20T12:00:00Z; its Week 12 snapshot is historical.
The minimum new-path proof is one fresh Week 13 capture and **no** query, because
the weekly feature adapter calls the existing Python builder directly. Even a
successful run remains retrospective/unapproved and may have zero eligible rows.

Collect execution history, all stage/summary hashes, exact model/source/feature/
cutoff identities, technical/quarantine reasons, prediction counts/complementary
probabilities, code/runtime versions, invocation counts and source/object metadata
before/after replay. Verify no model-fit/query start and no duplicate capture.
Record actual values, not historical metric substitutions. Keep private detailed
evidence ignored and publish only a sanitized summary.

## Observed recovery and execution

PM-05B's first execution stopped during preparation after two worker calls, with
no ingestion invocation or fetch. Raw-manifest optional reads required a listing
probe absent from the initial policy. The execution and four prior run objects
remain preserved. PM-05C added only the six readable raw season prefixes to the
existing bucket/max-keys-one allowance, without changing object permissions,
application ZIP, runtime, requests, tokens, model references, cutoff or schedule.
Nineteen focused tests, 258 full offline tests, template checks and 94 exact-context
IAM simulations passed. No additional permission mismatch was found.

The semantic change-set guard accepts only the direct WeeklyRole.Policies change
and the reviewed dependent Weekly.Role, WorkflowRole.Policies and
Workflow.Definition/RoleArn reevaluations, all Modify/Replacement=False. It rejects
additions, deletions, replacements, other direct changes and broader permissions.
The saved change set was executed once. Physical identities, actual policy and
six allowed raw probes were verified before restoring concurrency to one.

Recovery resumed preparation with the original run token under a distinct
execution name. The six recovery events used 3/1/1/1/4/4 worker calls: resume,
completed replay, conflict, missing history, cutoff equality and fresh Week 13.
That is six additional executions and 14 calls, or **seven executions and 16
calls cumulatively**. Exactly one ingestion invocation and one CFBD HTTP attempt
occurred; there were zero Athena queries and zero fits. No stage was refetched
or retrained to force success.

Resume and completed replay each produced 59 technical rows/predictions; cutoff
equality produced zero/zero; fresh Week 13 produced 53/53. Processing completions
were withheld with workflow_completed=true and 69 verified linked hashes.
Conflict and missing history were expected failed executions. Original sources,
protected datasets/models, predecessor configuration and bucket settings stayed
unchanged. Completed replay preserved bytes/metadata without repeated external
work. Fresh precheck and retrieval were 22:15:17.181688Z and 22:15:28.666663Z on
November 20, before the unchanged 23:59 cutoff.

The worker remains Active with concurrency one and the schedule DISABLED. See
the [verification summary](archive/verification/weekly-cloud-verification.md) for all actual counts,
exclusion reasons, runtime/memory and remaining operational limitations.

## Failure and recovery

On an unexpected deployment/smoke failure, stop the workflow, set only the new
weekly worker's reserved concurrency to zero, and leave the schedule disabled.
Preserve execution history, captures, stage receipts, partial results and logs.
Do not disable ingestion/preparation/modeling, change settings, expand permissions,
refetch, query, train or choose new tokens to obtain success. A still-running
ingestion call may finish its original capture; preserve it and inspect receipts.
Workflow timeout does not cancel an already running Lambda; no replacement call
is permitted while the outcome is ambiguous. Reviewed recovery may use a new
execution name with the same request/token; completed evidence is never rewritten.

Alerts must request investigation and an approval/evidence review, never retrain.
Cleanup requires separate authorization; no deletion or recurring activation is
included in this proposal.

## Scheduler planner (PM-17)

**Deployed in AWS on 2026-11-28 (UTC); its first scheduled run succeeded on
2026-11-30 (see [First scheduled run (Week 14)](#first-scheduled-run-week-14)).**
The planner replaces hand-built
weekly requests with one rule: a scheduler firing chooses the week, and everything
else stays pinned. It changes nothing in the deployed `fbs-weekly-pipeline` stack.
The existing **DISABLED** `fbs-weekly-pipeline` schedule stays as it is.

### Design

EventBridge Scheduler invokes the Lambda `fbs-weekly-planner` asynchronously.
The function is `src/pipeline/weekly_planner.py`, and its package holds only
`src/__init__.py`, `src/pipeline/__init__.py` and that module. It uses only the
standard library and the runtime's boto3. It never imports the weekly contract
or any preparation/dataset code. It validates everything before it creates a
client, then sends **one** `states:StartExecution` to the existing workflow.

- **Input.** Scheduler sends `scheduled_time`, `schedule_arn`, `execution_id` and
  `attempt` from its context attributes, plus an optional `label`
  (`^[a-z0-9]{1,8}$`). Any other key is refused.
- **Week.** A fixed UTC table allows only Week 14 `[2026-11-30T08:00Z,
  2026-12-07T08:00Z)` and Week 15 `[2026-12-07T08:00Z, 2026-12-12T08:00Z)`. Week 14
  runs Monday 03:00 to Monday 03:00 America/New_York. Week 15 is shorter: it runs
  Monday 03:00 to Saturday 03:00, because the CFBD postseason begins
  2026-12-12T08:00Z. Both weeks are in EST, with no DST change. Week 13, earlier
  weeks and postseason times are refused. The table must not be extended.
- **Calendar confirmation.** On 2026-11-28 (UTC) a read-only preflight saved the CFBD
  2026 calendar to ignored
  `data/processed/pm17-week14-schedule/preflight/cfbd-calendar-2026.json`
  (SHA-256 `94f31795379709068f63b4e3740eea11d2f13c4d5f6b8223b9764bdd3146e00a`).
  It lists regular Week 14 as 2026-11-30T08:00Z to 2026-12-07T07:59Z, regular
  Week 15 as 2026-12-07T08:00Z to 2026-12-12T07:59Z, and the postseason starting
  2026-12-12T08:00Z. The table above matches it.
- **Army–Navy.** The December 8 run includes Army–Navy only if CFBD tags that
  game week 15, regular season. Otherwise the run may validly score zero games;
  that is not a failure.
- **Cutoff.** `forecast_cutoff` is `scheduled_time` + 2,700 s (45 minutes).
- **Identities.** The run token and execution name are
  `fbs-sched-2026-w<NN>[-<label>]`. The capture token adds `-capture`. Both are
  deterministic and satisfy the worker token rule. Neither matches any PM-05,
  PM-07b or PM-16 token.
- **Pinned values.** `PINNED_REQUEST` (JSON) holds schema version 1, season 2026,
  retrospective-demo permission, the five 2021–2025 history captures and the
  approved model reference. `STATE_MACHINE_ARN` names `fbs-weekly-pipeline`.
- **Request.** Exactly the worker's ten keys, with capture-mode scoring and
  `previous_run: null`. It is encoded compactly with sorted keys, like the PM-16
  request, so a retried firing sends byte-identical input.
- **Log.** Each invocation writes one JSON line with:
  - the scheduled time, schedule ARN, scheduler execution ID, attempt and label
  - the week, run token, cutoff and request SHA-256
  - the outcome, plus the execution ARN or the refusal reason

  The line never includes pinned hashes, credentials or unvalidated input.

The private parameter value is in ignored
`data/processed/pm17-week14-schedule/planner-parameters.json`. It was built,
read-only, from the pinned values in PM-16's `weekly-request.json` (SHA-256
`b0f891b7…a680f`). It is 2,508 characters, inside Lambda's 4 KB environment
limit. It holds only `PinnedRequest`. `CodeBucket`, `CodeKey` and
`StateMachineArn` are added during deployment review. Until then
`create-change-set` fails on missing parameters before it creates any resource.

### Scheduler date format and the first create (2026-11-28 UTC)

EventBridge Scheduler accepts `StartDate` and `EndDate` only as
`yyyy-MM-ddTHH:mm:ss.SSSZ`, so milliseconds are required (`2026-12-02T05:00:00.000Z`,
not `2026-12-02T05:00:00Z`). CloudFormation's template validation does not check
this. The first create (change set `planner-create-20261128`) rolled back on
2026-11-28 UTC because `TuesdaySchedule` failed with "EndDate needs to follow the
format yyyy-MM-ddTHH:mm:ss.SSSZ". The old seconds-only strings were pinned in the
template, the packager and the tests, so the offline gates passed them. All three
now require the millisecond strings, and a test checks that every date bound
fully matches `^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3}Z$`.
The planner ZIP does not contain the template, so its bytes and hash did not
change and the uploaded object was reused.

**Retained log group.** `PlannerLogs` has `DeletionPolicy: Retain`. Any rollback
of a create (or a stack delete) therefore leaves `/aws/lambda/fbs-weekly-planner`
behind, and the next create fails because the name already exists. Before
recreating, confirm that the leftover group has 0 log streams and 0 stored bytes,
then delete it under its own approval. A `ROLLBACK_COMPLETE` stack with no live
resources (all `DELETE_COMPLETE`, except a retained `DELETE_SKIPPED` log group)
must also be deleted before a new create. `list-stack-resources` still lists all
nine logical IDs on such a stack, so check their statuses, not the count.

### Scheduler role trust and the second create (2026-11-28 UTC)

The second create (change set `planner-create-20261128b`, after the date fix)
rolled back on 2026-11-28 UTC. `Week14ProofSchedule` and `TuesdaySchedule` failed
with "The execution role you provide must allow AWS EventBridge Scheduler to
assume the role." The first create never reached this point, because its date
error cancelled the other schedules.

**Cause.** The `ScheduleRole` trust statement had two conditions:
`StringEquals aws:SourceAccount` and `ArnLike aws:SourceArn
…:schedule/default/fbs-weekly-planner-*`. AWS's
[Scheduler confused-deputy guidance](https://docs.aws.amazon.com/scheduler/latest/UserGuide/cross-service-confused-deputy-prevention.html)
says `aws:SourceArn` must be a schedule **group** ARN, never a single schedule or a
name prefix. Scheduler checks that it can assume the role when it creates the
schedule. With a schedule-scoped `aws:SourceArn`, that check fails.

**Why account-only.** The trust now has a single condition:
`"StringEquals": {"aws:SourceAccount": {"Ref": "AWS::AccountId"}}`. A
`schedule-group/default` `aws:SourceArn` would be the documented alternative,
but AWS re:Post reports the same error even with a group condition. Retrying it
would risk a third rollback, and it would add little: every schedule this stack
creates is in the default group. The account condition still blocks the
confused-deputy case, where Scheduler acts for another account. What the role
can do is unchanged. `ScopedPlannerInvoke` allows only `lambda:InvokeFunction`
on the planner ARN, so any schedule in this account that uses the role can do no
more than invoke the planner. The planner then refuses any `schedule_arn` that
is not a default-group `fbs-weekly-planner-*` schedule (see **Refusal rules**).
Tests require exactly this condition. They also fail if any trust
`aws:SourceArn` names a schedule or a schedule-name prefix. The planner ZIP did
not change (14,389 bytes, SHA-256 `32976f6e…24d0`), so the uploaded object is
reused.

**Execution without rollback.** The third create is executed with
`--disable-rollback`. If it fails, the resources that were created stay in place
for diagnosis, and the stack sits in `CREATE_FAILED` instead of rolling back.
Scheduler's assume-role check can fail briefly while a new role's trust policy
propagates through IAM. If the **only** failed resources are schedules with that
assume-role message, wait 120 s. Then create one `UPDATE` change set with the
identical template and parameters, review it (it should re-create only the
failed schedules), and execute it after separate approval:

```bash
aws cloudformation create-change-set --region us-east-1 \
  --stack-name fbs-weekly-planner --change-set-name <retry-change-set-name> \
  --change-set-type UPDATE --template-body file://infra/cloud-weekly-planner.yaml \
  --parameters file://<private-parameters-file> \
  --capabilities CAPABILITY_NAMED_IAM
aws cloudformation describe-change-set --region us-east-1 \
  --stack-name fbs-weekly-planner --change-set-name <retry-change-set-name>
aws cloudformation execute-change-set --region us-east-1 \
  --stack-name fbs-weekly-planner --change-set-name <retry-change-set-name>
aws cloudformation wait stack-update-complete --region us-east-1 \
  --stack-name fbs-weekly-planner
```

Any other failure, or a second assume-role failure, means stop. Save
`describe-stack-events` (redacted) for review.

### Stack `fbs-weekly-planner` (nine resources)

| Resource | Key settings |
| --- | --- |
| Log group `/aws/lambda/fbs-weekly-planner` | 14-day retention, retained on delete |
| Role `fbs-weekly-planner-execution` | Trusts Lambda; allows only `states:StartExecution` on `StateMachineArn` and log writes to its own group |
| Lambda `fbs-weekly-planner` | python3.14 x86_64, 128 MB, 30 s, reserved concurrency 1 |
| Async invoke config | 0 retries, 300 s maximum event age |
| Role `fbs-weekly-planner-schedule` | Trusts Scheduler with `StringEquals aws:SourceAccount` only (no `aws:SourceArn`; see above); allows only `lambda:InvokeFunction` on the planner |
| `fbs-weekly-planner-week14-proof` | `at(2026-11-30T12:00:00)` New York = 17:00Z; **ENABLED**; no label |
| `fbs-weekly-planner-week14-backup` | `at(2026-11-30T15:00:00)` New York = 20:00Z; **DISABLED**; label `r2` |
| `fbs-weekly-planner-tuesday` | `cron(0 7 ? * TUE *)` New York, StartDate `2026-12-02T05:00:00.000Z`, EndDate `2026-12-09T05:00:00.000Z`; **ENABLED**; no label |
| Alarm `fbs-weekly-planner-errors` | Lambda `Errors` ≥ 1 in 60 s; `ActionsEnabled: false` |

All three schedules share these settings:

- America/New_York time with `FlexibleTimeWindow` OFF
- retry policy: 2 retries, 300 s maximum event age
- default `ActionAfterCompletion`

The planned firings are:

- **Proof.** Plans Week 14 with cutoff 17:45Z, token `fbs-sched-2026-w14` and
  capture `fbs-sched-2026-w14-capture`.
- **Backup.** Plans `fbs-sched-2026-w14-r2` with cutoff 20:45Z, a separate run
  with its own capture.
- **Tuesday.** Its date bounds leave exactly one firing: December 8, 07:00 New
  York (12:00Z). That plans Week 15 with cutoff 12:45Z and token
  `fbs-sched-2026-w15`.

### Refusal rules

The planner raises, and starts nothing, when any of these holds:

- a key is missing or extra, or the label is invalid
- `scheduled_time` is not a UTC `…Z` timestamp. That covers naive or offset
  forms, hour 24 and impossible dates.
- the schedule ARN is not a default-group `fbs-weekly-planner-*` schedule
- the execution ID or attempt number is malformed
- the time is outside Weeks 14–15, or the cutoff would fall after the week ends
- the invocation is more than 300 s after, or more than 60 s before, its
  scheduled time
- `PINNED_REQUEST` is invalid. That covers a missing or extra key, any
  `previous_run`, duplicate JSON keys or NaN, a season other than 2026, history
  that is not 2021–2025 in order, or bad hex or manifest names.
- `STATE_MACHINE_ARN` is not the `fbs-weekly-pipeline` state machine
- StartExecution returns `ExecutionAlreadyExists` (a closed run or different
  input under the same name), any other client or connection error, or an
  unexpected execution ARN

If the same name and input arrive while that execution is still running, Step
Functions returns the original execution, which counts as success. The SDK
client makes one attempt only. A failed asynchronous invocation is not retried
(0 retries). Scheduler retries only its own failure to invoke the function.
Whatever happens, the next step is a review by execution name. Nobody picks a
new token.

### Kill switch

Set the planner's reserved concurrency to **0**:

```bash
aws lambda put-function-concurrency --region us-east-1 \
  --function-name fbs-weekly-planner --reserved-concurrent-executions 0
```

After that, invocations are throttled. Queued events expire after 300 s and are
discarded, so no StartExecution can happen. Restoring concurrency 1 does not
replay a missed firing: a late replay would be refused anyway. The worker's own
kill switch (weekly worker concurrency 0, above) is separate and unchanged.

### Verification steps (1–6 run 2026-11-28 to 2026-11-30 UTC; see [First scheduled run (Week 14)](#first-scheduled-run-week-14))

1. **Local.** Run the full offline suite and both validators:

   ```bash
   .venv/bin/python -B -m unittest tests.test_weekly_planner tests.test_weekly_planner_packaging -v
   .venv/bin/python -B -m unittest discover -s tests -v
   .venv/bin/python -B bin/package_cloud_weekly.py --validate-only
   .venv/bin/python -B bin/package_cloud_weekly_planner.py --validate-only
   .venv/bin/python -B bin/package_cloud_weekly_planner.py --output-dir data/processed/pm17-planner-package
   ```

   The ZIP is stored (not deflated) with fixed metadata, so its SHA-256 depends
   only on the three source files. Record that hash in the review.
2. **Calendar.** Done on 2026-11-28 (UTC) (see **Calendar confirmation** above): the
   Week 15 end moved to 2026-12-12T08:00Z to match CFBD. If a later read-only
   check shows different windows, stop and change the table under review.
3. **Model.** Read the deployed worker's `APPROVED_MODEL_REFERENCE` and confirm
   it equals the pinned `model_reference`. Print only the comparison result.
4. **Upload and deploy.** After approval, upload the reviewed ZIP once with
   `--if-none-match '*'` and verify the full readback hash. Add the three
   reviewed parameters to the private file. Then create the stack through a
   reviewed change set, never with `create-stack`:

   ```bash
   aws cloudformation validate-template --region us-east-1 \
     --template-body file://infra/cloud-weekly-planner.yaml
   aws cloudformation create-change-set --region us-east-1 \
     --stack-name fbs-weekly-planner --change-set-name <change-set-name> \
     --change-set-type CREATE --template-body file://infra/cloud-weekly-planner.yaml \
     --parameters file://data/processed/pm17-week14-schedule/planner-parameters.json \
     --capabilities CAPABILITY_NAMED_IAM
   aws cloudformation wait change-set-create-complete --region us-east-1 \
     --stack-name fbs-weekly-planner --change-set-name <change-set-name>
   aws cloudformation describe-change-set --region us-east-1 \
     --stack-name fbs-weekly-planner --change-set-name <change-set-name>
   ```

   The description must show exactly nine `Add` changes: `PlannerLogs`,
   `PlannerRole`, `Planner`, `PlannerAsync`, `ScheduleRole`,
   `Week14ProofSchedule`, `Week14BackupSchedule`, `TuesdaySchedule` and
   `PlannerErrorsAlarm`. Stop for review. After separate approval, execute it
   and wait:

   ```bash
   aws cloudformation execute-change-set --region us-east-1 \
     --stack-name fbs-weekly-planner --change-set-name <change-set-name> \
     --disable-rollback
   aws cloudformation describe-stacks --region us-east-1 \
     --stack-name fbs-weekly-planner --query 'Stacks[0].StackStatus'
   ```

   Poll `describe-stacks` until the status is terminal. `wait
   stack-create-complete` cannot be used, because it errors on `CREATE_FAILED`.
   If it fails, save `describe-stack-events` (redacted). Use the update retry in
   **Scheduler role trust and the second create** only if the failure is solely
   the schedule assume-role error. Otherwise stop. A create that rolls back
   leaves a `ROLLBACK_COMPLETE` stack and the retained log group; see
   **Retained log group** above before trying again.

5. **Post-deploy.** Check every setting before 2026-11-30 12:00 New York:
   - exactly nine resources
   - the planner's runtime, memory, timeout and code hash, and its environment
     variable names only, not their values
   - concurrency 1 and the async config (0 retries, 300 s)
   - each schedule's state, expression, time zone, date bounds, retry policy and
     input
   - both role policies exactly
   - the alarm still has `ActionsEnabled: false`
   - the `fbs-weekly-pipeline` schedule is still DISABLED
6. **Proof firing.** Read the single planner log line. Describe execution
   `fbs-sched-2026-w14` by name and compare its input SHA-256 with the logged
   `request_sha256`. Then follow the existing evidence checks:
   - one ingestion invocation and capture token `fbs-sched-2026-w14-capture`
   - the cutoff is 17:45Z
   - the summary is withheld
7. **Backup.** Enable it only through a reviewed stack update, and only if the
   proof was refused before StartExecution and no `fbs-sched-2026-w14` execution
   exists. It creates a second Week 14 run, so record why.
8. **Tuesday firing.** On December 8, repeat step 6 for `fbs-sched-2026-w15`
   with cutoff 12:45Z.

At-schedules stay in place after they fire, because the default
`ActionAfterCompletion` deletes nothing. Removing the stack or schedules needs
separate authorization.

Official references: [Free-plan serverless coverage](https://aws.amazon.com/free/serverless/),
[Standard execution identity](https://docs.aws.amazon.com/step-functions/latest/apireference/API_StartExecution.html),
[Scheduler universal targets](https://docs.aws.amazon.com/scheduler/latest/UserGuide/managing-targets-universal.html).

### First scheduled run (Week 14)

The proof schedule fired on November 30, 2026, and a read-only check afterward
passed every item. Evidence is in ignored
`data/processed/pm17-week14-schedule/run-check/`; account IDs, the bucket and the
S3 prefix are redacted there as `<account>`, `<bucket>` and `<prefix>`.

| Item | Value |
| --- | --- |
| Execution | `fbs-sched-2026-w14`, **SUCCEEDED** |
| Started / stopped (UTC) | Nov 30 17:00:10 / 17:01:35 |
| Started by | the planner role `fbs-weekly-planner-execution` (one CloudTrail `StartExecution` event, 17:00:10Z) |
| Planner log | one JSON line, attempt 1, outcome `started`, 0 error lines, alarm `OK` |
| `request_sha256` | `0bc0bae45d6f5b4ce279ef5c7f1e226af1ae9c1ba2ed2426df33bbc6e1e58add` (equals the execution input SHA-256) |
| CFBD capture (UTC) | 17:00:35 |
| Predictions stored (UTC) | 17:01:16 |
| Run cutoff (UTC) | 17:45 |
| Games | 10 captured, 9 scored, 1 excluded |
| Excluded | 401874049 North Dakota State at New Mexico, `missing_away_history` |
| Summary | withheld; 69/69 artifact hashes matched |

The model reference equals the worker's approved reference. The planner and
worker code hashes are unchanged, and the `fbs-weekly-pipeline` schedule is still
DISABLED. The earliest scored kickoff is 2026-12-04T23:00Z, after the cutoff.

`checks.json` SHA-256:
`c49a20e855814c233443d75327c4205cb656ba2ecc6b80dcd246e1d4239e77fa`.

**Next firing.** The Tuesday schedule fires once, on December 8 at 07:00 Eastern
(12:00Z). It plans Week 15 as `fbs-sched-2026-w15` with cutoff 12:45Z; check it
with verification step 8.

## Demo notebook

[`notebooks/demo/weekly_cloud_demo.ipynb`](../notebooks/demo/weekly_cloud_demo.ipynb)
(code in `src/pipeline/demo_run.py`) starts **one** labeled demo execution of the
deployed `fbs-weekly-pipeline` workflow, watches it, and shows the forecasts it
stored.

It is kept as a record of the demo on November 30, 2026, and could start a live run
only from November 30 to December 7, 2026. Leave `RUN_LIVE = False`: the rehearsal
still works but sends nothing to AWS.

- **Start.** It reads the pinned history and model from the deployed planner's
  configuration (read-only), builds the Week 14 request the planner would build
  (cutoff = the start minute + 45 minutes), checks it against the weekly
  contract, and sends one `StartExecution` named
  `fbs-demo-2026-w14-<yyyymmdd>t<hhmm>z`. It refuses a name that already exists
  and never retries the start.
- **Watch.** It reads the execution history and prints one line per stage
  (Capture → Prepare → Score → Store) until the run ends.
- **Show.** It reads the stored predictions and exclusions from S3, after checking
  every file's SHA-256 against the run summary, and shows a table and a chart.
- **Cloud only.** Capture, preparation, scoring and storage all run in AWS. The
  notebook only starts, watches and reads; it does no local training or scoring.
- **Dry run by default.** The committed setting is `RUN_LIVE = False`, which makes
  no AWS connection. Set it to `True` only for a recorded run, then set it back
  and clear outputs before committing. Displayed text is redacted (ARNs, account
  IDs, keys, bucket and prefix).
- **Separate from scheduled forecasts.** Demo runs use their own `fbs-demo-…` run
  and capture tokens, so they make their own CFBD capture and write their own run
  folders. They never change a `fbs-sched-…` run or any schedule. Like every weekly
  run, they end withheld and are not approved forecasts.

### Demo runs on November 30, 2026

A read-only check at 22:07Z recorded both demo executions from that day. The
redacted evidence is in ignored `data/processed/demo-w14-run-check/`.

| Execution | Status | Started / stopped (UTC) | Cutoff (UTC) | Games captured / scored / excluded |
| --- | --- | --- | --- | --- |
| `fbs-demo-2026-w14-20261130t1945z` | **SUCCEEDED** | 19:45:48 / 19:46:59 | 20:30 | 10 / 9 / 1 |
| `fbs-demo-2026-w14-20261130t1950z` | **SUCCEEDED** | 19:50:07 / 19:51:07 | 20:35 | 10 / 9 / 1 |

Both summaries are withheld, with 69/69 artifact hashes matched. Both runs scored
the same nine games as `fbs-sched-2026-w14`, with the same probabilities. Each
excluded North Dakota State at New Mexico (`missing_away_history`).

**`fbs-demo-2026-w14-20261130t1950z` is the run shown in the final presentation
video.**

Neither demo run affected the scheduled run or the schedules:

- `fbs-sched-2026-w14` is unchanged: same status, start and stop times, input,
  output (compared after redacting the prefix, as the saved copy is), and summary
  SHA-256 and last-modified time.
- The proof, backup and Tuesday schedules match their post-deploy readback field
  for field. The backup is still **DISABLED**. The Tuesday schedule is still
  **ENABLED**, with the same cron expression, time zone and date bounds.
- The `fbs-weekly-pipeline` schedule is still **DISABLED**.
- No other execution had started on November 30 by the time of the check.

## Postseason (2026–27)

Bowl and College Football Playoff games use the same weekly workflow, pinned model and
inputs. Nothing here changes a regular-season request: a request with no `season_type`
is regular season and validates and runs as before.

### What changed

- **Capture and query.** The capture contract, the CFBD query (`seasonType`) and the
  snapshot checks accept `season_type: "postseason"`, but only for the 2026 scoring
  season. History snapshots (2021–2025) must still be full regular seasons and are
  refused otherwise.
- **Weekly request.** A postseason request carries `"season_type": "postseason"`. CFBD
  files every postseason game under week 1, so the worker refuses any scoring capture
  whose season type differs from the request. Postseason week 1 can never match
  regular week 1.
- **Planner.** A firing whose input includes `"season_type": "postseason"` plans
  postseason week 1 inside the fixed window 2026-12-12T08:00Z to 2027-01-26T08:00Z.
  The cutoff rule is unchanged (start minute + 45 minutes), and so are the checks and
  exclusion reasons. The model reference stays pinned to `13af20a7…`; nothing looks
  up a "latest" model.
- **Model identity bridge.** Model checks hash ten source files, and the edits above
  touch some of them. `src/pipeline/model_bridge.py` and
  `model_identity_bridge_v1.json` let scoring and monitoring keep verifying model
  `13af20a7…` only. Each changed file is listed with its old and new SHA-256 and a
  reason, and every other hashed file must match training byte for byte. Any other
  model, any other difference, or a missing or edited record is refused as before.
  `preparation_identity_v2.json` does the same for the preparation identity.

### Run tokens

`fbs-sched-2026-p01-YYYYMMDD`, where the date is the New York calendar date of the
firing. The capture token adds `-capture`, and an optional label adds `-<label>`. There
is one run per date. A second firing on the same date has a different cutoff, so Step
Functions refuses it (`ExecutionAlreadyExists`). A Scheduler retry of the same firing
is the same execution.

### Schedules (planner stack; both default to DISABLED)

| Schedule | Expression (America/New_York) | Fires |
| --- | --- | --- |
| `fbs-weekly-planner-postseason-first` | `at(<PostseasonFirstRunTime>)` | once, at the parameter time |
| `fbs-weekly-planner-postseason-monthu` | `cron(7 13 ? * MON,THU *)`, no StartDate, EndDate 2027-01-26T05:00Z | 10 times, Thursday, December 24 through Monday, January 25, at 13:07 (cutoff 13:52) |

**Moved out of the morning (decided December 21, 2026).** The Monday/Thursday
schedule was `cron(0 9 ? * MON,THU *)` (09:00, cutoff 09:45) through the
Monday, December 21 run. Every CFBD fetch that started on the hour between 07:00
and 09:00 ET took 13 to 30 seconds (four timed out); every afternoon or evening
fetch took about 0.5 seconds. The new expression deploys with the planner
template (see [Deploy plan](#deploy-plan)), with the same time zone and EndDate
and **no StartDate**. The planner needs no code change: the
cutoff is the firing time plus 45 minutes, the token date is the New York date
of the firing, and the window check uses only the fixed postseason window.

**Why there is no StartDate.** Scheduler sends the whole schedule on every
update and refuses a StartDate more than 5 minutes in the past. The first try of
this change, on December 21 at 13:15 ET, rolled back on the template's fixed
`2026-12-21T05:00:00.000Z`. The results schedule had the same problem
(`2026-12-18T05:00:00.000Z`). Both schedules now set only EndDate. Scheduler
never fires a missed cron time, so the first firing is the next cron time after
the update completes, and EndDate still bounds the last one. Both packagers
refuse a StartDate on these schedules and still require EndDate in the
millisecond format.

| Firing (ET) | Run token | Cutoff (ET / UTC) |
| --- | --- | --- |
| Thu Dec 24, 13:07 | `fbs-sched-2026-p01-20261224` | 13:52 / 18:52Z |
| Mon Dec 28, 13:07 | `fbs-sched-2026-p01-20261228` | 13:52 / 18:52Z |
| Thu Dec 31, 13:07 | `fbs-sched-2026-p01-20261231` | 13:52 / 18:52Z |
| Mon Jan 4, 13:07 | `fbs-sched-2026-p01-20270104` | 13:52 / 18:52Z |
| Thu Jan 7, 13:07 | `fbs-sched-2026-p01-20270107` | 13:52 / 18:52Z |
| Mon Jan 11, 13:07 | `fbs-sched-2026-p01-20270111` | 13:52 / 18:52Z |
| Thu Jan 14, 13:07 | `fbs-sched-2026-p01-20270114` | 13:52 / 18:52Z |
| Mon Jan 18, 13:07 | `fbs-sched-2026-p01-20270118` | 13:52 / 18:52Z |
| Thu Jan 21, 13:07 | `fbs-sched-2026-p01-20270121` | 13:52 / 18:52Z |
| Mon Jan 25, 13:07 | `fbs-sched-2026-p01-20270125` | 13:52 / 18:52Z |

The last cutoff, 2027-01-25T18:52Z, is before both the schedule's EndDate
(2027-01-26T05:00Z) and the end of the planner's postseason window
(2027-01-26T08:00Z). A game that kicks off on a firing day between 09:45 and
13:52 ET is no longer re-forecast that day; its latest forecast stored before
kickoff comes from the previous run.

### Repeated forecasts

Each later run captures the postseason schedule again and re-forecasts every game still
ahead of its cutoff with the same pinned model and the same pinned 2021–2025 inputs.
Features use only 2025 team summaries, so a game's probability repeats from run to run
unless its matchup or site changes. Evaluation will use each game's latest forecast
stored before kickoff.

### Offline check (2026-12-17)

The saved audit response was run through the planner, an in-memory capture and the
preparation stage with a cutoff of 2026-12-18T01:00Z (Thursday 8:00 PM ET). Results:

- 46 postseason games captured, 40 FBS vs FBS, and 37 FBS games after the cutoff.
- 36 eligible to score (31 at neutral sites).
- 1 excluded: Ohio at North Dakota State (`missing_home_history`).

### First postseason run (2026-12-17)

The ingestion, weekly-worker and planner stacks were updated from c520ec7 on
December 17, 2026, and the one-time schedule fired that afternoon. Redacted
evidence (`<bucket>`, `<prefix>`, `<account>`) is in ignored
`data/processed/postseason-first-run/`.

**Before deployment.** The read-only bridge check printed `BRIDGE OK f2f5554015ec`
under Python 3.14.10. The same check from 27dd6c3 failed with "not a completed
result from the trusted training implementation". Run the check with Python
3.14.10: the training claim records the interpreter version, so the local 3.14.2
`.venv` fails it with "Training origin claim differs".

**Deployment.** Each stack update changed only its code key, plus the planner's
postseason parameters and two new schedules. Every other parameter kept its
previous value. Role policies, the workflow definition and the old schedules
read back unchanged.

| Function | ZIP SHA-256 | Deployed code hash matches |
| --- | --- | --- |
| `fbs-cloud-ingestion` | `1c7a7f3e1dc0f1d457c5c0d464e0158b389fa055e7bc39a58505efb5c8241797` | yes |
| `fbs-weekly-pipeline` | `e23f56d551739216884ad24dad1fa01c767c4ea121b50ed347e4087a03b3fc6d` | yes |
| `fbs-weekly-planner` | `1f712589f90b6b6d5b38aec1aefd3b618cf889d2f611605e17fba06c2bd722a7` | yes |

The weekly worker's `APPROVED_MODEL_REFERENCE` and `APPROVED_TRAINING_REFERENCE`
are unchanged.

**Run record.**

| Item | Value |
| --- | --- |
| Execution | `fbs-sched-2026-p01-20261217`, **SUCCEEDED** |
| Scheduled / started / stopped (UTC) | 21:30:00 / 21:30:46 / 21:31:58 (16:30 ET firing) |
| Planner log | one line, attempt 1, outcome `started`; alarm `OK` |
| `request_sha256` | `67a9149d6a4ea1da951aa40451a219459fd01c11c8b78d2a00c032c8cfa4d4df` |
| Forecast cutoff (UTC) | 2026-12-17T22:15Z |
| CFBD capture (UTC) | 21:30:57, `seasonType=postseason`, `classification=fbs` |
| Games | 40 captured (all FBS vs FBS), 37 after the cutoff, 36 scored |
| Excluded | 401923399 Ohio at North Dakota State, `missing_home_history` |
| Completed before the cutoff | Kennesaw State at Tulsa, Buffalo at North Texas, South Alabama at Fresno State (`prediction_target_completed`) |
| Summary | withheld; 69/69 artifact hashes matched |
| Model | `13af20a7…`, equal to the worker's approved reference |
| Worker runtime | `python:3.14.mainline.v118` (INIT_START) |

The capture asks CFBD for FBS games only, as regular-season captures do. The
offline check's figure of 46 came from an unfiltered audit response, which also
held 6 non-FBS games. The 40 captured game IDs equal that response's 40
FBS-vs-FBS games.

**Weekly worker runtime pin.** The training claim stores the Python version
(3.14.10), and the worker runs `UpdateRuntimeOn: FunctionUpdate`, so a code update
could move it to a newer runtime and fail the model check. Before the worker
update, its runtime management was set to **Manual**, pinned to the December 8
runtime version `python:3.14.mainline.v118`
(`arn:aws:lambda:us-east-1::runtime:eaebdc1115476ede1dce9876df554dcaaae527c20c43bd19bfeaa754e9eafb4d`).
The pin survived the stack update. The planner and ingestion functions started
on `v120` that day, so a newer runtime exists.

- The pin was made **outside CloudFormation** (`PutRuntimeManagementConfig`).
  `infra/cloud-weekly.yaml` still said `FunctionUpdate` until December 21.
- Any future update of the `fbs-weekly-pipeline` stack must carry the pin. Read
  the runtime management config before and after the update; it must stay Manual
  on `v118`.
- The pin has been in the template since the December 21 deploy; see [Model registry and pins](#model-registry-and-pins).
  That change also moves the worker's handler to the registered-model entry point.

**Schedule state after the run.**

| Schedule | State |
| --- | --- |
| `fbs-weekly-planner-postseason-first` | ENABLED (at 2026-12-17T16:30:00 ET; has fired) |
| `fbs-weekly-planner-postseason-monthu` | **ENABLED**; next firing Mon Dec 21, 2026 09:00 ET, 11 firings through Jan 25, 2027 (moved to 13:07 ET on December 21, after that day's run) |
| `fbs-weekly-planner-week14-proof`, `-week14-backup`, `-tuesday`, `fbs-weekly-pipeline` | unchanged |

## Monitoring, alerts and results

Built and tested on `feature/alerts-results` and deployed on December 17, 2026
(see [Deployment record (alerts and results)](#deployment-record-alerts-and-results)).
Nothing in this section retrains a model, approves a forecast or starts a weekly
run. An alert means a person investigates.

### What runs when

| What | When | Stack (template) |
| --- | --- | --- |
| Alert topic `fbs-pipeline-alerts`, one email subscription | Always on once the address is confirmed | `fbs-pipeline-alerts` (`infra/cloud-alerts.yaml`) |
| Monitoring (`fbs-pipeline-monitoring`) | After every `fbs-weekly-pipeline` execution ends: SUCCEEDED, FAILED, TIMED_OUT or ABORTED (rule `fbs-monitoring-after-run`, parameter `RunEndRuleState`, default DISABLED) | monitoring (`infra/cloud-monitoring.yaml`) |
| Results (`fbs-results`) | Daily at 12:37 New York (08:00 through December 21), December 18, 2026 through January 26, 2027: 40 runs (schedule `fbs-results-daily`, parameter `ResultsScheduleState`, default DISABLED) | `fbs-results` (`infra/cloud-results.yaml`) |
| Six alarms | Weekly execution failures and timeouts; errors in the monitoring, review, planner and results functions | monitoring, planner, results |

The postseason weekly runs fire at 13:07 on Mondays and Thursdays. The 12:37
results job finishes before them: its 900-second timeout ends it by 12:52. This
matters because the ingestion function allows one invocation at a time. The last results firing, Tuesday, January 26
at 12:37, captures the January 25 championship's final score; its date is the
job's last date, and it reads every planner run through
`fbs-sched-2026-p01-20270125`. The results code has no fixed time of day: the
token date is the New York date of the firing, `as_of` is the claim's clock
time, and a same-day weekly run (13:07) is stored after `as_of`, so the next
day's run picks it up, as before.

The weekly worker's stack owns no alarm and needs no change, so this work does
not update it. Its runtime pin was first set outside CloudFormation (see
[First postseason run](#first-postseason-run-2026-12-17)) and is now in its
template; see [Model registry and pins](#model-registry-and-pins).

### Runtime pins

The monitoring, review and results functions are pinned in their templates:
`RuntimeManagementConfig` is `UpdateRuntimeOn: Manual` with the runtime version
`python:3.14.mainline.v118`
(`arn:aws:lambda:us-east-1::runtime:eaebdc1115476ede1dce9876df554dcaaae527c20c43bd19bfeaa754e9eafb4d`).
The model check compares the training claim's Python version (3.14.10), so these
functions must not move to a newer runtime. `bin/package_cloud_monitoring.py
--validate-only` and the tests refuse a template without the pin.

### Monitoring after each run

When a weekly execution ends, the rule invokes the existing monitoring function
once. The function:

1. runs the existing execution check: any FAILED, TIMED_OUT or ABORTED status,
   or any stage that returned `state: failed`, is a **critical** alert;
2. for a SUCCEEDED run, builds the existing monitoring report for that run's
   verified summary: data quality, distribution checks and the protected-model
   check. The report token is `monitor-<run token>`. It has no outcomes, so
   performance stays `pending`; the results job measures performance;
3. emails each **warning** or **critical** alert. Info alerts stay in the
   report. A failed report records a critical `monitoring_processing_failure`
   alert, which is also emailed.

Each alert record gets at most one email. A no-overwrite marker,
`monitoring/alerts/<alert id>/notice.json`, is written before sending, so a
duplicate event sends nothing new. If sending fails after the marker, the
function errors and the `fbs-monitoring-errors` alarm emails instead.

### Results job

Each daily run does the following, in order:

1. **Final scores.** Captures go through the existing ingestion function and
   capture contract. There is no second CFBD path. The job has its own tokens:

   | Window | CFBD request | Capture token | How often |
   | --- | --- | --- | --- |
   | Week 14 | 2026 regular, week 14 | `fbs-results-2026-w14-YYYYMMDD` | once; later days reuse the first completed capture |
   | Week 15 | 2026 regular, week 15 | `fbs-results-2026-w15-YYYYMMDD` | once, the same way |
   | Postseason | 2026 postseason, week 1 | `fbs-results-2026-p01-YYYYMMDD` | every day |

   A failed capture is never refetched. That day's window is
   `outcome_capture_pending`, a `results_capture_failed` warning is emailed, and
   the next day uses a new dated token.
2. **Forecasts.** The job reads only the planner's own run tokens:
   `fbs-sched-2026-w14`, `fbs-sched-2026-w15` and
   `fbs-sched-2026-p01-YYYYMMDD` for each date from December 12 through the
   run date, each also with `-r2`. It never lists the bucket or looks for a
   "latest" object. Demo runs are not included. Each run's summary must be
   withheld and complete, must match its token, week and season type, and must
   use the approved model. Its `predictions.csv` and `eligibility.json` must
   match the summary's hashes.
3. **Selection and join (the Week 13 rule).** Each game takes its **latest
   forecast stored before kickoff**. "Stored" is the S3 storage time of that
   run's `predictions.csv`. The forecast is scored only when the final record
   is completed, has the same season, week and sides, was observed after
   kickoff, has **exactly** the forecast's kickoff, and is not tied. Otherwise
   the game is unscored with one of these reasons: `no_final_record`,
   `not_final`, `matchup_mismatch`, `observed_before_kickoff`,
   `kickoff_mismatch`, `tied_score`, `ambiguous_simultaneous_forecasts`,
   `forecast_stored_after_kickoff` or `outcome_capture_pending`. Unscored games
   stay in the coverage denominator, except the last three, which have no
   usable forecast. Normalization quarantines a tied final, so a tie shows up
   as `no_final_record`.
4. **Metrics.** For Week 14, Week 15, the postseason and all three combined,
   the job reports forecasts, matched games, coverage (matched / forecasts),
   correct picks, accuracy, Brier score and log loss. It reports the same for
   the constant baseline, 0.5829535095715588, the training home-win rate in the
   approved model's `evaluation.json`. The job checks that value against the
   file. A home probability of at least 0.5 picks home.
5. **Performance alert.** This uses `monitor_contract.POLICY`, as the
   monitoring report does. A window, or the combined total, alerts when it has
   at least 30 matched games, at least 80% coverage, and a Brier score more
   than 0.05 or a log loss more than 0.10 worse than the holdout. The alert is
   `results_performance_change_<window>`, severity warning. While the
   condition holds, each day's results get their own alert and email.
6. **Publication.** The results object is written once and never overwritten
   (see the schema below). A claim fixes `as_of` before scoring, so a repeated
   invocation on the same day returns the same object. A manual run,
   `{"operation": "manual", "schema_version": 1, "label": "m1"}`, needs a label,
   so it never takes the scheduled day's token. Any failure records and emails a
   critical `results_processing_failure` alert.

### What an alert email means

There are two kinds of email.

- **Alarm emails** come from CloudWatch, with subjects like
  `ALARM: "fbs-results-errors" ...` and, once the metric recovers, `OK: ...`.
  An alarm means a function errored or timed out, or a weekly execution failed
  or timed out.
- **Pipeline alert emails** have the subject
  `[fbs-pipeline] <severity>: <alert type>`. The body gives the run token, the
  alert type, the severity, the alert record ID, what to check first, and this
  section of the runbook. Emails never contain bucket names, prefixes, account
  IDs, ARNs or addresses. The sender refuses to send any text that looks like
  one.

| Alert type | Severity | Meaning |
| --- | --- | --- |
| `orchestration_failure`, `application_failure` | critical | The weekly run failed, timed out or was stopped, or a stage returned a failure |
| `monitoring_processing_failure` | critical | Monitoring could not verify the run |
| `invalid_features`, `invalid_probabilities` | critical | Scored rows had invalid values |
| `quarantine_rate`, `exclusion_rate`, `missing_history_rate`, `stale_observation` | warning | A data-quality rate passed its policy limit |
| `distribution_change_<feature>` | warning | A feature distribution moved away from training (not proof that the model is wrong) |
| `results_performance_change_<window>` | warning | Results are worse than the holdout by more than the policy limit |
| `results_capture_failed` | warning | A final-score capture failed or returned no games; the next day uses a new token |
| `results_processing_failure` | critical | The results job stopped at the named stage |

### How a person reviews an alert

1. Read the email and note the run token and the alert record ID.
2. Open the private alert record, `monitoring/alerts/<alert id>/alert.json`,
   and the evidence it names: the monitoring report, the execution history or
   the results object.
3. Investigate what the email says to check. Do not restart a capture, rerun a
   token or retrain anything to make an alert go away.
4. Record the review with the existing `fbs-monitoring-review` function. The
   transitions are acknowledged → investigating → closed, each with a reason and
   the evidence hashes:

   ```json
   {"operation": "review", "schema_version": 1, "transition_token": "review-<alert>-01",
    "alert_id": "<alert id>", "alert_sha256": "<alert.json sha256>",
    "previous_sequence": 0, "previous_sha256": null, "action": "acknowledged",
    "reviewer": "<approved reviewer>", "timestamp": "<UTC time>",
    "reason": "investigation_requested", "evidence_hashes": ["<sha256>"], "simulation": false}
   ```

5. A real problem is fixed by a separate, reviewed change. No review action
   retrains a model or approves a forecast.

### Confirming the email subscription

When the alerts stack is created, AWS emails the address an "AWS Notification -
Subscription Confirmation" message. Nothing is delivered until someone opens it
and follows **Confirm subscription**. Check the state without printing the
address:

```bash
aws sns list-subscriptions-by-topic --topic-arn <alert topic ARN> \
  --query 'Subscriptions[].SubscriptionArn' --output text
```

The value reads `PendingConfirmation` until the subscription is confirmed. To
test delivery afterwards, force one alarm and let it recover:

```bash
aws cloudwatch set-alarm-state --alarm-name fbs-results-errors \
  --state-value ALARM --state-reason "Delivery test"
```

One ALARM email arrives, and an OK email follows at the next one-minute
evaluation.

### Results object schema (version 1)

Each run writes two objects under `<prefix>/results/2026/<results token>/`.
The results token is `fbs-results-2026-YYYYMMDD` (New York date), or
`fbs-results-2026-YYYYMMDD-<label>` for a manual run.

- `results.json`: the results document below.
- `complete.json`: `schema_version`, `state` (`completed`), `results_token`,
  `as_of`, `results_sha256`, `artifact_sha256` (results key to SHA-256),
  `alert_count`, `operational_forecast_approved` (false) and the dataset status
  flags. It is written last.

A reader, such as the Phase 3 public API, takes the newest results token whose
`complete.json` exists. It accepts `results.json` only if its SHA-256 equals
`results_sha256`. Neither object is ever overwritten.

**`results.json` top-level fields**

| Field | Type | Meaning |
| --- | --- | --- |
| `schema_version` | integer | `1` |
| `results_token` | string | This run's token |
| `season` | integer | `2026` |
| `as_of` | UTC time | Observation time fixed by the run's claim; every final record was observed at or before it |
| `model_reference` | object | `model_id`, `training_token_sha256`, `training_receipt_sha256` of the approved model |
| `holdout` | object | The approved model's 2025 holdout `brier_score` and `log_loss` |
| `baseline_home_probability` | number | `0.5829535095715588` |
| `policy` | object | `monitor_contract.POLICY` as applied |
| `windows` | object | `week14`, `week15`, `postseason`: a window summary each (below) |
| `cumulative` | object | The same summary over all three windows, without `outcome_source` |
| `games` | array | One row per scored game (below), ordered by kickoff |
| `unscored` | array | `game_id`, `window`, `kickoff`, `forecast_run_token`, `reason` |
| `excluded` | array | Games a run rejected and never forecast: `game_id`, `window`, `kickoff`, `run_token`, `reasons` |
| `forecast_runs` | array | `run_token`, `window`, `summary_sha256`, `predictions_sha256`, `predictions_stored_at`, `forecast_cutoff`, `forecasts` |
| `issues` | array | Performance issues found (`code`, `severity`, `count`, `brier_increase`, `log_loss_increase`) |
| `alert_references` | array | `alert_id`, `sha256`, `code`, `severity` of each alert recorded |
| `operational_forecast_approved` | boolean | Always false |
| `retraining_authorized` | boolean | Always false |
| `limitations` | array of strings | Caveats to show with the numbers |

The dataset status flags (`dataset_mode` and the three approval flags) are also
present, unchanged.

**Window summary:** `forecasts`, `matched`, `coverage` (null when there are no
forecasts), `final_records_without_forecast`, `outcome_source`, and `model` and
`baseline`. Each of `model` and `baseline` is null until a game is matched, then
holds `correct_picks`, `accuracy`, `brier_score` and `log_loss`.
`outcome_source` has `capture_token` and `state` (`completed`, `pending` or
`failed`). When completed, it also has `capture_token_sha256`,
`capture_receipt_sha256`, `raw_sha256`, `manifest_sha256`, `retrieved_at` and
the normalization `counts`.

**Game row:** `game_id`, `window`, `matchup` (`away_team`, `home_team`,
`away_id`, `home_id`), `kickoff`, `home_win_probability`, `forecast_run_token`,
`forecast_stored_at`, `final_score` (`away`, `home`), `home_won`, `picked_home`,
`correct`, `brier_contribution` (squared error of this forecast),
`baseline_brier_contribution` and `observed_at`.

### Week 13 check of the new code (offline)

The new selection, join and metrics code was rerun on the private Week 13
evidence (the frozen ledgers and the November 30 outcomes). It reproduces the
[Week 13 results](week13-results.md): group A 37 of 52, Brier 0.2054, log loss
0.5973; group B 41 of 62, Brier 0.2182, log loss 0.6229; the baseline on group B
0.2489 and 0.6909; and game 401858536 unscored for `kickoff_mismatch`. Group B
rebuilt from the three raw ledgers with the latest-before-kickoff rule gives the
same numbers. The later forecasts carry the same probabilities, because features
use only 2025 team summaries.

### Deployment record (alerts and results)

Deployed from `ade5314` on December 17, 2026 (evening ET; times below are UTC on
December 18 unless marked ET), running as `hampton-admin`. Redacted evidence
(`<email>`, `<bucket>`, `<prefix>`, `<account>`) is in ignored
`data/processed/alerts-results-deploy/`. The weekly stack, the weekly worker, the
planner stack and its schedules, and the ingestion stack were not changed.

**Stacks.**

| Stack | Action | Status |
| --- | --- | --- |
| `fbs-pipeline-alerts` | created 00:37; topic `fbs-pipeline-alerts`, one email subscription, topic policy | CREATE_COMPLETE; subscription confirmed (1 confirmed, 0 pending) |
| `fbs-cloud-monitoring` | updated 01:18 by change set: new `CodeKey`, `AlertTopicArn`, `RunEndRuleState`; every other parameter kept | UPDATE_COMPLETE |
| `fbs-results` | created with `ResultsScheduleState=DISABLED`, then enabled after the manual run | CREATE_COMPLETE, then UPDATE_COMPLETE |

The monitoring change set added `RunEndRule` and `RunEndPermission`, modified
both functions, `MonitorRole` and the four alarms (no replacements), and removed
`FailureRule` (`fbs-monitoring-workflow-failures`) and `FailurePermission`. That
rule had been created DISABLED and never fired; `RunEndRule` replaces it.
Hampton approved the removal before the change set ran.

**Code and runtime pins.** One ZIP serves both stacks.

| Item | Value |
| --- | --- |
| ZIP SHA-256 | `859da157ba603cb73acedf492c9a36d57c514c289b944acaffe65e7752cf6adb` (79,061,304 bytes) |
| Code key | `<prefix>/cloud-artifacts/cloud-monitoring/859da157….zip` (previous: `d502b32b….zip`) |
| Lambda `CodeSha256` | `hZ2hV7pgPLc6zt9JLJo21XxRTCiblErK/+Zed1LPats=` on `fbs-pipeline-monitoring`, `fbs-monitoring-review` and `fbs-results` (matches the ZIP) |
| Runtime management | `Manual`, `python:3.14.mainline.v118` (`…eaebdc1115476ede…`) on all three functions, set by the templates |

**Alarms.** `fbs-weekly-execution-failures`, `fbs-weekly-execution-timeouts`,
`fbs-monitoring-errors`, `fbs-monitoring-review-errors` and `fbs-results-errors`
send ALARM and OK to the topic, actions enabled. `fbs-weekly-planner-errors`
still has actions disabled and no topic: the planner stack update waits until
after the Monday, December 21 run.

**Monitoring check.** One manual invoke of `fbs-pipeline-monitoring` with a Step
Functions status-change event (SUCCEEDED) for `fbs-sched-2026-p01-20261217`:

| Item | Value |
| --- | --- |
| Result | `completed`, pipeline `SUCCEEDED`, report `completed` |
| Report SHA-256 | `0e0fc208d3bbedc1b95aa8ec242383af8860cbdae9a42e5f1a326bd483f70b9e` |
| Alerts emailed | `distribution_change_prior_win_pct_diff` (warning), `distribution_change_home_field` (warning); both `sent` |
| Runtime | INIT_START `python:3.14.mainline.v118` |

Both warnings are expected for bowl games, which are mostly at neutral sites and
pair teams with similar records, so these features move away from the regular
season training data. They are not evidence that the model is wrong.

**Manual results run.** One invoke of `fbs-results` with
`{"operation":"manual","schema_version":1,"label":"verify1"}`:
token `fbs-results-2026-20261217-verify1`, `as_of` 2026-12-18T01:26:50Z,
`completed`, 0 alerts. `results.json` SHA-256
`b545053b2ec068047d99fd2b72672988f555ef277ea14b6ea97cc968dc758fd8` equals
`complete.json`'s `results_sha256` and `artifact_sha256`; `complete.json` SHA-256
`3d60d7a0dd30fcda9aa0923ade155269375a4a859066b9ff4d555fc1866cc782`. Captures:
`fbs-results-2026-w14-20261217-verify1` (10 records),
`-w15-20261217-verify1` (1) and `-p01-20261217-verify1` (40), all completed.

| Window | Forecasts | Matched | Coverage | Correct | Brier | Log loss | Baseline Brier | Baseline log loss | Unscored |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Week 14 | 9 | 8 | 0.889 | 3 | 0.2943 | 0.7832 | 0.2361 | 0.6652 | `matchup_mismatch` 1 |
| Week 15 | 1 | 1 | 1.000 | 0 | 0.2617 | 0.7166 | 0.1739 | 0.5396 | none |
| Postseason | 36 | 0 | 0.000 | – | – | – | – | – | `not_final` 36 |
| Cumulative | 46 | 9 | 0.196 | 3 | 0.2907 | 0.7758 | 0.2292 | 0.6513 | `matchup_mismatch` 1, `not_final` 36 |

Nine matched games are well under the 30 that the performance alert needs, so no
alert was raised. The holdout is Brier 0.2106, log loss 0.6096. Nine games are
far too few to compare the model with the baseline.

| Week | Game (away at home) | Home win probability | Final (away–home) | Correct |
| --- | --- | --- | --- | --- |
| 14 | Jacksonville State at Liberty | 0.5520 | 20–17 | no |
| 14 | Louisiana Tech at Georgia Southern | 0.4033 | 17–41 | no |
| 14 | Texas Tech at Utah | 0.3734 | 33–34 | no |
| 14 | San Diego State at Boise State | 0.5414 | 17–28 | yes |
| 14 | Wake Forest at Miami | 0.6784 | 34–31 | no |
| 14 | Toledo at Buffalo | 0.2748 | 17–16 | yes |
| 14 | Texas at Georgia | 0.5611 | 17–34 | yes |
| 14 | North Texas at UTSA | 0.3977 | 38–39 | no |
| 15 | Navy at Army | 0.4884 | 24–27 | no |

Game 401869534, Indiana vs UCLA (the Big Ten championship at a neutral site), is
unscored for `matchup_mismatch`. The forecast-time record listed UCLA at home
(home win probability 0.1028, so the pick was Indiana); the final record lists
Indiana at home, winning 31–21. The exact-identity join leaves it unscored, as
designed. One Week 14 final, New Mexico vs North Dakota State, has no forecast:
the run excluded it for `missing_away_history`. Hampton accepted 8 of 9 Week 14
games scored as a pass.

**Triggers and schedules.**

| Item | State |
| --- | --- |
| Rule `fbs-monitoring-after-run` | **ENABLED** (parameter-only update; target `fbs-pipeline-monitoring`) |
| Schedule `fbs-results-daily` | **ENABLED** (parameter-only update); `cron(0 8 * * ? *)` America/New_York, December 18, 2026 through January 26, 2027; first firing Fri Dec 18, 2026 08:00 ET (moved to 12:37 ET on December 21) |
| Planner schedules | unchanged (`fbs-weekly-planner-postseason-monthu` ENABLED, next Mon Dec 21 09:00 ET; moved to 13:07 ET on December 21) |

**Email delivery.** The alarm test forced `fbs-results-errors` to ALARM at
20:34:40 ET with a test reason; it returned to OK at 20:35:22 ET. Hampton
confirmed that both the ALARM and the OK emails arrived. The new alarm also sent
one OK email when it was created (20:25 ET).

**Next change.** The planner alarm (wiring `fbs-weekly-planner-errors` to the
topic) and the weekly worker's runtime pin (still set outside CloudFormation)
move into templates in the next change, together with the Model Registry and the
registered model pin. See
[Model registry and pins](#model-registry-and-pins).

## Model registry and pins

Built offline on `feature/model-registry` (December 17–18, 2026; redacted evidence
in ignored `data/processed/phase2b2-offline/`) and deployed on December 21, 2026
(see [Deployment record (registry and pins)](#deployment-record-registry-and-pins)).

| Piece | State |
| --- | --- |
| Model Registry stack `infra/cloud-model-registry.yaml` (group `fbs-win-probability`, one version of model `13af20a7…`) | Deployed; version 1 `Approved` |
| Planner model pin (registry lookup at plan time, fail closed) | Deployed |
| Worker pin check (entry point `src.pipeline.registered_weekly.handler`) | Deployed |
| Weekly worker runtime pin in `infra/cloud-weekly.yaml` | Deployed |
| Retire the Week 14/15 schedules from `infra/cloud-weekly-planner.yaml` | Deployed |
| Review closing reason `expected_change` | Deployed |
| Skip emails for reviewed repeat warnings (`ReviewedWarnings`) | Deployed; set to the December 17 drift review |
| Human review of the December 17 drift warnings | Recorded December 21 (19:11 ET) |

### SageMaker job versus the approved model

The November 22 job `fbs-final-training-20261121` (archive SHA-256
`05b53455…`) and the approved model `13af20a7…`, as the weekly worker loads it,
were both loaded under Python 3.14.10 with the trusted loaders and scored on the
same rows.

| Check | Result |
| --- | --- |
| SageMaker model ID equals `13af20a7…` | **No.** The pipeline's model ID hashes a Lambda training request (training token, dataset, preparation selection and receipt) with the training implementation. The SageMaker job has no such request; its identity is the separate `managed_model_id` scheme. |
| 2025 holdout (740 rows) | max absolute difference 2.22e-16; **115 rows differ** |
| First postseason run (36 rows) | max absolute difference 1.11e-16; **10 rows differ** |
| Rows differing at 4 decimals | 0 of 776 |
| Fitted parameters | scaler means and scales, intercept and iteration count identical; the three logistic coefficients differ by at most 1.1e-16 (the last bit) |
| Holdout Brier / log loss / accuracy | identical to every digit (0.21061287148858282 / 0.6096025525960278 / 0.6648648648648648) |
| Verdict | **FAIL** under the exact-equality rule (evidence `task1-equality.json`, SHA-256 `8f4d0c77…`) |

The two fits ran on different machines, and their floating-point arithmetic
differs in the last bit, so the `model.joblib` files differ. **Decision
(Hampton, December 17):** register the approved model exactly as the worker
loads it. The SageMaker job is recorded only as evidence: the model was
independently reproduced by a SageMaker training job.

### Model Registry stack

`infra/cloud-model-registry.yaml` holds one `AWS::SageMaker::ModelPackageGroup`
(`fbs-win-probability`) and one `AWS::SageMaker::ModelPackage` version. Both are
`Retain` on delete and on replacement. There is no endpoint, no SageMaker model,
no job and no compute.

- **Artifact.** The seven files that `cloud_modeling.trusted_model` publishes
  into the worker's model directory (`model_contract.MODEL_FILES[:7]`), each
  checked against the SHA-256 in training receipt `eb744f91…`. `ModelDataUrl`
  must name one `.tar.gz`, so `bin/package_model_registry.py` wraps those exact
  bytes deterministically: sorted names at the archive root, mtime fixed at
  2026-11-21T00:00:00Z, owner 0/0 with empty names, mode 0644, ustar format, and
  gzip with mtime 0 and no file name. The archive SHA-256 is
  `a7f33d66b474c1d07e9e3c50eb0b1729b015f00e2f46f02c6e69b86b0b4a4eac` (the same
  under Python 3.14.2 and 3.14.10). The inner `model.joblib` SHA-256 is
  `61089670844143a8fe999ad662cd343482b8c4f793f425a73155b73aa73b2882`. The
  packager refuses any other file set, any other bytes, or an archive with any
  other hash.
- **Archive location.** `s3://<bucket>/<prefix>/model-registry/fbs-win-probability/13af20a7…/model.tar.gz`,
  taken from the stack parameters `ProjectBucket` and `ProjectPrefix`. Uploading
  it is a deploy step.
- **Container.** CloudFormation requires an image whenever a version has an
  `InferenceSpecification`, and a version needs one to point at its artifact.
  It reuses the `fbs-final-training` ECR image by digest (`sha256:52832ca6…`),
  with the account taken from `${AWS::AccountId}`. Content types are `text/csv`.
  This only describes the version; nothing is ever hosted from it.
- **Metadata** (`CustomerMetadataProperties`, 18 keys):

  | Key | Value |
  | --- | --- |
  | `model_id` | `13af20a74852d68281c9c904162c494ca1f96f2f444f43ad01192a0b19eb9439` |
  | `model_artifact_file` | `model.joblib` |
  | `model_artifact_sha256` | `61089670…2882` |
  | `model_archive_sha256` | `a7f33d66…4eac` |
  | `bundle_manifest_sha256` | `c3263d69…5656` (SHA-256 of the seven file hashes) |
  | `bundle_file_count` | `7` |
  | `artifact_source` | `weekly worker model bundle exactly as loaded` |
  | `dataset_id` | `f2f5554015ec973e2d027607d6c30c1b28241eede91842dab60932b5a15c843c` |
  | `holdout_rows` | `740` |
  | `holdout_brier_score` / `holdout_log_loss` / `holdout_accuracy` | `0.21061287148858282` / `0.6096025525960278` / `0.6648648648648648` |
  | `reproduction` | `independently reproduced by a SageMaker training job` |
  | `reproduction_training_job` | `fbs-final-training-20261121` |
  | `reproduction_max_abs_difference` | `2.220446049250313e-16` |
  | `reproduction_predictions` | `776` |
  | `reproduction_rows_differing_at_4_decimals` | `0` |
  | `reproduction_evidence_sha256` | `8f4d0c7741fc3e6af7734725847beddf388ca6b1bab02e467e6700cd11083d8e` |

- **Approval.** `ModelApprovalStatus` is a literal in the template, not a
  parameter and not a CLI step. Approving is one commit that changes
  `PendingManualApproval` to `Approved`, deployed in a change set that Hampton
  reviews (a `Modify`, no interruption). Git therefore records who approved and
  when. Every later update deploys the committed value, so it cannot quietly
  return to pending. A parameter would need its value passed or kept on every
  update and lives outside git. A CLI `update-model-package` would leave the
  template saying pending, so the next stack update would silently reset it.
- **Cost.** Expected $0. The stack creates only registry metadata. The AWS
  pricing pages list no Model Registry charge, but they don't say it is free
  either, so confirm on the next bill. The archive adds about 42 KB of S3
  storage.

### Planner model pin

At plan time, after every input check and before StartExecution,
`weekly_planner.registered_model` calls `ListModelPackages` (group
`fbs-win-probability`, `Approved`, `Versioned`) and then `DescribeModelPackage`
on the single result. It requires exactly one Approved version. That version
must be `Completed`, in this group, with a matching version number. Its metadata
must carry `model_id` and `model_artifact_sha256` as lowercase SHA-256 hex, and
`model_id` must equal the pinned `model_reference.model_id`. The request then
gains:

```json
"registered_model": {"model_package_group": "fbs-win-probability", "model_package_version": 1,
  "model_package_arn": "arn:aws:sagemaker:us-east-1:<account>:model-package/fbs-win-probability/1",
  "model_id": "13af20a7…", "model_artifact_sha256": "61089670…"}
```

**Fail closed.** A lookup error, zero or more than one Approved version, an
incomplete version, or missing or malformed metadata raises. No execution
starts, and `fbs-weekly-planner-errors` emails. There is no fallback. The planner
log line adds `model_package_version`. Without the pin, the request bytes are
identical to before (`planner.plan`, tested against the 27dd6c3 hashes).

**IAM.** The planner role gains `sagemaker:DescribeModelPackage` on
`model-package/fbs-win-probability/*` and `sagemaker:ListModelPackages` on
`*`. The Service Authorization Reference gives `ListModelPackages` no
resource-level scope, so the planner filters to this group by name.

### Worker pin check

The worker's handler becomes `src.pipeline.registered_weekly.handler`, which
then calls the unchanged `cloud_weekly.handler`:

1. Refuse a request without a well-formed `registered_model`.
2. Validate the rest with the unchanged `weekly_contract.validate`, and require
   the approved deployment's `model_reference`.
3. Read the training receipt the worker will load (its SHA-256 must equal
   `training_receipt_sha256`). Refuse unless the receipt's `model_id` equals the
   pinned `model_id` and its `model.joblib` hash equals the pinned
   `model_artifact_sha256`. `trusted_model` already refuses any `model.joblib`
   whose bytes differ from that receipt, so the bytes loaded are the pinned bytes.
4. Write the pin once to `weekly/runs/<run token SHA-256>/registered_model.json`.
   A later poll reuses it, and a different pin for the same token is refused.
5. Remove the pin and call `cloud_weekly.handler`. The pin is also returned in the
   execution output.

**Why not in `weekly_contract.py` and `cloud_weekly.py`.** The weekly run ID is
the SHA-256 of the request and `weekly_contract.implementation_hash()`, which
hashes those two files. Monitoring and results recompute that ID for every stored
run (`cloud_monitoring.inputs`). Editing either file, or adding a field to the
request they see, would make every existing run fail that check. Both files and
the run summary are unchanged. The new module is not in any identity hash and
not in the shared `SOURCE_FILES`; only the worker ZIP adds it (`WORKER_FILES`).
The worker role needs no change: it already reads that receipt, lists
`weekly/runs/*` and writes there with `If-None-Match`.

### Weekly worker runtime pin

`infra/cloud-weekly.yaml` now sets `UpdateRuntimeOn: Manual` with the same
`RuntimeVersionArn` as `infra/cloud-monitoring.yaml` (copied from that file):
`python:3.14.mainline.v118`. A read-only check on December 18 showed the deployed
worker already Manual on that version, x86_64, so the runtime does not change.
`bin/package_cloud_weekly.py` now refuses a template without the pin or with any
other handler, and the monitoring packager reuses the same constant.

### Retired schedules

`Week14ProofSchedule`, `Week14BackupSchedule` and `TuesdaySchedule` are removed
from the planner template. No parameter was used only by them. Read-only checks on
December 18:

| Schedule | State | Why it can never fire again |
| --- | --- | --- |
| `fbs-weekly-planner-week14-proof` | ENABLED | `at(2026-11-30T12:00:00)`; fired November 30 (`fbs-sched-2026-w14`, SUCCEEDED) |
| `fbs-weekly-planner-week14-backup` | DISABLED | `at(2026-11-30T15:00:00)`; never fired |
| `fbs-weekly-planner-tuesday` | ENABLED | ended 2026-12-09T05:00Z; fired December 8 (planner log `started`, `fbs-sched-2026-w15`) |

Nothing else in the repository or the other templates references them. The
planner code still accepts their firings (its Week 14/15 table is unchanged).
Both postseason schedules and `PlannerErrorsAlarm` are unchanged.

### Reviewed repeat warnings

A warning that a person has reviewed and accepted is still recorded and listed in
the monitoring report, but it is not emailed again while the review is in force.

- **Closing reason `expected_change`.** New in the review contract
  (`monitor_contract.validate_review` and `cloud_review`): a genuine change,
  explained, needing no action. Only this reason suppresses. `false_positive`,
  `expected_withholding`, `confirmed_issue` and `followup_needed` do not.
  `monitor_contract.py` and `cloud_review.py` are not fingerprinted and are in no
  model, weekly, preparation or bridge identity. They, like `cloud_monitoring.py`,
  are in `monitor_contract.implementation_hash()`, so new monitoring receipts
  carry a new implementation hash (as they already do from the suppression
  change).
- **Parameter.** `ReviewedWarnings` on the monitoring stack (environment variable
  `REVIEWED_WARNINGS`, default `[]`). It holds a JSON list of
  `{"note": {...}, "closing_reviews": [{"alert_id", "sequence", "sha256"}]}`.
  The **review ID** is the SHA-256 of the canonical note.
- **Note fields.** `schema_version` (1), `kind` (`reviewed_warning_note`),
  `covered_codes`, `maximum_severity` (`warning`), `source_report_sha256`,
  `alert_ids`, `observed`, `explanation`, `decision`, `investigate_if`,
  `expires_at` (UTC).
- **What counts as approved.** For every covered code, a review record with
  exactly that SHA-256 must exist under the alert, written by
  `fbs-monitoring-review`, with action `closed`, reason `expected_change`,
  `simulation: false`, and the review ID among its `evidence_hashes`. Its alert
  must be a genuine (not simulated) **warning** of that code. Coverage ends
  when the run's `as_of` reaches `expires_at`.
- **What is suppressed.** Only `distribution_change_<feature>` warnings, at or
  below the note's severity. The report's alert entry gets
  `"notice": "suppressed"` and `"review_id"`, and the report adds
  `reviewed_warnings` (each note's review ID, codes, expiry and state:
  `active`, `expired`, or `invalid` with a reason). The alert record itself is
  unchanged.
- **What always emails.** Any code not covered; a covered code at a higher
  severity; performance alerts (`performance_change_*`,
  `results_performance_change_*`); quality alerts and failures; execution
  failures (`orchestration_failure`, `application_failure`);
  `monitoring_processing_failure`; and every results-job alert. A note that
  does not verify (bad hash, edited text, wrong code, wrong reason, not closed,
  simulated, expired or malformed) covers nothing, so its warnings are emailed.
- **Turning it off.** Set `ReviewedWarnings` back to `[]` with a parameter-only
  update. Review records are append-only and stay.

### Drift review draft (recorded December 21)

The draft is in ignored `data/processed/phase2b2-offline/drift-review-draft.json`:
the note, six review transitions (acknowledged → investigating → closed with
`expected_change` for each of the two December 17 alerts) and the parameter value.
Its review ID is
`54742859168b6d1f1304512a47f9b33a80f5f3228951ba27778abe947162b235`. Editing any
word of the note changes the review ID. `expires_at` is
2027-01-26T05:00:00Z, midnight ET (approved). The explanation ends: "Both shifts
come from how the postseason is scheduled, not from a data error. They do not by
themselves show a change in model accuracy; the performance check covers that
once at least 30 postseason games are scored."

An offline dry run put the six transitions through the real review function
against copies of the two alert records (read once from S3, hashes checked). The
resulting 1,824-byte parameter covered both codes on December 21 and January 25
and expired at 2027-01-26T05:00Z. The same chain closed as `false_positive`
covered nothing.

### Deploy plan

The plan as written before the deploy. It ran on Monday, December 21 instead; see
[Deployment record (registry and pins)](#deployment-record-registry-and-pins).

**When.** Only after Hampton has verified the Monday, December 21 run, inside one
window with no scheduled firing: **Tuesday, December 22**, after the 08:00
results run finishes and before the Thursday, December 24 13:07 weekly run (the
results job still runs at 08:00 until the Wednesday change, so stay clear of
08:00–08:15 on Tuesday).
Run everything as `hampton-admin`. Every stack change is a change set that
Hampton reviews before it executes. Leave every existing parameter at its
previous value unless a step names it. Steps 4 to 6 must finish in the same
window: from step 4 until step 6, the worker requires a pin that the old
planner does not send, so any firing in between would fail visibly.

0. **Preflight (read-only).** Caller is `user/hampton-admin`. No
   `fbs-weekly-pipeline` execution is running. Save before-images of the four
   stacks' parameters and templates, the worker's runtime management config,
   handler and `CodeSha256`, the planner's `CodeSha256`, all five planner
   schedules and the planner alarm. Full test suite passes. The bridge check
   passes under Python 3.14.10.
1. **Registry archive upload.** Build it with
   `bin/package_model_registry.py --model-dir <the seven files, fetched read-only through trusted_model> --output-dir <new ignored dir>`.
   It must print archive SHA-256 `a7f33d66…`. Upload once with
   `--if-none-match '*'` and the SHA-256 checksum to
   `<prefix>/model-registry/fbs-win-probability/13af20a7…/model.tar.gz`, then
   read it back and compare hashes. This goes before the stack because the
   version points at the object, and the CreateModelPackage documentation
   doesn't say whether SageMaker checks the object at creation.
2. **Model Registry stack (`fbs-model-registry`), created from the branch
   template** with `ProjectBucket` and `ProjectPrefix`. Expected change set:
   `Add` of `ModelGroup` and `ModelVersion`, nothing else. Read back:
   `describe-model-package` shows version 1, `PendingManualApproval`,
   `Completed`, the 18 metadata values and the archive URL. Nothing is
   Approved yet, so a planner running the new code would refuse.
3. **Hampton's approval.** Hampton commits `ModelApprovalStatus: Approved`.
   Expected change set: one `Modify` of `ModelVersion` (`ModelApprovalStatus`),
   no replacement. Read back: `list-model-packages --model-package-group-name fbs-win-probability --model-approval-status Approved --model-package-type Versioned`
   lists exactly one version. Then run `weekly_planner.registered_model`
   locally with a read-only SageMaker client and the pinned model ID. It must
   return version 1, model `13af20a7…` and artifact `61089670…`. This is the
   planner's lookup without starting an execution.
4. **Planner IAM (`fbs-weekly-planner`, template only; code key unchanged).**
   New parameter `AlertTopicArn` = the `fbs-pipeline-alerts` topic ARN.
   Expected change set:
   - `Modify` of `PlannerRole` (the two read-only registry actions).
   - **Three deletions for Hampton's approval:** `Week14ProofSchedule`,
     `Week14BackupSchedule` and `TuesdaySchedule`.
   - `Modify` of `PlannerErrorsAlarm` (actions to the topic, in the template
     since `ade5314`).
   - `Modify` of `PostseasonRecurringSchedule`: `ScheduleExpression`
     `cron(0 9 ? * MON,THU *)` to `cron(7 13 ? * MON,THU *)` and its
     description, and `StartDate` removed, no replacement. Time zone, EndDate,
     state, target and input are unchanged. Execute it only after Monday's
     13:07 time has passed (that day's 09:00 run used the `20261221` token).
   - The description changes.
   - Nothing else: the function and `PostseasonFirstSchedule` must not appear.

   Read back: the role policy; `-monthu` ENABLED with
   `cron(7 13 ? * MON,THU *)` America/New_York, no StartDate, EndDate
   `2027-01-26T05:00:00.000Z`, next firing
   Thursday, December 24 13:07; `-first` unchanged; the three old
   schedules gone, and the alarm sending ALARM and OK to the topic and reading
   `OK`. The old planner code ignores the new permissions.
5. **Worker (`fbs-weekly-pipeline`).** Build a new ZIP with
   `bin/package_cloud_weekly.py --output-dir <new ignored dir> --dependencies-dir <the reviewed dependency dir of the deployed ZIP>`.
   It now includes `src/pipeline/registered_weekly.py`. Upload it under
   `<prefix>/cloud-artifacts/cloud-weekly/<sha256>.zip` and change `CodeKey`.
   Expected change set: one `Modify` of `Weekly` (code, `Handler`,
   `RuntimeManagementConfig`), no replacement, and no role or state machine
   change. Read back: handler `src.pipeline.registered_weekly.handler`, runtime
   Manual on v118, `CodeSha256` equals the ZIP, environment and role unchanged.
6. **Planner code.** Build with
   `bin/package_cloud_weekly_planner.py --output-dir <new ignored dir>`, upload,
   and change `CodeKey` only. Expected change set: one `Modify` of `Planner`
   (code). Read back: `CodeSha256` equals the ZIP.
7. **Monitoring (`fbs-cloud-monitoring`).** Build a new ZIP with
   `bin/package_cloud_monitoring.py --output-dir <new ignored dir>`, upload it
   to `<prefix>/cloud-artifacts/cloud-monitoring/<sha256>.zip`, and change
   `CodeKey` only. `ReviewedWarnings` takes its default, `[]`. Expected change
   set: `Modify` of `Monitor` (code and the new environment variable) and of
   `Review` (code key), no replacements. The `fbs-results` stack is not
   updated; it keeps the `859da157…` ZIP. Read back: both functions'
   `CodeSha256` match the ZIP, runtime Manual on v118, `REVIEWED_WARNINGS` is
   `[]`.
8. **Record the drift review** (wording approved). Invoke
   `fbs-monitoring-review` six times in the draft's order, with real UTC
   timestamps and each previous review's returned SHA-256. The closing step's
   reason is `expected_change`, which only the step 7 code accepts. Save every
   response.
9. **Turn on suppression.** A parameter-only monitoring change set that sets
   `ReviewedWarnings` to the draft's value, with the two closing reviews'
   SHA-256 values filled in. Expected change set: `Modify` of `Monitor`
   (environment only). Hampton reviews it.

**Verification.** The planner has no mode that skips StartExecution. Step 3's
local `registered_model` call checks the registry lookup without one. After that,
verify with the read-backs above and then the **Thursday, December 24 13:07**
scheduled run (token `fbs-sched-2026-p01-20261224`, cutoff 13:52 ET,
2026-12-24T18:52:00Z):
- The planner log reads `started` with `model_package_version` 1.
- `weekly/runs/<token SHA-256>/registered_model.json` holds the pin.
- The execution SUCCEEDED, with the pin in its output.
- The worker's INIT_START shows v118.
- The after-run monitoring report verifies the run (the run ID is unchanged by
  design) and lists the two distribution warnings with `"notice": "suppressed"`
  and review ID `54742859…` (after step 9). No email arrives for them.
- Any other alert is emailed, and the 12:37 results job still completes
  before the 13:07 weekly run.

**Rollback.**

- Registry: to stop all runs, commit `ModelApprovalStatus` back to
  `PendingManualApproval` and deploy it. The planner then refuses every
  firing, and the alarm emails. Never delete the stack or the archive; both are
  retained and audit the approval.
- Worker and planner code go back together. Change the worker's `CodeKey`
  back to the deployed ZIP and its `Handler` to `src.pipeline.cloud_weekly.handler`,
  and change the planner's `CodeKey` back to the `1f712589…` ZIP. The old
  worker refuses a request with `registered_model`, and the new worker refuses
  one without it, so neither may run with the other's planner. Keep the
  runtime pin; do not move the worker to a newer runtime, because the model
  check compares Python 3.14.10.
- Planner template: to undo the alarm wiring, update with `ActionsEnabled: false`
  and no actions. The registry permissions are read-only and can stay. Do not
  recreate the three old schedules: they can never fire again, and Step
  Functions refuses a reused run token anyway. The Monday/Thursday time goes
  back only by a reviewed template change to `cron(0 9 ? * MON,THU *)`.
- Monitoring: set `ReviewedWarnings` to `[]` (parameter-only), which stops
  suppression at the next run. To return to the deployed code, change
  `CodeKey` back to the `859da157…` ZIP. Its handler ignores
  `REVIEWED_WARNINGS`, and its review function refuses new `expected_change`
  closings.
- Review records are append-only and cannot be removed. They grant nothing by
  themselves; only the parameter turns suppression on.

**Manual weekly runs.** After step 6, a manual `start-execution` request must
carry the same `registered_model` object the planner adds, read from
`describe-model-package` for the one Approved version:
`model_package_group`, `model_package_version`, `model_package_arn`, and
`model_id` and `model_artifact_sha256` from its metadata. The rest of the
request is unchanged. Without the pin, the worker refuses at stage
`registered_model` before any stage starts. `src/pipeline/demo_run.py` (the
notebook demo) builds requests without the pin, so it cannot start a new run
until it adds one. That change is not on this branch.

### Results schedule change (planned for December 23, deployed December 21)

A separate, template-only update of the `fbs-results` stack that moves
`fbs-results-daily` from 08:00 to 12:37 New York. It needs nothing from the
Tuesday deploy.

1. **Local check.** `bin/package_cloud_monitoring.py --validate-only` passes
   (it now refuses any other schedule name, expression, time zone, window or
   dates) and the full test suite passes.
2. **Change set** from the branch template as `hampton-admin`, every parameter
   at its previous value (`CodeKey` stays on the `859da157…` ZIP,
   `ResultsScheduleState` stays ENABLED). Expected: one `Modify` of
   `ResultsSchedule` (`ScheduleExpression` `cron(0 8 * * ? *)` to
   `cron(37 12 * * ? *)`, its description, and `StartDate` removed), no
   replacement, nothing else.
   Hampton reviews it before it executes.
3. **When.** Away from 12:30–12:45 (the new firing) and 08:00–08:15 (the old
   firing, still in force until the update completes). If it lands after that
   day's 08:00 run, the 12:37 firing the same day replays that day's completed
   results object: no new capture, no new object, no new email.
4. **Read back.** `get-schedule` shows `cron(37 12 * * ? *)` America/New_York,
   no StartDate, EndDate `2027-01-27T05:00:00.000Z`,
   ENABLED, no flexible window, target and input unchanged. The `fbs-results`
   function's `CodeSha256` and runtime pin (Manual, v118) are unchanged.
5. **Verify** the next 12:37 run: `state: completed`, and it ends before the
   13:07 weekly run on Mondays and Thursdays. The next three runs after a
   Wednesday morning update:

   | Firing (ET) | Results token | Postseason capture token |
   | --- | --- | --- |
   | Wed Dec 23, 12:37 | `fbs-results-2026-20261223` | `fbs-results-2026-p01-20261223` |
   | Thu Dec 24, 12:37 | `fbs-results-2026-20261224` | `fbs-results-2026-p01-20261224` |
   | Fri Dec 25, 12:37 | `fbs-results-2026-20261225` | `fbs-results-2026-p01-20261225` |

**Rollback.** A template-only change set back to `cron(0 8 * * ? *)`. A
same-day firing at the other time reuses that day's token.

### Deployment record (registry and pins)

Deployed from `feature/model-registry` on Monday, December 21, 2026, running as
`hampton-admin`. Times below are UTC; 00:00 to 00:18 on December 22 is 19:00 to
19:18 ET on December 21. Hampton approved running it that day instead of Tuesday,
and approved each change set, the archive upload, the approval commit and the
review records before they ran. Redacted evidence is in ignored
`data/processed/registry-deploy-20261221/`.

**Preflight.** No execution was running, and that day's 09:00 run
(`fbs-sched-2026-p01-20261221`) had succeeded. 578 tests passed, and the bridge
check printed `BRIDGE OK f2f5554015ec` under Python 3.14.10. After the StartDate
fix, 579 tests and the bridge check passed.

**Change sets.** None replaced a resource.

| Step | Stack | Executed | Result | Changes |
| --- | --- | --- | --- | --- |
| 2 | `fbs-model-registry` | 12-21 17:14:40 | CREATE_COMPLETE | Add `ModelGroup`, `ModelVersion` (`PendingManualApproval`) |
| 3 | `fbs-model-registry` | 12-21 17:40:29 | UPDATE_COMPLETE | Modify `ModelVersion` to `Approved` (commit `98b2204`) |
| 4, first try | `fbs-weekly-planner` | 12-21 18:15:19 | **UPDATE_ROLLBACK_COMPLETE** | none kept; see below |
| 4 | `fbs-weekly-planner` | 12-21 19:28:03 | UPDATE_COMPLETE | Modify `PlannerRole`, `PlannerErrorsAlarm`, `PostseasonRecurringSchedule`; Remove `Week14ProofSchedule`, `Week14BackupSchedule`, `TuesdaySchedule`; new parameter `AlertTopicArn` |
| 5 | `fbs-weekly-pipeline` | 12-21 19:31:25 | UPDATE_COMPLETE | Modify `Weekly` (code, handler, runtime pin) |
| 6 | `fbs-weekly-planner` | 12-22 00:04:47 | UPDATE_COMPLETE | Modify `Planner` (code) |
| 7 | `fbs-cloud-monitoring` | 12-22 00:08:55 | UPDATE_COMPLETE | Modify `Monitor` (code, `REVIEWED_WARNINGS` = `[]`) and `Review` (code) |
| 9 | `fbs-cloud-monitoring` | 12-22 00:15:58 | UPDATE_COMPLETE | Modify `Monitor` (`REVIEWED_WARNINGS` only) |
| 10 | `fbs-results` | 12-22 00:17:24 | UPDATE_COMPLETE | Modify `ResultsSchedule` (time, description, StartDate removed) |

Between steps 5 and 6 the worker required a pin that the planner did not yet
send. No schedule fired in that window.

**Two problems found on the way.**

- **StartDate.** The first step 4 change set rolled back because Scheduler
  refused the schedule's past StartDate. The rollback restored the stack, the
  schedules and the alarms exactly. Commit `59ec416` removed StartDate from both
  recurring schedules (see [Schedules](#schedules-planner-stack-both-default-to-disabled)).
- **`.DS_Store`.** The saved worker and monitoring dependency folders had each
  gained a Finder `.DS_Store` file, which the packagers would have put in the
  ZIP. Both ZIPs were built from filtered copies instead, and each ZIP's file
  list was compared with the deployed one before upload. The packagers do not
  refuse such files yet.

**Registry.** The archive (42,499 bytes, SHA-256 `a7f33d66…4eac`) was uploaded
once at 17:12:18 to the key above and read back byte-identical. Version 1 is
`Approved` and `Completed` with the 18 metadata values, and it is the only
Approved version. The planner's lookup, run locally with a read-only client,
returned version 1, model `13af20a7…` and artifact `61089670…2882`. The account
had no SageMaker endpoint or model after step 2.

**Code.** Each Lambda `CodeSha256` equals its ZIP.

| Function | ZIP SHA-256 | Previous | Files changed | Runtime |
| --- | --- | --- | --- | --- |
| `fbs-weekly-pipeline` | `e40488405f28dec8f671147f39935129f27d2eb62c2ce682eeb23ab179ca3f1a` | `e23f56d5…` | adds `registered_weekly.py` | Manual, v118 |
| `fbs-weekly-planner` | `8494e1bde68aed1c01810cd53113345f20a3b1a25e5efcca1766f482abdcab2f` | `1f712589…` | `weekly_planner.py` | FunctionUpdate (not pinned) |
| `fbs-pipeline-monitoring`, `fbs-monitoring-review` | `82e69082236cddade8f75ff906e333fcda574a00e8f9604ecf953fdd26041000` | `859da157…` | `cloud_monitoring.py`, `cloud_review.py`, `monitor_contract.py` | Manual, v118 |
| `fbs-results` | `859da157ba603cb73acedf492c9a36d57c514c289b944acaffe65e7752cf6adb` | same | not updated | Manual, v118 |

The run identity did not change: the branch code recomputes the December 21 run
ID (`149e8a18…f35b`) from that execution's input.

**Drift review.** Six reviews were recorded through `fbs-monitoring-review` under
review ID `54742859168b6d1f1304512a47f9b33a80f5f3228951ba27778abe947162b235`,
reviewer Hampton Abbott, `simulation: false`. Each was read back and its hash
checked.

| Alert | Seq | Action, reason | Time (12-22) | Record SHA-256 |
| --- | --- | --- | --- | --- |
| `d906417e…` (home_field) | 1 | acknowledged, `investigation_requested` | 00:11:20 | `d675db0b5403344a177d9a0e3f01afd5780185d0da9ec47158306fb11268c4b5` |
| `d906417e…` | 2 | investigating, `evidence_checked` | 00:11:25 | `f10b9a21e9fba10165fdec196d6f18bb47fe0d207791a0b28d52eeb161dede0a` |
| `d906417e…` | 3 | closed, `expected_change` | 00:11:27 | `0740f0301fb37ac6a595c800066f94c31d285292e029a614baa77b6396f87d06` |
| `595dd5cc…` (prior_win_pct_diff) | 1 | acknowledged, `investigation_requested` | 00:11:29 | `64120918c4238a88105a85b5eac4f10c96fd99e0fa9bdd0e3ac38d5188145e02` |
| `595dd5cc…` | 2 | investigating, `evidence_checked` | 00:11:32 | `ce60d49c54ad16f50377b0f76011fd6a53d9c2e83ee7537998bb4bfe6bab6bb8` |
| `595dd5cc…` | 3 | closed, `expected_change` | 00:11:34 | `558160b520de4a06e1d934dad2a496247e03658c134602ee3111140286ff5264` |

The December 21 run raised three warnings of its own before suppression was on:
the same two drift codes (`7cf85881…`, `8b29c9e0…`) and `exclusion_rate`
(`d162c6e6…`). This review does not close them.

**Verification (read-only, after step 10).**

| Check | Result |
| --- | --- |
| Stacks | All ten are in a complete state |
| Drift detection | All ten IN_SYNC. CloudFormation cannot check the alert stack's email subscription and topic policy, or one data-preparation resource |
| `fbs-weekly-planner-postseason-monthu` | ENABLED, `cron(7 13 ? * MON,THU *)` America/New_York, no StartDate, EndDate 2027-01-26T05:00Z |
| `fbs-results-daily` | ENABLED, `cron(37 12 * * ? *)` America/New_York, no StartDate, EndDate 2027-01-27T05:00Z |
| Next firings | Scheduler does not return a next firing time. By the stored expressions they are expected Thursday, December 24 13:07 ET and Tuesday, December 22 12:37 ET |
| Retired schedules | All three gone; `-postseason-first` unchanged |
| Alarms | All six, planner errors included: actions enabled, ALARM and OK to `fbs-pipeline-alerts`, state OK |
| Suppression, dry run on the live value | For a December 24 report, covers both drift codes and not `exclusion_rate`; expires at 2027-01-26T05:00Z |

**Not yet proven.** No scheduled run has used the new worker, planner or
monitoring code. The first is the Thursday, December 24 13:07 weekly run; check it
against **Verification** in the [Deploy plan](#deploy-plan). The Tuesday, December
22 12:37 results run is the first at the new time; its code did not change.

## Operator access

From December 17, 2026, all CLI work on the pipeline runs as the IAM user
`hampton-admin`, which requires MFA. Sign in with:

```bash
aws login --profile signin
```

That gives short-lived credentials. The `default` profile reads them through
`credential_process`, so the AWS CLI and the project's Python (boto3 in `.venv`)
both run as `hampton-admin` with no stored access key.

- **Root.** The root user is not used for CLI work. Its access key was deactivated
  on 2026-12-17 and will be deleted after the Monday, December 21 run.
- **Budget.** A monthly cost budget alerts on usage before credits: credits and
  refunds are filtered out. It alerts by email when actual spend passes 40% and
  100% of the limit, and when forecasted spend passes 100%.

## Public dashboard API

Built offline on `feature/public-api` and **deployed on December 22, 2026**; see
[Deployment record (public dashboard API)](#deployment-record-public-dashboard-api). The endpoint,
response schema, CFBD terms notes and cost are in [Public dashboard API](public-api.md). Offline
evidence is in ignored `data/processed/public-api-offline/`.

| Piece | File |
| --- | --- |
| Document builder (pure; reads through a prefix-relative reader) | `src/pipeline/public_dashboard.py` |
| Lambda handler, one route `GET /v1/dashboard` | `src/pipeline/cloud_public_api.py` |
| New stack `fbs-public-api` | `infra/cloud-public-api.yaml` |
| Packager and template validator | `bin/package_cloud_public_api.py` |
| Live read-only preview and leak scan | `bin/build_dashboard_preview.py` |
| Tests | `tests/test_public_api.py` |

### What the stack creates

Ten resources, none of which touch an existing stack:

- **HTTP API** `fbs-public-api`, with one route, `GET /v1/dashboard`, a Lambda proxy integration
  (payload 2.0) and the `$default` stage (auto-deploy). The stage throttles at burst 10, rate 5,
  and has no access logging. CORS allows only the `AllowedOrigins` parameter (default
  `https://hamptonabbott.com,https://www.hamptonabbott.com`; exact HTTPS origins only, never a
  wildcard), with methods GET and OPTIONS and no credentials.
- **Function** `fbs-public-api`: python3.14, Manual runtime pin on `python:3.14.mainline.v118`
  (the same `RuntimeVersionArn` as the monitoring and results functions), reserved concurrency 10,
  timeout 20 s, 256 MB. The API integration waits 22 s, so the function's own timeout always comes
  first (HTTP APIs allow at most 30 s). Its environment holds only the bucket, prefix and approved
  model reference.
- **Role** `fbs-public-api-execution`:
  - `s3:GetObject` on `results/2026/*/complete.json` and `results/2026/*/results.json`;
  - `s3:GetObject` on `weekly/runs/*/complete.json`, `inference/predictions.csv`,
    `preparation/dataset/prediction.csv` and `preparation/eligibility.json`;
  - `s3:GetObject` on the pinned training receipt and the approved model's `evaluation.json`;
  - `s3:ListBucket` only when the request prefix equals `<prefix>/results/2026/`;
  - its own log stream writes.
  An explicit deny covers S3 writes and deletes, Secrets Manager, Lambda invoke and SNS publish.
- **Log group** `/aws/lambda/fbs-public-api` (14 days, retained on stack deletion), and a metric
  filter counting the handler's `dashboard_build_failed` log line (metric
  `fbs-public-api/DashboardBuildFailures`).
- **Alarm** `fbs-public-api-errors`: the sum of handled build failures (every 503), function errors
  and API 5xx is at least 1 in 5 minutes. It sends ALARM and OK to `AlertTopicArn`. The topic
  policy already allows alarms named `fbs-*`.

Week 13 final scores are not in S3. The packager builds a derived, hash-pinned bundle from the
private `data/processed/pm18-week13-evaluation/outcomes.json` (SHA-256 `7d3a138d…`) and puts it in
the ZIP, so **packaging needs that private file on the machine**. The function refuses any other
bundle bytes.

### Offline evidence (December 18, 2026)

- Tests: 529 before, 562 after (33 new; all pass).
- Package (`package-v3/`, with the per-week fallback and the 20 s timeout): 16,568 bytes, SHA-256
  `e4395604af77be65839697b116892e2bb1686bed71fc97e32cbbd1ecfe0f41ba`, no vendored dependencies
  (uses the runtime's boto3). The rebuild is byte-identical. `package/` and `package-v2/` are
  superseded.
- Preview from live objects (`preview-v2/`, read-only; newest results `fbs-results-2026-20261218`,
  as of 2026-12-18T13:01:38Z): 120 games, 113 forecasts, 75 scored, 46 correct, 11 unscored,
  34 upcoming. Season Brier 0.2310 against the baseline's 0.2469. Week 13 equals the results job's
  own code and the recorded group C (43 of 66, Brier 0.2229). That morning's Week 14 capture failed,
  so Week 14 falls back to `fbs-results-2026-20261217-verify1` (scores as of 2026-12-18T01:26:50Z):
  8 of 9 forecasts scored, 3 correct. Leak scan and forbidden-key check clean.
- A cold build from the extracted ZIP took 5.4 s from a home connection (about 0.34 s per S3
  request, with runs read in parallel); a fallback week adds one more results object. Inside
  us-east-1 it should be well under the 20 s timeout; step 5 below confirms it.

### Offline evidence after merging `main` (December 21, 2026)

- Tests: 614, all pass. The packager now takes the runtime pin from the weekly packager's shared
  constant, and the public notes give the 12:37 results time.
- Package (`package-v4/`, supersedes `package-v3/`; itself superseded below): 16,570 bytes, SHA-256
  `87acd28e42298ff51f7b9536183fff93364af04c0945b6ad8968d771ca55b66a`. Five files:
  `public_data/week13_outcomes.json`, `src/__init__.py`, `src/pipeline/__init__.py`,
  `src/pipeline/cloud_public_api.py` and `src/pipeline/public_dashboard.py`. Not uploaded.
- Preview (`preview-v3/`, read-only, as of 2026-12-21T13:01:08Z): 120 games, 113 forecasts,
  81 scored, 49 correct, 11 unscored, 28 upcoming. The newest results object has no completed
  postseason capture, so the postseason shows the December 20 scores (as of 2026-12-20T13:01:13Z).
  All Week 13 checks are `true`; leak scan and forbidden-key check clean.
- The December 21 forecast run finished after that day's results run, so no results object cites
  it yet. The next results run should.
- All 30 objects the builder read are allowed by the template's read statements. It never reads
  `registered_model.json`. No stored run folder has that file yet; a unit test covers one that does.

### Offline evidence after the `scores_as_of` fix (December 22, 2026)

`scores_as_of` is now the time each window's final scores were fetched from CFBD (the capture's
`retrieved_at`, already in the results object), not the time of the results run that used them.
There is no new S3 read or permission, and `stale` still depends only on the newest results run.

- Tests: 618, all pass (4 new: fresh and reused captures, the stale flag, and refusal of a
  completed capture without a valid fetch time; the fallback test now expects the fetch time).
- **Deployed package** (`package-v5/`, supersedes `package-v4/`): 16,867 bytes, SHA-256
  `5f19a57c06e543ca7dc593ba8c0360fef6093dd805148a98d41dc7c1c8785169`. The same five files; the
  rebuild is byte-identical. Rebuilt with the same hash and uploaded on December 22.
- Preview (`preview-v5/`, read-only, as of 2026-12-22T17:37:39Z): 124 games, 117 forecasts,
  83 scored, 50 correct, 9 unscored, 32 upcoming. All Week 13 checks are `true`; leak scan and
  forbidden-key check clean. Apart from `scores_as_of` (and `generated_at`), it equals the preview
  built from the same objects before the fix.

| Window | `scores_as_of` | Capture |
| --- | --- | --- |
| Week 13 | 2026-11-30T14:18:17Z | Bundled November 30 capture (unchanged) |
| Week 14 | 2026-12-20T13:00:57Z | December 20, reused since |
| Week 15 | 2026-12-18T13:01:24Z | December 18, reused since |
| Postseason | 2026-12-22T17:37:38Z | December 22, fresh |

The December 22 results object is the first to cite the December 21 forecast run.

### Deploy plan

The plan as written before the deploy. It ran on Tuesday, December 22 instead, with one added CORS
origin; see [Deployment record (public dashboard API)](#deployment-record-public-dashboard-api).

**When:** Wednesday, December 23, 2026. `main` (`5d0f3af`) is the deployed registry state: the
registry, the pins and the afternoon schedules went live on December 21 (see
[Deployment record (registry and pins)](#deployment-record-registry-and-pins)). Avoid:

- **12:30–12:52 ET every day:** the 12:37 results run and its 900-second timeout;
- **13:00–13:15 ET on Mondays and Thursdays:** the 13:07 postseason forecast run. The next one is
  Thursday, December 24, so finish on the 23rd.

A good window on the 23rd is 13:00–16:00 ET, after that day's results run. The stack is new and
independent: no existing stack, schedule or function changes.

1. **Preflight (read-only).** `aws sts get-caller-identity` shows `user/hampton-admin`. Check that
   the December 22 and 23 results runs (12:37 ET) completed and all six alarms are `OK`. Then:
   - Read the `fbs-results` stack parameters (`ProjectBucket`, `ProjectPrefix`, `CodeBucket`,
     `ModelId`, `TrainingTokenSha256`, `ApprovedModelReference`, `AlertTopicArn`). The new stack
     uses the same values.
   - Confirm there is no `fbs-public-api` stack, function, role or log group.
   - Confirm the account's unreserved concurrency stays at or above the AWS minimum of 10 after
     reserving 2.
2. **Package and validate (local).** From the merged commit:
   ```bash
   .venv/bin/python -B -m unittest discover -s tests
   ```
   ```bash
   .venv/bin/python -B bin/package_cloud_public_api.py --validate-only
   ```
   ```bash
   .venv/bin/python -B bin/package_cloud_public_api.py --output-dir data/processed/public-api-deploy-20261223/package
   ```
   ```bash
   .venv/bin/python -B bin/build_dashboard_preview.py --output-dir data/processed/public-api-deploy-20261223/preview
   ```
   The preview must report clean leak scans and all Week 13 checks `true`.
3. **Upload the code (the only S3 write).** Upload the ZIP once to
   `<prefix>/cloud-artifacts/cloud-public-api/<sha256>.zip` with `--if-none-match '*'`, read it
   back and compare the SHA-256.
4. **Change set I review.** Create a CREATE change set for `fbs-public-api` from
   `infra/cloud-public-api.yaml`, with the parameters from step 1, the new `CodeKey` and the
   default `AllowedOrigins` (add a Vercel preview origin here only if needed). Use
   `--capabilities CAPABILITY_NAMED_IAM`. Describe it: exactly the ten resources above, all `Add`.
   **Stop for Hampton's review.** Execute only after his explicit approval, then wait for
   `CREATE_COMPLETE`.
5. **Curl check.** With `URL` set to the stack output `DashboardUrl`:
   ```bash
   curl -sS -D - -o data/processed/public-api-deploy-20261223/live.json "$URL"
   ```
   Expect `200`, `Content-Type: application/json` and `Cache-Control: public, max-age=300`. Then:
   - Leak-scan `live.json` the same way the preview does (bucket, prefix, account and address
     compared without printing), and confirm `data_as_of` is the 23rd's results.
   - `curl -sS -o /dev/null -w '%{http_code}\n' -X POST "$URL"` gives `404`. Adding `?window=x`
     changes nothing.
   - A preflight with `-X OPTIONS -H 'Origin: https://hamptonabbott.com'
     -H 'Access-Control-Request-Method: GET'` returns `access-control-allow-origin:
     https://hamptonabbott.com`. The same request with `Origin: https://example.com` returns no
     allow-origin header.
   - In `/aws/lambda/fbs-public-api`, read the first `REPORT` line: `Duration` well under the 20,000 ms timeout
     and `INIT_START` on `python:3.14.mainline.v118`. Check each week's `scores_as_of`: Weeks 13 to
     15 as in the table above, the postseason from the newest completed capture. Confirm there is no `dashboard_build_failed`
     line.
6. **Alarm check.**
   - `fbs-public-api-errors` exists with actions enabled, AlarmActions and OKActions equal to the
     topic, and state `OK` or `INSUFFICIENT_DATA`.
   - After a few minutes, `aws cloudwatch list-metrics --namespace AWS/ApiGateway --dimensions
     Name=ApiId,Value=<api id>` should list `5xx`. If it does not, note it: the other two alarm
     inputs still cover the handler and the function.
   - Delivery test: `aws cloudwatch set-alarm-state --alarm-name fbs-public-api-errors
     --state-value ALARM --state-reason "Delivery test"`. Hampton confirms the ALARM email and the
     OK email that follows.
7. **Record.** Add a deployment record here (stack, ZIP SHA-256, code key, function `CodeSha256`,
   runtime, curl and alarm results) with `<bucket>`, `<prefix>` and `<account>` redacted.
   Then give the website its `DashboardUrl`.

### Deployment record (public dashboard API)

Deployed from `feature/public-api` at `a69e29e` on Tuesday, December 22, 2026, running as
`hampton-admin`. Times are UTC unless marked ET. Hampton approved the ZIP upload, the change set and
the alarm test before each one ran. Evidence is in ignored
`data/processed/public-api-deploy-20261222/`. No existing stack, schedule or function was changed,
and CFBD was not called.

**Preflight.** The December 22 12:37 ET results run (`fbs-results-2026-20261222`) had completed with
0 alerts, all six alarms were `OK`, and no `fbs-public-api` stack, function, role or log group
existed. 618 tests passed. Unreserved concurrency was 388, and 386 after the deploy.

**Stack and code.**

| Item | Value |
| --- | --- |
| Stack | `fbs-public-api`, change set `create-20261222`: ten resources, all `Add`; started 18:30:20, CREATE_COMPLETE 18:31:02 |
| `DashboardUrl` | `https://ew5oumjws3.execute-api.us-east-1.amazonaws.com/v1/dashboard` |
| ZIP SHA-256 | `5f19a57c06e543ca7dc593ba8c0360fef6093dd805148a98d41dc7c1c8785169` (16,867 bytes, five files) |
| Code key | `<prefix>/cloud-artifacts/cloud-public-api/5f19a57c06e543ca7dc593ba8c0360fef6093dd805148a98d41dc7c1c8785169.zip` in `<bucket>`; written once, read back identical |
| Lambda `CodeSha256` | `XxmlfAblQ8p9xZO6jANg/vYJPdgFFIqY1B3Hwch4UWk=` (matches the ZIP) |
| Runtime | `Manual`, `python:3.14.mainline.v118`, confirmed by `INIT_START` |
| `AlertTopicArn` | `arn:aws:sns:us-east-1:<account>:fbs-pipeline-alerts` |
| `AllowedOrigins` | The two default origins plus one website preview origin, which is not recorded here |

The other parameters equal the live `fbs-results` stack's.

**Endpoint checks.**

| Check | Result |
| --- | --- |
| `GET` | 200, `application/json`, `Cache-Control: public, max-age=300`, 27,719 bytes |
| `GET` with `?window=x` | Byte-identical |
| `POST`, another path, the root path | 404 |
| CORS preflight, the three allowed origins | Each returns its own `access-control-allow-origin` |
| CORS preflight, `https://example.com` | No allow-origin header |
| Leak scan and forbidden keys | Clean |
| `data_as_of` | 2026-12-22T17:37:39Z, not stale; every `scores_as_of` as in the December 22 table above |
| First (cold) request | 2,927 ms, plus 349 ms init, against the 20,000 ms timeout; 102 MB used |
| Warm requests (cached) | About 2 ms |
| `dashboard_build_failed` lines | None |

**Live JSON against the preview.** Delaware vs Miami (OH) kicked off at 18:30, between the first
preview (18:16:34) and the live build (18:31:48), so it had moved from `upcoming` to `unscored`
(`not_final`), as designed. A second preview (18:32:28) equals the live document apart from
`generated_at`: 124 games, 117 forecasts, 83 scored, 50 correct, 10 unscored, 31 upcoming.

**Alarm.** `fbs-public-api-errors` has actions enabled and sends ALARM and OK to the topic. The
delivery test set it to ALARM at 13:37:21 ET, and it returned to OK by itself at 13:38:17 ET. Hampton
confirmed that both emails arrived. An earlier OK email, at 13:31 ET, came from the alarm's creation.
API Gateway publishes `5xx` with only the `ApiId` dimension, as the alarm expects; the metric was not
listed right after the deploy and appeared within a few minutes.

**Update, Tuesday, December 29, 2026: preview origin removed.** At 10:19 AM ET, change set
`remove-preview-origin-20261229`, approved by Hampton, removed the website preview origin, so
`AllowedOrigins` now holds only the two default origins. It made one `Modify`, the HTTP API's CORS
settings, with no replacement; the template, the other parameters and the Lambda `CodeSha256` are
unchanged. Both default origins still get 200 and their own `access-control-allow-origin`; the
removed origin and `https://example.com` get no allow-origin header. During the checks one request
got a 503 because four were sent at once and the function's reserved concurrency is 2, which put
`fbs-public-api-errors` in ALARM at 10:21 AM ET until it returned to OK by itself at 10:26 AM ET.
Evidence is in ignored `data/processed/public-api-origin-20261229/`.

**Update, Tuesday, December 29, 2026: reserved concurrency 2 to 10.** At 10:36 AM ET, change set
`raise-concurrency-20261229`, approved by Hampton, raised the function's reserved concurrency to 10
to match the API's burst limit. It made one `Modify`, `ReservedConcurrentExecutions`, with no
replacement; every parameter, the Lambda `CodeSha256` and the burst and rate limits are unchanged.
Both default origins get 200 and their own `access-control-allow-origin`. Six requests sent at the
same moment all got 200, with no throttles, and all seven alarms were `OK` at 10:42 AM ET. The
account's unreserved concurrency went from 386 to 378. To undo it, set the value back to 2 with a
reviewed change set. Evidence is in ignored `data/processed/public-api-concurrency-20261229/`.

### Deployment record (public note correction)

Deployed from `fix/public-api-note` at `aa9c005` on Tuesday, December 22, 2026, running as
`hampton-admin`. Hampton approved the upload and the change set before each ran. Only the first entry
of `notes` changed. It now says each forecast shown was stored before kickoff, and that this is a
demonstration because the first publication time of the 2022-2024 training data can't be verified.
The status flags are unchanged. Evidence is in ignored `data/processed/public-api-note-20261222/`.

| Item | Value |
| --- | --- |
| Basis for the note | Both selection rules (Week 13 here, the other weeks in the results job) keep only forecasts stored strictly before their kickoff. All 117 probabilities shown on December 22 were; the closest was stored 1.97 hours before |
| Tests | 618, all pass |
| Change set `note-20261222` | One `Modify`, the function's `Code.S3Key`, no replacement. Only `CodeKey` changed; UPDATE_COMPLETE 18:54:53 UTC |
| ZIP SHA-256 | `99c05574893bf126966bf8de8eae62ef101a83e3d9e10ea86eaf8fbd6b80eeea` (16,907 bytes, the same five files; only `public_dashboard.py` differs) |
| Code key | `<prefix>/cloud-artifacts/cloud-public-api/99c05574893bf126966bf8de8eae62ef101a83e3d9e10ea86eaf8fbd6b80eeea.zip` in `<bucket>`; written once, read back identical |
| Lambda `CodeSha256` | `mcBVdIk78SaWa/jejq5i7xAag+PZ4Q6obq+PvWuA7uo=` (matches the ZIP); runtime still `Manual`, v118 |
| Live check | 200 with the new note; otherwise equal to the previous response and to a fresh preview, apart from `generated_at`; leak scan clean |
| CORS | All three allowed origins still allowed; `https://example.com` not |
| First (cold) request | 2,771 ms, plus 339 ms init |
| Alarm | `fbs-public-api-errors` `OK`; no `dashboard_build_failed` lines |

To undo only this change, set `CodeKey` back to the `5f19a57c…` ZIP with a reviewed change set.

### Rollback

The stack is independent, so rollback is one call:

```bash
aws cloudformation delete-stack --stack-name fbs-public-api
```

Wait for `DELETE_COMPLETE`. This removes the API, function, role, permission, metric filter and
alarm. The log group is retained by design; delete it only with approval. The uploaded ZIP stays as
an immutable artifact. The website then shows its "unavailable" state. Nothing else needs undoing,
because no other stack, schedule or object was changed.

## Hardening

**DEPLOYED** on Saturday, December 26, 2026, between 9:50 and 10:03 PM ET. See
[Deployment record (hardening)](#deployment-record-hardening), which also lists what a live run has
not proven yet.

### CFBD retry and failure reason

`src/pipeline/retrying_ingestion.py` becomes the ingestion Lambda's entry point. It wraps
the unchanged `cloud_ingestion.capture_run` and passes its own fetch:

- `fetch_games` may make **two** HTTP attempts instead of one. It retries only timeouts,
  connection errors, HTTP 429 and HTTP 5xx, before any response is saved.
- If fewer than 140 seconds of Lambda time are left when the fetch starts, it makes one attempt.
- The claim rule is unchanged. A token that already has a claim is never fetched again by a
  later invocation, whether the first one failed, finished or was cut off.

Each fetch logs one line in the ingestion log group:

```text
cfbd_fetch outcome=succeeded elapsed_seconds=31.4 max_attempts=2
cfbd_fetch outcome=failed elapsed_seconds=61.0 max_attempts=2 reason=timeout
```

`reason` is `timeout`, `connection`, `http_<status>` or `other`. The line never contains the
key, headers, URL parameters or response body. `failure.json` is unchanged and still records
only the stage, so read the log line for the reason. Two cases are less specific than they look:

- When CFBD asks for a wait longer than 30 seconds, `fetch_games` stops without keeping the
  HTTP status, so the reason is `other`.
- A response that stalls halfway through its body is usually reported as `connection`.

| Limit | Seconds | Why it holds |
| --- | --- | --- |
| Slowest fetch | 100 | Two attempts of 5 s connect plus 30 s read, and one wait of at most 30 s |
| Ingestion Lambda timeout | 180 | The second attempt is allowed only with 140 s left: 100 s to fetch, 40 s to publish |
| Claim deadline | 210 | The Lambda has stopped before its claim can be reported as interrupted |
| Results job read timeout | 200 | Longer than the Lambda can run; three captures take at most 540 s of its 900 s |
| Weekly worker read timeout | 250 | Longer than the Lambda can run; the worker itself has 300 s |

The 30-second read timeout limits silence, not the whole download, and the connect timeout
applies to each address tried. A response that trickles in could therefore take longer than
100 seconds. The 180-second Lambda timeout still ends it: only the claim is left, the token is
not fetched again, and the caller reports a failure.

### Exclusion rate

`exclusion_rate` no longer counts games that could never have been forecast. A rejected game is
**already played** when its stored reasons include `completed` or `prediction_target_completed`,
or when its stored kickoff is at or before the run's forecast cutoff. The clock is never used.

```text
exclusion_rate = (normalization exclusions + rejected games - already played) / (input - already played)
```

- The limit stays at 0.20. On December 24 the old formula gave 19 of 44; the new one gives 1 of 26.
- The report shows the count as `quality.already_played`, next to the unchanged `counts`,
  `feature_rejected` and `reasons`. The accounting checks and other rates are unchanged.
- If every game was already played, the rate is `null` and raises no issue.
- A game rejected for any other reason still counts. So does a game whose kickoff is missing or
  still to be decided, and one that was moved to a later kickoff after an earlier schedule.
- A game that was already played **and** had another reason, such as missing history, is left out.

What depends on this definition:

- **Reviewed warnings.** Suppression covers only `distribution_change_*` codes, so it is not affected.
- **Stored reports.** They are write-once and are not recomputed. Rates in reports written before the
  deployment use the old formula. `already_played` is present only in reports that use the new one.
- **Implementation hash.** `monitoring_metrics.py` is part of `monitor_contract.implementation_hash()`,
  so new receipts carry a new hash. Rerunning an old monitoring token would stop at the hash check
  instead of replacing its report.
- **Stakeholder function.** It accepts only reports written with its own packaged monitoring hash, so
  it refuses new reports until it is repackaged. The weekly schedule does not call it.
- **Policy version.** It stays `monitor-policy-v1`: the limits are the same, and the implementation
  hash and `already_played` identify which formula a report used.

### No games left to forecast

`tests/test_no_games_left.py` runs two end-of-season cases through the real code of every stage,
with synthetic data. Nothing fails, and no protected file needs a change.

| Stage | Every postseason game already played | CFBD returns an empty list |
| --- | --- | --- |
| Ingestion | Completes and stores the finished games | Completes and stores `[]` with a record count of 0 |
| Preparation | Completes; 0 eligible, each game rejected as `prediction_target_completed` | Completes; 0 eligible, 0 rejected |
| Scoring | Completes; `predictions.csv` has a header and no rows, and the model is not called | Same |
| Summary | `withheld` with 0 predictions, which the workflow counts as success | Same |
| Monitoring | Completes; one `zero_eligible_rows` info alert, not emailed | Same |
| Results job | Completes; earlier stored forecasts are scored as usual | Completes; the postseason capture counts as failed, and one `results_capture_failed` warning is emailed |
| Public dashboard | Builds; scored games stay scored | Builds; the last good scores stay |

With the old exclusion rate, the first case would have emailed an `exclusion_rate` warning (2 of 2
games). With the new one it sends no email.

### An empty final-score response counts as failed

Every results window has scheduled games, so a CFBD answer with no games at all is not usable. The
results job now treats such a capture as failed, for Week 14, Week 15 and the postseason:

- The window is `failed` in the results object, its unscored games are `outcome_capture_pending`, and
  one `results_capture_failed` warning is emailed. If CFBD stays empty, each day sends its own.
- The dashboard keeps that window's last good scores and their `scores_as_of`. Its existing fallback
  does this, so its code did not change. The whole window comes from the earlier results object, so
  a postseason forecast stored after that object appears only after the next good capture. If no
  earlier results object has a completed capture, the window shows `outcome_capture_pending`.
- The token is never fetched again. The next daily run uses its own token and makes the next capture.
- For Weeks 14 and 15, an empty capture is never reused. Later days reuse the first capture that has
  games.
- An answer that has games but no finished ones is still a completed capture.

The email says to check the capture receipt. For an empty answer, that receipt
(`cloud-ingestion/runs/<token SHA-256>/complete.json`) exists with `state` `completed` and
`record_count` 0. For a failed fetch, there is a `failure.json` instead.

### Packagers refuse stray files

Every packager that builds from a dependency folder now stops when it finds a file that no installed
package's `RECORD` lists, and names the file. The check is `bin/dependency_records.py`, called by the
two build functions that all of these packagers share (ingestion and preparation; modeling, weekly,
monitoring and stakeholder). The planner, public API and model registry packagers do not use a
dependency folder.

- Files a packager already leaves out (bytecode, bundled tests, `bin/`) do not cause a failure.
- No ZIP is written when the check fails. Remove the named file or use a clean folder, then select a
  new output directory.
- A clean folder gives the same ZIP contents as before. This was checked against the earlier
  packager with the real December 21 dependency folder: the same 4,729 entries, sizes and checksums.
- Three older local folders contain a `.DS_Store` file and are now refused:
  `alerts-results-deploy/monitoring-package`, `pm04-runtime-20261120` and
  `postseason-first-run/weekly-pkg`.

### Protected files

[Protected files](protected-files.md) lists the 20 files whose bytes are part of a stored identity,
with the reason and SHA-256 for each. `tests/test_protected_files.py` fails if one changes, or if the
code starts hashing a file the list does not name.

### Hardening deploy plan

The plan as written before the deployment, except for one corrected check, marked below. It ran on
December 26; see [Deployment record (hardening)](#deployment-record-hardening). Each change set needed
Hampton's review before it executed. Run everything as `hampton-admin`.

**Quiet times.** Do no AWS work from **12:30 to 12:52 PM ET on any day** (results job) or from
**1:00 to 1:15 PM ET on Mondays and Thursdays** (weekly run). Start a step only if it can finish
before the next quiet time.

**Stacks that change.** Only three:

| Order | Stack | Why |
| --- | --- | --- |
| 1 | `fbs-cloud-ingestion` | New entry point with one retry and the reason log line |
| 2 | `fbs-cloud-monitoring` | New exclusion rate, and `AllowAlertSimulation` off |
| 3 | `fbs-results` | An empty final-score capture counts as failed |

No step needs another step's behavior. Ingestion goes first because it protects the next capture.
Steps 2 and 3 use the **same ZIP**, which is built, uploaded and read back once, in step 2.
Nothing else needs an update: the worker, planner, preparation, public API, registry and alert stacks
package none of the changed files. The tests, documents and packager check are not deployed.
The stakeholder stack does package the monitoring files, but no schedule calls it. It accepts only
reports whose monitoring hash matches its own package, and that hash already changed with the December
21 monitoring deployment. Repackage it before its next use, not as part of this plan.

**0. Preflight (read-only).**

- The caller is `user/hampton-admin`, and no `fbs-weekly-pipeline` execution is running.
- The full test suite passes, and `git diff main` shows no change to any file in
  [Protected files](protected-files.md).
- All three stacks are in a complete state. Save their parameters and templates, and the `CodeSha256`,
  handler, runtime setting and environment of all four functions, as before-images.
- Confirm the live code is still `1c7a7f3e…` (ingestion), `82e69082…` (monitoring and review) and
  `859da157…` (results). If not, stop: the comparisons below were made against those ZIPs.
- Confirm that the stored Week 14 and Week 15 capture receipts named by the newest results object have
  a `record_count` above 0. If one is 0, the new code will make a new capture for that week.

**1. Ingestion (`fbs-cloud-ingestion`).**

1. Build with `bin/package_cloud_ingestion.py --output-dir <new ignored dir>`.
2. Compare the ZIP's file list and checksums with the deployed `1c7a7f3e…` ZIP. The only difference
   must be the added `src/pipeline/retrying_ingestion.py`.
3. Upload once to `<prefix>/cloud-ingestion-code/hardening/<sha256>.zip` with `--if-none-match '*'`
   and a SHA-256 checksum, then read it back and compare.
4. Create a change set with the branch template and the new `CodeKey`. Keep every other parameter at
   its previous value.

Expected change set: one `Modify` of `Ingestion` (`Code` and `Handler`), no replacement. No role,
log group, timeout, concurrency or `AsyncPolicy` change. Anything else means stop.

Checks after it completes:

- `CodeSha256` equals the ZIP, the handler is `src.pipeline.retrying_ingestion.handler`, the timeout
  is 180, the reserved concurrency is 1, and the function is Active.
- Replay one **already completed** capture token with its exact original request. First confirm that
  its `complete.json` exists, because an unused token would call CFBD. The receipt must equal the
  stored one, and the log must have no `cfbd_fetch` line. This shows that the new handler loads and
  that a claimed token is not fetched again.
- After the next scheduled capture, the log has one `cfbd_fetch outcome=...` line per new capture.

**2. Monitoring (`fbs-cloud-monitoring`).**

1. Build with `bin/package_cloud_monitoring.py --output-dir <new ignored dir> --dependencies-dir data/processed/registry-deploy-20261221/07-deps-filtered/dependencies`.
   If the packager names a stray file, stop and use a clean folder.
2. Compare with the deployed `82e69082…` ZIP. Only `src/pipeline/monitoring_metrics.py` and
   `src/pipeline/cloud_results.py` may differ. The monitoring and review functions do not use the second.
3. Upload once to `<prefix>/cloud-artifacts/cloud-monitoring/<sha256>.zip`, as above, and read it back.
4. Create a change set with the new `CodeKey` and `AllowAlertSimulation=false`. Keep every other
   parameter at its previous value, `ReviewedWarnings` included: its template default `[]` would turn
   off the reviewed-warning suppression.

`AllowAlertSimulation` was recorded as `true` on December 21, left on from the first smoke test. The
template default is `false`, but an update that keeps previous values also keeps `true`, so it must be
set explicitly.

Expected change set: `Modify` of `Monitor` (`Code` and `Environment`) and `Modify` of `Review`
(`Code`), no replacements. The template itself is unchanged. Anything else means stop.

Checks after it completes:

- Both functions' `CodeSha256` equal the ZIP, and both runtimes are still Manual on v118.
- `ALLOW_ALERT_SIMULATION` is `false`, and `REVIEWED_WARNINGS` is the same as in the before-image.
  Read the settings only. Do not test with a simulated alert, because a refused call is a Lambda error
  and sends the alarm email.
- Do **not** replay an older weekly execution through monitoring. Its report was claimed with the
  earlier code, so the new code would refuse it and email a critical `monitoring_processing_failure`.
- After the next Monday or Thursday 1:07 PM ET run, the report has `quality.already_played` and
  `exclusion_rate` matches the new formula. (Corrected December 26:) the drift check needs at least 30
  games to forecast. With fewer, it reports `insufficient_data` and raises no drift warnings, so the two
  reviewed warnings do not appear. With 30 or more, they are still `suppressed` if they appear.

**3. Results (`fbs-results`).** Do this after that day's 12:37 PM ET results run has completed.

1. Use the ZIP uploaded in step 2. Do not build or upload another one.
2. Compare it with the live `859da157…` ZIP. Exactly these five files may differ, with none added or
   removed and every dependency identical:

   | File | Why it differs | Used by the results job |
   | --- | --- | --- |
   | `src/pipeline/cloud_results.py` | This fix | Yes |
   | `src/pipeline/monitoring_metrics.py` | New exclusion rate | Only `instant` and `probability_errors`, both unchanged |
   | `src/pipeline/cloud_monitoring.py` | Reviewed warnings (December 21) | Only `csv_rows`, unchanged |
   | `src/pipeline/monitor_contract.py` | Review reason added December 21 | Only `POLICY`, unchanged |
   | `src/pipeline/cloud_review.py` | Review reason added December 21 | No |

3. Create a change set with the new `CodeKey` only. Keep every other parameter at its previous value,
   `ResultsScheduleState` included: its template default is `DISABLED`, which would stop the daily run.

Expected change set: one `Modify` of `Results` (`Code`), no replacement. No role, schedule, alarm,
environment or timeout change, and the template itself is unchanged. Anything else means stop.

Scoring does not change. Offline, the live ZIP's code and the new code scored the same synthetic
games in four cases over two days each: a normal day, a failed capture, games with none finished, and
a 60-game week that raises the performance warning. Every score, metric, reason and alert was
identical. The only fields that differed were two hashes of the synthetic captures' own metadata,
which also differ between two runs of the live code. `results.py`, which does the scoring, is the
same file in both.

Checks after it completes:

- `CodeSha256` equals the ZIP, the handler is `src.pipeline.cloud_results.handler`, the runtime is
  still Manual on v118, and the environment is the same as in the before-image.
- `fbs-results-daily` is still ENABLED with `cron(37 12 * * ? *)` America/New_York.
- Do **not** start a manual run to test it. A new label takes new tokens and calls CFBD.
- After the next 12:37 PM ET run: it completes, Weeks 14 and 15 name the same capture tokens and have
  the same metrics as the day before, the postseason is `completed`, and no `results_capture_failed`
  email arrives. The dashboard still shows every score.
- The empty case cannot be tested live, because it needs CFBD to return nothing. The offline tests
  cover it.

**Rollback.** Outside the quiet times, with a reviewed change set each time:

- **Ingestion.** Change `CodeKey` back to the `1c7a7f3e…` ZIP **and** use the template from `main` at
  `1bbe6ff`, which has the handler `src.pipeline.cloud_ingestion.handler`. Do both in one change set:
  the older ZIP does not contain the new entry module. Stored captures and claims are the same in both
  versions, so no data needs to change.
- **Monitoring.** Change `CodeKey` back to the `82e69082…` ZIP. Leave `AllowAlertSimulation` at
  `false`. Reports already written by the new code stay as they are, and must not be replayed.
- **Results.** Change `CodeKey` back to the `859da157…` ZIP and keep every other parameter. Results
  objects already written stay valid, because the format is the same. The older code accepts an empty
  capture as completed again. If an empty capture was stored for Week 14 or 15 while the new code was
  live, stop and review first: the older code would reuse it on later days.
- The uploaded ZIPs stay in the bucket. Nothing is deleted.

### Deployment record (hardening)

Deployed from `feature/hardening` at `5ca78d8` on Saturday, December 26, 2026, running as
`hampton-admin`. Times below are UTC on December 27 (9:14 to 10:03 PM ET on December 26). Hampton
approved each change set after reviewing it and before it ran. No step fell in a quiet time. Redacted
evidence is in ignored `data/processed/hardening-deploy-20261226/`.

**Preflight.** 656 tests passed, the 20 protected files were identical to `main`, no weekly run was in
progress, and the live code was `1c7a7f3e…`, `82e69082…` and `859da157…` as planned. The stored
Week 14 and Week 15 captures held 10 games and 1 game, so neither is captured again.

**Change sets.** None replaced a resource, and each matched the plan.

| Stack | Change set | Started | UPDATE_COMPLETE | Changes |
| --- | --- | --- | --- | --- |
| `fbs-cloud-ingestion` | `hardening-gate2-20261226-2148` | 02:50:21 | 02:50:40 | Modify `Ingestion` (code, handler) |
| `fbs-cloud-monitoring` | `hardening-gate4-20261226-2152` | 02:54:41 | 02:55:14 | Modify `Monitor` (code, `ALLOW_ALERT_SIMULATION` = `false`) and `Review` (code) |
| `fbs-results` | `hardening-gate6-20261226-2158` | 03:02:10 | 03:02:35 | Modify `Results` (code) |

The only parameters that changed were `CodeKey` in each stack and `AllowAlertSimulation` in monitoring.

**Code.** Each ZIP was uploaded once and read back identical. Each Lambda `CodeSha256` equals its ZIP.

| Function | ZIP SHA-256 | Previous | Files that differ | Runtime |
| --- | --- | --- | --- | --- |
| `fbs-cloud-ingestion` | `af11e625a2f08c30cefcf073bafb40ef05323beb6e4699caeb6f75b029a2e261` | `1c7a7f3e…` | adds `retrying_ingestion.py` | Auto (not pinned, as before) |
| `fbs-pipeline-monitoring`, `fbs-monitoring-review` | `6369f52a7aec4c65a47b96648c3bcc345bfc94023eec23b3929eb9852db8123b` | `82e69082…` | `monitoring_metrics.py`, `cloud_results.py` | Manual, `eaebdc111547…` |
| `fbs-results` | the same `6369f52a…` ZIP | `859da157…` | the five files listed in the plan | Manual, `eaebdc111547…` |

The code keys are `<prefix>/cloud-ingestion-code/hardening/<sha256>.zip` and
`<prefix>/cloud-artifacts/cloud-monitoring/<sha256>.zip`.

**Checks.** All passed.

| Check | Result |
| --- | --- |
| Settings | Handlers as planned. Compared with the before-images, nothing else changed in the four functions |
| Ingestion replay | One replay of the completed token `fbs-results-2026-w15-20261218` returned the stored receipt. 911 objects before and after, none modified, and no `cfbd_fetch` log line |
| `REVIEWED_WARNINGS` | Unchanged, one approved review |
| Rule `fbs-monitoring-after-run` | ENABLED, same target |
| Schedules | `fbs-results-daily` and `fbs-weekly-planner-postseason-monthu` ENABLED, times and end dates unchanged |
| Alarms | All seven OK, same actions |
| Public API | 200, 92 games scored (66 in Week 13, 8 in Week 14, 1 in Week 15, 17 in the postseason) |

No function was invoked except for that one replay, and CFBD was not called.

**Not yet proven.** No scheduled run has used the new code. Still to check, read-only:

- **Sunday, December 27, 12:37 PM ET results run:** the first real CFBD fetch through the new entry
  point, which should log one `cfbd_fetch outcome=...` line for the postseason capture, and the first
  run of the new results code. Weeks 14 and 15 should keep their capture tokens and metrics.
- **Monday, December 28, 1:07 PM ET weekly run:** the first report with `quality.already_played` and the
  new exclusion rate. Expect `insufficient_data` from the drift check if fewer than 30 games are
  forecast.

A CFBD retry and an empty final-score capture have been tested only offline.
