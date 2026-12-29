# Major-function guide

PM-03 cloud preparation was deployed and verified in recovery-only mode on
November 20, 2026. Cloud modeling and weekly scoring were separately verified
below; operational approval remains unfinished:

| Function | Inputs → outputs | Validation/failure boundary |
| --- | --- | --- |
| `preparation_contract.validate` | Explicit six-source request → canonical selection | Required seasons, hashes, manifest names, permissions and receipt references |
| `preparation_contract.implementation_hash` | Pinned original/corrected source hashes → original v1 implementation identity | All runtime files must match the reviewed compatibility record; no caller identity override |
| `cloud_preparation.load_sources` / `verify_origin` | S3 references → verified cloud-temp manifests and lineage | Raw/manifest/checkpoint/receipt integrity; full-season history; operational refusal |
| `cloud_preparation.prepare_run` / `handler` | Selection → pending query or verified completed dataset receipt | Private bucket, existing normalizer/builder, immutable publication, stable query identity |
| `cloud_preparation.compare_sql` | Athena rows + reference dataset → parity evidence | Every target, split, exclusion, prior count, eligible predictor and label must match |
| `cloud_preparation.query_rows` | Bound query ID → paginated rows | Fixed columns and 20,000-row limit |

`prior_season_features.sql` computes existing Y-1 features over one explicit
partition. See the [preparation runbook](cloud-preparation-runbook.md) for artifacts,
scoped IAM, source coverage, verified recovery and its remaining limitations.
Current deployment mode and IAM both block new query creation; subsequent weekly
preparation requires deliberate reviewed reconfiguration, not another invocation.

## Cloud modeling (PM-04C; AWS verified November 20, 2026)

| Function | Inputs → outputs | Validation/failure boundary |
| --- | --- | --- |
| `model_contract.validate` / `identities` | Explicit training or model reference → validated request and stable identities | No latest/URLs/serialized payloads; three finite hypothetical features and explicit permission |
| `cloud_modeling.verify_dataset` | Pinned preparation receipt and dataset → verified cloud-temp copy | Completed cloud provenance and all six hashes before fitting |
| `cloud_modeling.train_run` / `training_handler` | Fixed training request → verified nine-file model bundle and completion | Existing baseline fit/evaluation; claim/checkpoint; no completed replay retraining or conflicting writes |
| `cloud_modeling.trusted_model` | Explicit trusted model/receipt → verified reloaded pipeline | Producer domain, claim, code/dataset/runtime and every hash checked before deserialization |
| `cloud_modeling.infer_run` / `inference_handler` | Trusted model + saved batch or hypothetical vector → probabilities/context | Exact dataset for batch; existing prediction functions; complementary finite probabilities; immutable batch outputs |
| `cloud_modeling.interpretation` | Fitted pipeline → coefficient/scaling explanation | Training means/scales, standardized/original-unit associations; no causal claims |

These adapters preserve the local functions below. See the
[modeling runbook](cloud-modeling-runbook.md) for IAM, runtime/package evidence,
replay/recovery and the completed bounded cloud smoke test. The
[verification summary](archive/verification/cloud-modeling-verification.md) records actual AWS results
separately from synthetic/local tests. The deployment-only
`deployment_preflight.inspect_private_bucket` helper checks owner-scoped bucket
metadata, encryption, four access blocks and real policy status/absence; it is
outside the Lambda package and never modifies settings.

The PM-05 weekly interface, AWS-verified on November 20, 2026, is documented in the
[weekly contract](weekly-cloud-contract.md) and [runbook](weekly-cloud-runbook.md):
`weekly_contract.validate`/`identity` bind explicit requests; `row_reasons` selects
technical rows; `cloud_weekly.scoring_reference` guards ingestion ownership;
`prepare_week` reuses normalization/building; `score_week` verifies/reloads the
original model for distinct scoring input; `advance`/`handler` publish and verify
durable stages. It does not change existing training, recovery or saved-sample
functions. The [verification summary](archive/verification/weekly-cloud-verification.md) records the
bounded cloud results, scoped listing recovery and remaining withheld approval.

For a first pass through the model and its call sequence, start with the
[code-reading guide](code-reading-guide.md), then use this page for detailed
inputs, outputs, and failure conditions.

## Private monitoring and human review (PM-06C; bounded AWS verification complete)

| Function | Inputs → outputs | Validation/failure boundary |
| --- | --- | --- |
| `monitor_contract.validate_report` / `validate_review` | Explicit versioned references, windows or review transition → canonical request | Fixed fields, hashes, observation chronology, retrospective consent, human identity attestation and simulation marker |
| `cloud_monitoring.inputs` / `model_evidence` / `later_outcomes` | Explicit weekly/model/later-capture references → verified features, predictions, training reference and separate outcomes | Full producer/artifact provenance, runtime identity and source timing; no model deserialization or automatic data request |
| `monitoring_metrics.quality` / `distributions` / `performance` | Verified counts/features and predictions/later labels → quality, distribution indicators and windowed metrics | Invalid values, constant/small/empty features, game/team/kickoff identity and 30-label/80% coverage gate; existing probabilistic metrics reused |
| `cloud_monitoring.report_run` / `handler` | Explicit report → immutable private report, allowlisted draft and completion | Request/policy/code claim, conditional writes, checked replay; sanitized failure with durable alert attempt and Lambda exception |
| `cloud_monitoring.execution_run` | Approved existing execution ARN → failure evidence/alerts | Reads actual history, including successful Lambda tasks returning failure objects; no workflow start; withheld is not failed |
| `monitor_storage.alert` / `publish` / `completion` | Evidence/artifact bytes → hash-verified immutable alert/report | Exact-key optional probes, conditional publication and readback; conflicting bytes and damaged completed bundles fail |
| `cloud_review.review_run` / `handler` | Exact alert/previous review hashes plus human-attested action → next numbered review | Acknowledge → investigate → close; monotonic time, explicit disposition, simulation isolation, safe replay; no approval or retraining action |
| `monitoring_view.stakeholder` / `render` | Private report → sanitized JSON/HTML draft | Strict public-field allowlist and escaping; omits raw/private identities; no publication |

See the [monitoring contract](monitoring-contract.md),
[runbook](cloud-monitoring-runbook.md) and
[verification summary](archive/verification/cloud-monitoring-verification.md). Seven monitor and four
review invocations verified both handlers in AWS Linux, including immutable
replay, historical application-failure detection, simulated review and the
expected error alarm. The first report was not repeated. Functions are at
concurrency one, but delivery remains disabled and the display private. No genuine
incident was closed or personal investigation attested. Missing labels remain pending; retrospective
holdout evaluation and later outcome windows are distinct.

These are implemented names, not proposed services. Paths are relative to the
repository root. CLI entry points expose `main(argv=None)` and return nonzero on
failure. See the [architecture](architecture.md) for the full flow.

## Ingestion and local storage

| Function | Inputs and outputs | Validation / important failures |
| --- | --- | --- |
| `src.ingestion.cfbd.fetch_games(season, week=None)` | Season and optional week (optional explicit `api_key` and bounded `max_attempts`) → `GamesResponse` containing original bytes, request parameters, retrieval time, HTTP status | Requires an explicit key or the existing environment/project `.env` lookup; validates parameters; bounded HTTP retries, timeout, authentication/rate-limit/server failures are sanitized. Makes real network calls. |
| `src.ingestion.storage.parse_games(raw_response)` | Bytes → list of game objects | Rejects malformed JSON, non-object rows, and non-JSON numeric constants. |
| `coverage_report(records)` | Game objects → field/null/classification/duplicate counts | Describes coverage; does not approve leakage or repair rows. |
| `save_snapshot(result, output_dir=None)` | `GamesResponse` → `(raw_path, manifest_path)` | Preserves bytes, records SHA-256 and coverage; exclusive publication refuses overwrite. Manifest is published last; an orphan raw file is incomplete after failure. |

## Normalization and dataset construction

| Function | Inputs and outputs | Validation / important failures |
| --- | --- | --- |
| `src.features.games.load_snapshot(manifest_path)` | Manifest and sibling raw JSON → `Snapshot(records, source)` | Checks schema, source/request metadata, timestamps, SHA-256, count, coverage, and unapproved status. Missing, tampered, malformed, or mismatched files fail. |
| `normalize_snapshot(manifest_path, output_root=None)` | Verified snapshot → output directory named by snapshot ID | Publishes `games.csv`, `exclusions.json`, `quality_report.json`; excludes non-FBS pairs, quarantines invalid/TBD rows, preserves null uncompleted scores. Conflicting output fails; identical output can be reused. |
| `src.features.dataset.build_dataset(manifest_paths, output_dir, *, allow_retrospective_demo=False, normalized_root=...)` | Exactly one manifest per 2021–2026 season plus normalized artifacts → report and six dataset files | Requires demo acknowledgement, full historical seasons, matching normalized artifacts and hashes. Builds Y−1 aggregates and three explicit predictors; excludes missing histories, inappropriate completion status, or chronology failures. Conflicting outputs fail. |

Dataset files: `train.csv` (2022–2024), `holdout.csv` (2025), `prediction.csv`
(eligible uncompleted 2026 sample), `team_season_aggregates.csv`, `exclusions.json`,
and `dataset_report.json`. The dataset ID is SHA-256 of the canonical identity
(schema version, source metadata/hashes, predictor columns, mode), not just the
prediction rows. Target-game scores form training labels only. The 2021 season supplies
history, not training targets. A new retrieval time/manifest changes identity.

## Training, loading, evaluation, and prediction

| Function | Inputs and outputs | Validation / important failures |
| --- | --- | --- |
| `src.models.baseline.load_dataset(directory, *, allow_retrospective_demo=False)` | Six dataset artifacts → verified report and split arrays/rows | Checks report identity, file hashes, schema, predictor order, flags, seasons, finite features, nonempty train/holdout, and both training labels. |
| `train_baseline(dataset_dir, output_dir, *, allow_retrospective_demo=False)` | Verified dataset → `(metadata, evaluation)` and seven model artifacts | Fits scaler/logistic regression only on training rows; evaluates untouched holdout and constant training home-win rate; serialization must preserve predictions. Nonconvergence, bad input, or conflicting output fails. |
| `load_trusted_model(directory, *, allow_retrospective_demo=False)` | Trusted saved model directory → `(model, metadata)` | Checks versions, schema, model structure and artifact hashes before deserialization. Version mismatch or tampering fails. Hashes do not make untrusted joblib safe. |
| `src.evaluation.metrics.evaluate_probabilities(labels, probabilities)` | Matching binary labels and probabilities → `(scores, calibration)` | Requires nonempty 1-D arrays, binary labels, finite probabilities in [0, 1]. Computes Brier score, log loss, accuracy at 0.5, and ten descriptive bins. |
| `src.models.predict.predict_saved_sample(model_dir, dataset_dir, output_dir, *, allow_retrospective_demo=False)` | Reloaded model + exact verified training-run dataset → report and three prediction artifacts | Requires matching dataset ID and report hash; refuses mismatches/conflicting output. Writes `predictions.csv`, `prediction_report.json`, `exclusions.json`. |
| `predict_vector(model, values)` | Loaded model + ordered dict of the three named predictors → hypothetical home/away probabilities and status | Enforces feature names/order, finite values and valid feature domains; probability is binary classification output, not a predicted score. |

Model artifacts: `model.joblib`, `model_metadata.json`, `evaluation.json`,
`calibration.json`, `holdout_predictions.csv`, `sample_predictions.csv`,
`exclusions.json`. The home and away probabilities sum to one. All model/dataset
paths retain retrospective/unapproved flags and require explicit demo consent.

## S3 transfers

`src.ingestion.s3_storage.configuration()` reads local nonsecret S3 settings;
`make_client(region=None, profile=None)` creates the SDK client. These are not
used by the synthetic example. `S3Store(client, bucket, prefix)` validates the
bucket/prefix. Its existing `_private_bucket()` check requires all four Block
Public Access controls before transfers; it changes no settings.

| Method | Inputs and outputs | Validation / important failures |
| --- | --- | --- |
| `upload_raw(manifest_path)` | Verified local raw/manifest pair → S3 receipt | Uses `<prefix>/raw/cfbd/games/season=<year>/`; identical objects are reused, conflicting objects refused. Conditional writes and readback protect integrity. |
| `upload_dataset(directory, *, allow_retrospective_demo=False)` | Verified dataset → S3 receipt | Uses dataset-ID-specific prefix; uploads six artifacts with report as completion marker. Demo flag and private-bucket check required. |
| `download_dataset(identifier, output_dir, *, allow_retrospective_demo=False)` | S3 dataset ID → verified local files and receipt | Verifies SHA-256 and dataset semantics before publication. Missing object, tampering, invalid ID, access error, or conflicting local output fails. Files are downloaded, not streamed into training. |
| `download_raw(season, manifest_name, output_dir)` | S3 season/manifest name → local manifest path | Verifies the manifest and referenced raw bytes with `load_snapshot` before publication. Unsafe names, missing objects, hash mismatch, or output conflict fails. |

AWS exceptions are sanitized; no permissions or bucket policies are modified.
S3 stores data, not a hosted model. The assignment's offline checks do not
establish current AWS connectivity.

## Orchestration and examples

`cloud_weekly.WeeklyStore` binds the approved original training/model references
and isolates weekly artifacts. `checked_stage(store, base)` loads a completion
and verifies each referenced hash; `publish_stage(store, base, artifacts, facts)`
publishes immutable artifacts before its completion. `advance(event, store,
invoke_capture)` performs one missing stage and returns `pending`, or a verified
withheld completion; validation/stage exceptions become `state=failed` objects,
so orchestration must inspect state rather than Lambda Errors alone. See the
[weekly contract](weekly-cloud-contract.md). Existing inline docstring omissions
are listed in the [complete class reference](class-reference.md), with provenance
compatibility constraints rather than casual changes to hashed producer bytes.

New PM-08 **local candidates**, not deployed integrations:

- `managed_training.run(dataset_dir, model_dir, attempt_file, dataset_id,
  report_sha256, *, allow_retrospective_demo=False)` verifies pinned File-channel
  data and a fresh exclusive attempt/output, then delegates to `train_baseline`.
  Failed identity, consumed attempt or nonempty output refuses a fit. It neither
  changes the protected model nor creates a trusted cloud-modeling receipt.
- `public_monitoring.build_view(report_bytes, expected_sha256)` extracts only
  validated dated scalars from a verified report; `render(view)` validates the
  fixed schema and emits escaped static HTML. Private fields are not copied;
  unknown states/fields, invalid measurements or changed safeguards fail. No
  upload, current-health claim or recurring delivery occurs.

- `src.pipeline.week_refresh.discover_history(root)` reads the **local** reference
  dataset report and finds its five 2021–2025 manifest paths.
  `history_sources(report)` extracts the expected history metadata;
  `verify_history(paths, expected=None)` validates the exact season set, complete
  seasons, raw hashes, and expected source identity when provided.
- `download_history(store, directory, reference_dataset_id=...)` reads the
  reference dataset **from S3**, downloads five raw snapshots, then verifies them
  against that report. The notebook's Step 2b uses these downloaded manifests;
  its setup does not require a local raw-history copy.
- `week_refresh.main` validates season/week/tag, demo consent, bucket/prefix,
  output paths, history and key presence before requests. `run(store, week, tag,
  history, *, root=None, extra_args=())` executes private-bucket preflight,
  fetch/save, raw upload, normalization, dataset build and upload. Errors name
  their stage; output includes the next `s3_demo` command. The CLI defaults to
  local history; it does not automatically use the notebook's S3 history path.
- `src.pipeline.s3_demo.run(store, dataset_id, run_dir, *,
  allow_retrospective_demo=False, vector=None)` downloads/verifies, trains locally,
  predicts the saved sample, and optionally predicts a vector. `main` refuses
  unsafe inputs before client creation. Download/training identity mismatch,
  invalid directory, or stage failure stops the chain.
- `src.pipeline.notebook_views` formats tables and messages and provides the
  notebook's stage/error context. It does not implement another model.
- `bin/synthetic_demo.py:run` generates fixed fictional fixtures and chains
  `normalize_snapshot`, `build_dataset`, `train_baseline`,
  `predict_saved_sample`, `load_trusted_model`, and `predict_vector`. It requires
  a new ignored output directory and explicit retrospective consent. Synthetic
  compatibility manifests are labeled as simulations, never real API evidence.

The fixed Week 5 sample is historical. Fetching it again can remove completed
rows from prediction eligibility and cannot reproduce the September snapshot.
Use saved artifacts for historical reproduction, and treat prior rehearsal
counts as dated observations rather than guarantees for a fresh request.

## Cloud capture (PM-02C; deployed and verified)

- `src.pipeline.run_contract.validate(event)` checks version, season, optional
  week and token before external calls; returns the canonical request, token
  hash and request hash. Unknown fields, secrets in extra fields, invalid types
  and unsafe tokens fail without exposing the event.
- `src.pipeline.cloud_ingestion.handler(event, context)` validates deployment
  settings, uses execution-role S3/Secrets Manager clients, and returns a
  structured safe receipt. It never loads `.env`, accepts raw event data, or
  executes the model. One configured secret contains the API key only.
- `capture_run(event, store, get_secret, *, fetch=fetch_games, clock=now)` performs
  private-bucket preflight, atomic S3 token claim, at most one HTTP attempt, a
  durable capture checkpoint, and the existing `S3Store.upload_raw` flow. It
  verifies both final objects before publishing success. All injectable
  dependencies support offline tests; none are supplied through event payloads.
- `src.pipeline.retrying_ingestion.handler(event, context)` is the deployed entry
  point since December 27, 2026 (UTC); see "Hardening" in the [weekly runbook](weekly-cloud-runbook.md).
  It runs the same checks and the unchanged `capture_run`, but its fetch allows up to
  two HTTP attempts and logs one line with the outcome, elapsed seconds and a safe
  failure reason. It is packaged only in the ingestion ZIP.
- `CloudS3Store._get` resolves optional absence with an exact-key, one-result
  prefix-scoped list probe. Listing and GET denials remain errors; it does not
  convert 403 to absence or change the original CLI store.
- `create_once` uses `IfNoneMatch="*"`; 412 means another claim won, whereas
  409/timeouts are ambiguous failures, never unconditional retries. Claim/capture
  receipts and source objects cannot be overwritten.
- `unpack_capture` runs the existing snapshot verifier on recovered cloud-temp
  files; `verified_facts` reads back the final raw/manifest bytes. Completed-token
  replay verifies those facts and the receipt without fetching or reading a key.
- `bin/package_cloud_ingestion.py` builds only the allowlisted source and pinned
  ingestion dependency closure for Python 3.14/Linux x86_64. Dataset/model imports
  in `S3Store` are lazy, keeping the raw-transfer path lightweight. No project-wide
  dependency versions or model behavior were changed.

Requests, durable states, interruption limits, permissions and command references
are in the [cloud ingestion runbook](cloud-ingestion-runbook.md). The
[sanitized verification summary](archive/verification/cloud-ingestion-verification.md) records the
November 20 AWS Linux capture, replay and conflict checks.
Athena, cloud training/inference, scheduling and monitoring are not implemented
by these functions.

## Stakeholder explanation and moneyline comparison (PM-07A)

PM-07B adds local `market_mapping.build_event_map(predictions, markets,
bookmaker='draftkings', aliases=None)` for deterministic exact orientation/kickoff
mapping and explicit rejection evidence. Reviewed literal aliases bind team IDs;
no fuzzy inference, provider request or model execution occurs. The separate
`bin/enter_market_secret.py` requires future creation approval, the expected
account and real hidden Terminal input; it refuses echo fallback and never
updates an existing secret. See the [paired-capture procedure](sportsbook-verification-runbook.md)
for fixed cutoff, request tokens, response bindings and unresolved access.

The explanation handler and unconfigured-market guard executed successfully in
AWS Linux. One genuine Bedrock response, immutable replay and source/conflict
refusals passed; actual usage was 257 input and 42 output tokens. Real market
capture/comparison was later verified in PM-07C on five shared games, with one
credit consumed and outcomes pending; see the [record](sportsbook-verification.md).
Access is now scoped to one secret, with no recurring execution approval. Offline tests and
template/IAM checks cover the remaining implementation. The
[contract](stakeholder-insights-contract.md), [runbook](cloud-stakeholder-runbook.md)
and [verification record](archive/verification/cloud-stakeholder-verification.md) state the access,
timing, replay and publication limits.

| Implemented function | Inputs → outputs | Important validation / failure conditions |
| --- | --- | --- |
| `insights_contract.validate(event)` | Exact versioned explain/capture/benchmark event → canonical request | Explicit demo consent, stable token, hashed references, bounded dates, fixed bookmaker and explicit unique event/team IDs; no prompt/key/unknown fields |
| `cloud_explanation.verified_facts(store, ref)` | Monitoring completion/report hashes → sanitized fact catalog | Checks producer implementation, claim, all artifacts and unchanged flags; no unrestricted source text is sent |
| `explanation_facts.catalog(report)` / `validate_selection(text, facts)` | Verified scalars → exact fact sentences; bounded provider selection → ordered sentences | Unknown/nonfinite facts, unsupported output fields, duplicate IDs, missing mandatory limits/status/performance or unavailable measurements presented as numbers fail |
| `cloud_explanation.provider_call(client, facts)` / `run(event, store, client)` | Allowlisted facts → bounded real Converse response → private artifacts/completion | Fixed direct regional model, single attempt, byte/token/time limits, usage and response validation; invalid/provider failure means explanation unavailable, never fabricated prose |
| `odds.fetch_moneylines(request, api_key)` / `manifest(response)` | Bounded current NCAAF request and in-memory credential → exact bytes and receipt | One HTTPS attempt, no redirects/retries/history endpoint; bounded response; no key, URL or error-body disclosure |
| `markets.implied(price, odds_format)` / `fair_probabilities(home, away, odds_format)` | Finite American/decimal prices → implied and proportional two-way probabilities | Rejects unsupported/nonfinite prices; retains overround and complementary probabilities; no betting-return claim |
| `markets.normalize(raw, manifest)` | Hash-bound current response → market rows and exclusions | Exact event/bookmaker/team identities, two-way matching outcomes and market-level timestamps; duplicate/malformed/untimestamped rows excluded |
| `markets.compare(predictions, markets, event_map, bookmaker, forecast_cutoff, model_observed_at, market_observed_at, as_of, windows, outcomes)` | Verified saved predictions, explicit mappings and timed markets → coverage, differences, paired evaluation | Fixed shared cohort; retrieval/update/model observation before original cutoff before kickoff; current odds cannot backfill old forecasts; missing labels/coverage leave metrics unavailable |
| `cloud_benchmark.capture(request, store, get_key, fetch=...)` / `market_input(store, reference)` | Fixed request → immutable raw/manifest/normalized artifacts; explicit capture → independently verified rows | Secret refusal before HTTP; at-most-once capture; validates producer claim, hashes and repeated normalization before comparison |
| `cloud_benchmark.benchmark(request, store)` | Pinned weekly/model/market/outcome references → private comparison artifacts | Reuses monitor source/model verification and later-outcome checks; `HeadObject` supplies recorded prediction observation time; never fits/reloads/scores the model |
| `cloud_explanation.handler` / `cloud_benchmark.handler` | Private Lambda event and reviewed environment → safe result | Rejects unapproved model/configuration and missing market-secret configuration; no public endpoint, predecessor invocation or approval action |
| `InsightsStore`, `claim`, `external_once`, `replay` | Scoped S3 client, request identity and callback → immutable attempt/checkpoint/completion | Four public-access blocks, exact-key max-one probes, conditional writes; code/request conflict and access denial fail; ambiguous attempt cannot refetch; completed replay verifies hashes |
| `bin/package_cloud_stakeholder.py` | New ignored output and pinned dependency directory → reviewed ZIP | Reuses predecessor packager, allowlists 39 project files, validates eight-resource template and refuses overwrite |

## Managed-training candidate and native trust bridge

These are prepared/tested locally, not deployed. See
[PM-09A evidence and gates](archive/verification/managed-training-readiness.md).

- `managed_contract.TrainingSpec`, `build_training_request`, policy builders and
  `validate_request` pin the six-file File channel, image, single CPU job and
  fresh output namespace. `submit_once` requires the exact approved hash and
  one-attempt client, durably consumes its directory before one API call and
  refuses replacement filenames after ambiguous outcomes. Importing it never
  creates a client or submits work.
- `managed_training.main` accepts SageMaker's appended `train` argument, handles
  SIGTERM, records sanitized failure and emits a completion only after the
  unchanged baseline succeeds; `run` keeps its exclusive fit-attempt guard.
- `managed_lineage.build_verified_receipt` verifies externally approved native
  job evidence and bounded archive contents without deserializing.
  `load_verified_model` checks the independently pinned receipt, producer,
  runtime, input and output hashes before the existing trusted baseline loader.
  `infer` reuses saved/vector prediction and checks saved CSV equality.
- `managed_inference.run` is the new wrapper's dependency-injected read-only S3
  path. `handler` binds approved keys/hash from protected configuration and
  rejects bad pins/vectors before AWS access. No old training claim/model is
  replaced; supporting the new origin in weekly scoring is outside this slice.
