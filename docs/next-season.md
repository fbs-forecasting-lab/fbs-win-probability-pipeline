# Ideas for next season

## More data sources for the model

From [issue #4](https://github.com/fbs-forecasting-lab/fbs-win-probability-pipeline/issues/4).

The model uses only last season's game results and home field. We didn't look into other sources this season. Before adding any:

- List the CFBD endpoints for team performance, rankings, and player or injury information, with their seasons covered, access level and cost.
- Check when each value is published. Only use it if it was available before the forecast cutoff.
- Choose a backup source for each required field CFBD doesn't have, or decide to go without it.
- Compare any new version with the current model on the same games before switching.
