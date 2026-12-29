# Notebooks

Demonstration notebooks. Both call the tested code in `src/`, and both are saved without outputs.

| Notebook | What it does | What it needs |
| --- | --- | --- |
| [`initial_demo.ipynb`](initial_demo.ipynb) | Runs the first version of the pipeline step by step for 2026 Week 5: requests the schedule, stores it in S3, builds the dataset, then trains, tests and predicts on your computer. Week 5 is now a historical sample. See the [walkthrough](../docs/archive/course/initial-demo-walkthrough.md). | A CFBD API key and access to the project's private S3 bucket |
| [`demo/weekly_cloud_demo.ipynb`](demo/weekly_cloud_demo.ipynb) | Started one Week 14 run of the weekly pipeline in AWS, watched each stage and showed the forecasts it stored. It is kept as a record of the demo on November 30, 2026, and could start a live run only from November 30 to December 7. Leave `RUN_LIVE = False`: the rehearsal still works but sends nothing to AWS. See the [runbook](../docs/weekly-cloud-runbook.md#demo-notebook). | The S3 settings in `.env`, even for a rehearsal |

To try the pipeline without any accounts, use the [offline example](../bin/README.md) instead.

Reusable logic belongs in the matching module under `src/`, not in a notebook.
