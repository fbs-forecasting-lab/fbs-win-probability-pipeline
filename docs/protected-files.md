# Protected files

These 20 files are part of a stored identity. The code reads their exact bytes and hashes them, so
changing one, even a comment, changes that identity. Do not edit them as part of ordinary work.

`tests/test_protected_files.py` fails if a listed file changes, or if the code's own identity lists
name a file that is missing here.

## What each identity protects

| Identity | Calculated by | What a changed file does |
| --- | --- | --- |
| model | `model_contract.implementation_hash()` | The approved model no longer verifies, so scoring stops until a new reviewed bridge record exists |
| weekly | `weekly_contract.implementation_hash()` | New runs get a new identity, and monitoring can no longer verify runs stored before the change |
| preparation | `preparation_contract.implementation_hash()` | The preparation check stops, because the bytes no longer match its reviewed record |

The weekly identity includes the model identity, so every model file affects both.

## Files

| File | Identities | What it does | SHA-256 |
| --- | --- | --- | --- |
| `src/pipeline/model_contract.py` | model, weekly | Defines the model identity: which files, versions and request fields are hashed | `9bae51d0a41f41e7036aec9334aa7d577d5db9ec4a645b5d6933f63c4ca0bc75` |
| `src/pipeline/cloud_modeling.py` | model, weekly | Trains, stores, verifies and loads the approved model | `61be29bda15d2011d073e333c27b3f85784a4ea47abff72a9c298364633cd543` |
| `src/models/baseline.py` | model, weekly | Builds model features, fits the model and turns scores into probabilities | `601f0ae57b23d9ae81e58a6f5b2d1ddf7ddcf687369a13f1d0d2f41d73161b90` |
| `src/models/predict.py` | model, weekly | Scores a saved dataset with a reloaded model | `1ff3c765995c2c87cc49986b671d992557d1d77d206a874b56d2c6b274e4a32f` |
| `src/evaluation/metrics.py` | model, weekly | Computes the holdout metrics stored with the model | `17289af328329acd2bbf8325ba1233d7d99db61840aa454414225348e3f470e5` |
| `src/features/dataset.py` | model, weekly, preparation | Builds the training, holdout and prediction rows from normalized games | `4b19a4e1c613d63cdf9f7409b51bb8ed8b9e38546d105e5f98f9f213b5130f5e` |
| `src/features/games.py` | model, weekly, preparation | Verifies and normalizes each CFBD snapshot | `e1327098fb071d18833ecd7628dfa79da78032dddd076c63e1e28a80e3617ec1` |
| `src/ingestion/s3_storage.py` | model, weekly, preparation | Moves snapshots and datasets to and from S3 with hash checks | `787bfe1021c3c56603a6aca740698ced4379a2aad6f3872fb27cdee458f82725` |
| `src/ingestion/storage.py` | model, weekly, preparation | Writes and names raw snapshots and manifests | `ebb9360df0fed7c4a8195903326ba3c9f64f89f028228dd02b7d32487381f945` |
| `src/pipeline/run_contract.py` | model, weekly, preparation | Provides the hashing, encoding and capture request rules every identity uses | `07e2d9aa08d0f8419266a907b18e49069185ebc0a4fbf87c661c4238cd18edb5` |
| `src/pipeline/weekly_contract.py` | weekly | Defines the weekly run identity and the game eligibility rules | `bb9431a50b7e71e7e33a94390b7d5773052f70301d56dbdecea7ae6a837cdb51` |
| `src/pipeline/cloud_weekly.py` | weekly | Runs the weekly stages and writes their stored results | `898dc32cce377eff225ccb002b67452c1b32ecd5a9126d702bcc046b1878fb9d` |
| `src/pipeline/cloud_ingestion.py` | weekly, preparation | Claims a capture token and stores the CFBD response | `745af5a2b602556b8348f73ab4dac02c80569bdf6d1a3eed6696ed16ee14d3d2` |
| `src/pipeline/cloud_preparation.py` | weekly, preparation | Checks capture origins and the Athena preparation | `02f95cee15892b781f2c91bc285a43841003c9c7c7a2a298df1a540dc61f699d` |
| `src/pipeline/preparation_contract.py` | weekly, preparation | Defines the preparation identity | `58621668dbd72fb7acd6e0a140ba4e4cdf6de254f762d3dd73e8c092b97a04a2` |
| `src/ingestion/cfbd.py` | weekly | Requests the games from CFBD | `5857bee61b3ae3ba856554873fef14e38eff057d20888e6db0540d2e37c0f264` |
| `src/pipeline/model_bridge.py` | weekly | Lets the approved model keep its original identity after reviewed edits | `dea231c2b93f8570fd8fce4d5c64be232d1a229d8335b7d489fd4c155df6cd09` |
| `src/pipeline/model_identity_bridge_v1.json` | weekly | Holds the reviewed hashes that `model_bridge.py` accepts, itself pinned by hash | `b079cdba86c879a4bae1d67ccf6c14cafb214942094557ccab52c5883a83ab03` |
| `src/pipeline/preparation_identity_v2.json` | weekly, preparation | Holds the reviewed hashes that `preparation_contract.py` accepts | `d6fc285cac7b3adf323df2bdbda43ded236d898cecc06ec6b4386d53ca9d2489` |
| `src/pipeline/prior_season_features.sql` | preparation | Calculates the prior-season features that must match the Python dataset | `3fdc01a5f896cc91d47b3a845b7dfac1be7f42006234a021ae034047d76ce94b` |

## Changing behavior without editing them

Add a new entry module that wraps the protected code, and package it only where it is needed.
`src/pipeline/registered_weekly.py` and `src/pipeline/retrying_ingestion.py` do this.

If a protected file really must change, treat it as its own reviewed change. It needs a new model
bridge record or preparation record, a plan for the runs already stored, and new hashes in this table.

## Files that are not on this list

- `monitor_contract.implementation_hash()` and `insights_contract.implementation_hash()` also hash
  source files (the monitoring and stakeholder modules). They identify monitoring and stakeholder
  output only. Changing those files gives new reports a new hash and does not affect the model, a
  weekly run or a stored capture.
- `src/pipeline/preparation_identity_v1.json` is the earlier preparation record. Only a test reads it.
