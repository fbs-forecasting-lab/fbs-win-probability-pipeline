# Ideas for next season

## Get the pipeline ready for 2027

- Let the pipeline accept a new season. The season years and the results job's dates are fixed in the code for 2026.
- Decide which seasons to train and test on, then get a new model version approved.
- Set new forecast and results schedules. The current ones end in late January 2027.

## Improve the model

- Test features from the current season, using only games finished before each forecast.
- Adjust for opponent strength. Scoring margin counts the same against any FBS opponent, so a team with a hard schedule can look weaker than it is. Example: for the 2026 Birmingham Bowl, the model gave East Carolina a 64.2% chance against South Carolina, based only on 2025 results. East Carolina's average margin that season was about 11 points better, but South Carolina played an SEC schedule.
- Train the model in SageMaker. This season's live model was trained in Lambda, and a separate SageMaker job reproduced it. For 2027, train the new model in SageMaker, register it in the Model Registry for approval, and keep scoring in Lambda. This means updating the scoring code and its protected files, so do it in the offseason and finish before the AWS credits expire on August 25, 2027.
- Choose the validation and final test seasons before comparing models. Don't tune on the 2025 results.
- Add uncertainty ranges, and results by time of season and team group.
- Check whether the probabilities need calibration, and write down the decision.
- Consider weather and more complex models only if the simpler changes help.

## Compare with sportsbooks

- Collect odds before the cutoff each week. The capture and matching code already exists, but it isn't scheduled.
- Score the model and the sportsbook on the same games once at least 30 have final scores.

## Extend the daily results

- Add calibration checks to the daily scoring job.

## More data sources for the model

The model uses only last season's game results and home field. Other sources weren't tested as model inputs this season. Before adding any:

- List the CFBD endpoints for team performance, rankings, and player or injury information, with their seasons covered, access level and cost.
- Check when each value is published. Only use it if it was available before the forecast cutoff.
- Choose a backup source for each required field CFBD doesn't have, or decide to go without it.
- Compare any new version with the current model on the same games before switching.
