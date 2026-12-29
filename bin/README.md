# Runnable examples

From the repository root, after installing `requirements.txt` in Python 3.14:

```bash
.venv/bin/python -B bin/synthetic_demo.py --run-dir data/processed/synthetic-demo --allow-retrospective-demo
```

`synthetic_demo.py` makes deterministic fictional snapshots, then calls the real
normalization, dataset, baseline, and prediction functions. It never requests
API data, loads `.env`, or uses AWS. The six fixtures use the existing
CFBD wire schema solely for compatibility; their source/HTTP metadata is
simulated, and their provenance explicitly labels them synthetic.

The 36 fictional games are split by season:

- 2021: 6 games, used only as history for the first prior-season features
- 2022–2024: 18 training rows
- 2025: 6 holdout rows
- 2026: 6 prediction rows

The run creates these files beneath `data/processed/synthetic-demo/`:

| Path | Contents |
| --- | --- |
| `SYNTHETIC.txt`, `synthetic_summary.json` | Synthetic-data notice and run summary |
| `raw/season=YYYY/` | Six fictional games and a hash-verified manifest per season |
| `normalized/<snapshot_id>/` | `games.csv`, `exclusions.json`, `quality_report.json` |
| `dataset/` | `train.csv`, `holdout.csv`, `prediction.csv`, `team_season_aggregates.csv`, `exclusions.json`, `dataset_report.json` |
| `model/` | `model.joblib`, `model_metadata.json`, `evaluation.json`, `calibration.json`, `holdout_predictions.csv`, `sample_predictions.csv`, `exclusions.json` |
| `predictions/` | `predictions.csv`, `prediction_report.json`, `exclusions.json` |

Outputs must be in a new directory beneath `data/processed/`; existing paths and
symlink paths are refused. Results stay ignored by Git. Pick a different run
name to repeat the example. Synthetic metrics do not estimate real-world skill.
