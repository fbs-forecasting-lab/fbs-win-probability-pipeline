# Ideas for next season

## Get the pipeline ready for 2027

From [#29](https://github.com/fbs-forecasting-lab/fbs-win-probability-pipeline/issues/29).

- Let the pipeline accept a new season. The season years and the results job's dates are fixed in the code for 2026.
- Decide which seasons to train and test on, then get a new model version approved.
- Set new forecast and results schedules. The current ones end in late January 2027.

## Improve the model

From [#28](https://github.com/fbs-forecasting-lab/fbs-win-probability-pipeline/issues/28) and [#29](https://github.com/fbs-forecasting-lab/fbs-win-probability-pipeline/issues/29).

- Test features from the current season, using only games finished before each forecast.
- Choose the validation and final test seasons before comparing models. Don't tune on the 2025 results.
- Add uncertainty ranges, and results by time of season and team group.
- Check whether the probabilities need calibration, and write down the decision.
- Consider weather and more complex models only if the simpler changes help.

## Compare with sportsbooks

From [#7](https://github.com/fbs-forecasting-lab/fbs-win-probability-pipeline/issues/7) and [#31](https://github.com/fbs-forecasting-lab/fbs-win-probability-pipeline/issues/31).

- Collect odds before the cutoff each week. The capture and matching code already exists, but it isn't scheduled.
- Score the model and the sportsbook on the same games once at least 30 have final scores.

## Extend the daily results

From [#31](https://github.com/fbs-forecasting-lab/fbs-win-probability-pipeline/issues/31).

- Add calibration checks to the daily scoring job.

## More data sources for the model

From [issue #4](https://github.com/fbs-forecasting-lab/fbs-win-probability-pipeline/issues/4).

The model uses only last season's game results and home field. We didn't look into other sources this season. Before adding any:

- List the CFBD endpoints for team performance, rankings, and player or injury information, with their seasons covered, access level and cost.
- Check when each value is published. Only use it if it was available before the forecast cutoff.
- Choose a backup source for each required field CFBD doesn't have, or decide to go without it.
- Compare any new version with the current model on the same games before switching.
