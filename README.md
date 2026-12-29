# FBS Win Probability Pipeline

[![Tests](https://github.com/fbs-forecasting-lab/fbs-win-probability-pipeline/actions/workflows/tests.yml/badge.svg?branch=main)](https://github.com/fbs-forecasting-lab/fbs-win-probability-pipeline/actions/workflows/tests.yml)

A serverless AWS pipeline that forecasts college football games. It collects game data, estimates each home team's chance of winning, saves the forecast before kickoff, and then grades itself against the final score.

**See it live:** [dashboard](https://hamptonabbott.com/projects/fbs-win-probability/dashboard/) · [case study](https://hamptonabbott.com/projects/fbs-win-probability/)

It has run on a schedule since November 30, 2026, and is set to continue through the national championship on January 25, 2027.

**Built with:** Python · scikit-learn · AWS Lambda, Step Functions, EventBridge Scheduler, S3, SageMaker Model Registry, API Gateway, SNS, CloudWatch and CloudFormation

## At a glance

- **Runs on its own.** Forecasts run on a schedule, and results are collected and scored every day.
- **Forecasts are locked in early.** Only forecasts stored before kickoff are scored, and their files are checked against recorded SHA-256 hashes.
- **A person stays in charge.** Scheduled runs use only a model version approved in SageMaker Model Registry. New drift and performance alerts are emailed for review, and the model never retrains itself.
- **Results are [public](https://hamptonabbott.com/projects/fbs-win-probability/dashboard/), good or bad.** A read-only API serves the saved forecasts and scores next to a simple baseline.
- **Tested offline.** More than 650 tests run without AWS credentials or a network connection.

## Results

The baseline gives every game the same home-win probability, taken from the training seasons, so it always picks the home team. Brier score and log loss measure how good the probabilities are, and lower is better.

**Holdout test:** trained on 2,194 games from 2022–2024, then tested on 740 games from 2025 that the model had never seen.

| | Model | Baseline |
| --- | ---: | ---: |
| Accuracy | **66.5%** | 59.2% |
| Brier score | **0.211** | 0.242 |
| Log loss | **0.610** | 0.676 |

**Live 2026 forecasts:** 97 games scored from Week 13 through December 28, 2026, taken from the project's public API. The [live dashboard](https://hamptonabbott.com/projects/fbs-win-probability/dashboard/) has the current numbers.

| | Model | Baseline |
| --- | ---: | ---: |
| Accuracy | **59.8%** | 56.7% |
| Brier score | **0.237** | 0.246 |
| Log loss | **0.666** | 0.685 |

The live lead comes from Week 13. In the 31 games scored since then, the baseline picked 19 winners and the model picked 15. That is a small sample, but it fits a known limit: the model relies on last season's results and doesn't learn from the current one.

The Week 13 numbers use each game's latest forecast stored before kickoff. A stricter test, with its rules set before the games were played, is in the [Week 13 results](docs/week13-results.md).

## How it works

<img src="docs/images/how-it-works.png" width="640" alt="How the pipeline works. Forecast path: a schedule starts the planner, which requires one approved model version and then starts the forecast run. Grading path: a daily schedule starts the job that scores results. Both collect game data from the College Football Data API and save to a private S3 bucket. The read-only API and the checks that send email alerts read from that bucket.">

1. **Plan.** A schedule starts the planner, which stops unless exactly one model version is approved.
2. **Collect.** The pipeline fetches the week's games and stores the original response with its hash.
3. **Forecast.** It builds the features, scores the eligible games and saves the forecasts before they kick off.
4. **Check.** Each run is checked for data quality and drift. Alerts go to a person by email.
5. **Grade.** A daily job collects final scores and compares every forecast with the baseline.
6. **Share.** The API serves the saved results. It never runs the model on request.

More detail: [weekly pipeline runbook](docs/weekly-cloud-runbook.md) · [public API](docs/public-api.md) · [monitoring](docs/monitoring-contract.md)

## The model

It's a logistic regression with three inputs, kept simple on purpose so the work could focus on a reliable pipeline:

| Input | Meaning |
| --- | --- |
| Win percentage difference | Home team minus away team, last season |
| Scoring margin difference | Home team minus away team, average points per game last season |
| Home field | 1 for a home game, 0 at a neutral site |

A separate SageMaker training job reproduced the model, with every prediction checked matching to four decimal places. See the [model card](docs/model-card.md) and [data dictionary](docs/data-dictionary.md).

## Limits

- **It's a demonstration.** Don't use it for betting or other real decisions.
- **It doesn't see this season.** Injuries, transfers, coaching changes and current form aren't in the model.
- **Some games are skipped.** A team without results from last season can't be forecast.
- **Historical timing can't be proven.** Live forecasts must be stored before kickoff to count, but there is no record of when each past data point was first published. The code labels the training data as retrospective for that reason. See the [data leakage policy](docs/data-leakage-policy.md).

## Try it

You need **Python 3.14**. The example uses fictional teams and scores, so it needs no API key, AWS account or download beyond the packages.

```bash
git clone https://github.com/fbs-forecasting-lab/fbs-win-probability-pipeline.git
cd fbs-win-probability-pipeline
python3.14 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -B bin/synthetic_demo.py --run-dir data/processed/synthetic-demo --allow-retrospective-demo
```

It builds the features, trains and tests the model, and prints a summary in a few seconds. Existing results are never overwritten, so use a new folder name, such as `synthetic-demo-2`, to run it again.

Run the tests:

```bash
.venv/bin/python -B -m unittest discover -s tests
```

They also run automatically on GitHub after every push.

On Windows, create the environment with `py -3.14 -m venv .venv` and use `.venv\Scripts\python.exe` in place of `.venv/bin/python`.

## Find your way around

| Folder | What's inside |
| --- | --- |
| [`src/`](src) | Ingestion, features, model, evaluation and the cloud pipeline |
| [`infra/`](infra) | CloudFormation templates for each part of the AWS setup |
| [`tests/`](tests) | Offline tests with made-up data and simulated AWS services |
| [`bin/`](bin/README.md) | The example above and the deployment packaging scripts |
| [`docs/`](docs) | Design, runbooks, model card and verification records |
| [`notebooks/`](notebooks/README.md) | Demonstration notebooks |

## Team

This began as a four-person project for DTSC 3601/3602 at UNC Charlotte, by **Hampton Abbott, Dharm Patel, Josh Livengood and Sarah Asianut Okwalinga**. Hampton led the software development and continues to maintain the project.

Questions are welcome. You can reach Hampton through [hamptonabbott.com](https://hamptonabbott.com).

## License and data

The code and documentation are available under the [MIT License](LICENSE). Game data comes from [CollegeFootballData.com](https://collegefootballdata.com) and isn't included here or covered by that license.
