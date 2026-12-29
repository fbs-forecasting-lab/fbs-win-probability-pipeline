# Documentation guide

New here? Read the [project README](../README.md) first, then the documents under "Start here". Everything else is reference material you can open when you need it.

Some runbooks combine current instructions with dated records of how each part was first deployed. When the two disagree, follow the [weekly pipeline runbook](weekly-cloud-runbook.md).

## Start here

| Document | What it covers |
| --- | --- |
| [Architecture](architecture.md) | How the parts fit together, from collecting games to storing forecasts |
| [Code reading guide](code-reading-guide.md) | Which functions to read, and in what order |
| [Model card](model-card.md) | What the model uses, how it was trained and tested, and its limits |
| [Week 13 results](week13-results.md) | How the forecasts did against final scores, under rules set before the games |

## Running the live system

| Document | What it covers |
| --- | --- |
| [Weekly pipeline runbook](weekly-cloud-runbook.md) | The main operating guide: schedules, stopping a run, alerts, daily results, model approval and deployments |
| [Public API](public-api.md) | The read-only address that serves forecasts and results, and what each field means |
| [Protected files](protected-files.md) | The 20 files that must not be edited casually, and what breaks if they change |

## Runbooks for each part

| Document | What it covers |
| --- | --- |
| [Data collection](cloud-ingestion-runbook.md) | Fetching games from the data provider, storing them and recovering from a failed request |
| [Data preparation](cloud-preparation-runbook.md) | Building the training data in AWS and checking it against a database query |
| [Model training and prediction](cloud-modeling-runbook.md) | Training the model in AWS, loading it safely and stopping its functions |
| [Monitoring](cloud-monitoring-runbook.md) | The first monitoring deployment, and how to stop the monitoring and review functions |
| [Written summaries and sportsbook comparison](cloud-stakeholder-runbook.md) | Deploying these two optional functions, and how to stop them |
| [Sportsbook data capture](sportsbook-verification-runbook.md) | Storing the odds provider's key and making one matched comparison |
| [Public monitoring page](monitoring-publication-review.md) | How the saved demonstration page was published in November 2026; it was taken down on December 29, 2026, when the live dashboard replaced it |

## Data and model rules

| Document | What it covers |
| --- | --- |
| [Data dictionary](data-dictionary.md) | The columns in the game tables and the model's dataset |
| [Data leakage policy](data-leakage-policy.md) | How the project keeps information from after kickoff out of its forecasts |
| [Weekly run rules](weekly-cloud-contract.md) | What a weekly run must be given, what it checks and what it stores |
| [Monitoring rules](monitoring-contract.md) | What is measured, when a warning is raised and how a person reviews it |
| [Summary and sportsbook rules](stakeholder-insights-contract.md) | What the written summary may say, and how games are matched to betting odds |

## Code reference

| Document | What it covers |
| --- | --- |
| [Major functions](major-functions.md) | The main functions, with their inputs, outputs and failure rules |
| [Classes](class-reference.md) | The classes as of November 2026, where each one lives and what it does; newer ones are not listed |

## Evidence and sources

| Document | What it covers |
| --- | --- |
| [Week 13 plan](week13-update.md) | The forecasts and scoring rules fixed before the Week 13 games |
| [SageMaker training check](managed-training-verification.md) | How a separate AWS training job reproduced the model |
| [Sportsbook comparison check](sportsbook-verification.md) | One comparison with real betting odds, covering five games |
| [Research references](research-references.md) | The papers and technical sources behind the design |

## Future work

| Document | What it covers |
| --- | --- |
| [Ideas for next season](next-season.md) | What to do before the 2027 season, and ways to improve the model |

## Older records

The [archive](archive/README.md) holds course documents and early test records. They are kept for reference and may be out of date.
