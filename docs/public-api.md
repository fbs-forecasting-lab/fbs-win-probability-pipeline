# Public dashboard API

One read-only endpoint serves a fixed, curated summary of the pipeline's 2026 forecasts and
results for the portfolio website. It has been live since December 22, 2026; see the
[deployment record](weekly-cloud-runbook.md#deployment-record-public-dashboard-api).

| Item | Value |
| --- | --- |
| Endpoint | `GET https://ew5oumjws3.execute-api.us-east-1.amazonaws.com/v1/dashboard` (the stack output `DashboardUrl`) |
| Auth | None (public) |
| Query parameters | None; any are ignored |
| Response | `application/json`, UTF-8, about 27 KB |
| Caching | `Cache-Control: public, max-age=300`; the function also caches the built document in memory for 5 minutes |
| CORS | `GET` and `OPTIONS` from `https://hamptonabbott.com` and `https://www.hamptonabbott.com` only (stack parameter `AllowedOrigins`) |
| Rate limit | Stage throttling: burst 10, steady 5 requests per second; excess gets HTTP 429 |
| Errors | `503` with `{"error": "temporarily_unavailable", "message": "..."}` and `Cache-Control: no-store`. No internal details are ever returned |
| Freshness | Results refresh daily after the 12:37 ET results job; each week's `scores_as_of` says when its scores were fetched from CFBD; `stale` is `true` when the newest results are more than 2 days old |

A page should fetch once, show `attribution` and `disclaimer` next to the data, and show a notice
when `stale` is `true`.

```js
const response = await fetch(DASHBOARD_URL);
if (!response.ok) { /* show "Dashboard temporarily unavailable" */ }
const dashboard = await response.json();
```

## Where the numbers come from

The function reads only our own stored, hash-verified objects; it never calls CFBD.

- **Results (Week 14 to the postseason).** Results objects written by the daily results job
  (`results.json`, accepted only if its SHA-256 equals its receipt), newest first. **Each week comes
  entirely from the newest results object whose final-score capture for that week completed.** If
  the newest run's capture for a week failed or held no games at all, that week falls back to the
  last completed capture and its games and metrics. Weeks 14 and 15 are captured once, and later runs reuse that capture.
  Either way, `scores_as_of` is when the scores shown were fetched from CFBD (the capture's recorded
  `retrieved_at`), not when a results run last used them. A week shows `outcome_capture_pending`
  only when no completed capture for it exists in any results object. Games, reasons and metrics of
  one week never mix two results objects. Each game's forecast, teams and neutral-site flag come
  from the weekly run that week's results object cites, checked against the hashes it recorded.
- **Week 13.** Week 13 predates the results job. Its forecasts come from the three stored Week 13
  runs (November 20, 21 and 23), pinned by summary hash. Each game takes its **latest forecast
  stored before kickoff**, the same rule the results job uses, which gives 67 games (group C in
  [Week 13 results](week13-results.md)). The pre-registered frozen-rule evaluation (group B) covers
  63 of them with identical probabilities. Final scores come from the single November 30 capture:
  a derived copy of the fields the join needs (game, teams' IDs, kickoff, completed, points,
  observation time) is built by the packager, pinned by SHA-256 and shipped inside the Lambda
  package. It is not committed to git and holds no raw CFBD fields.
- **Model.** Holdout metrics come from the approved model's `evaluation.json`, by hash chain from
  the pinned training receipt.

Selection, join and metrics follow `src/pipeline/results.py`. A game is scored only when its final
record has the same season, week and sides, was observed after kickoff, has exactly the forecast's
kickoff and is not tied. A home win probability of at least 0.5 picks the home team. On every build,
the function checks its own metrics against the results object's, and refuses to publish if they
differ.

## Response schema (version 1)

### Top level

| Field | Type | Meaning |
| --- | --- | --- |
| `schema_version` | integer | `1`. A breaking change gets a new version |
| `generated_at` | string, UTC `YYYY-MM-DDTHH:MM:SSZ` | When this document was built |
| `data_as_of` | string, UTC | Observation time of the newest results object: every final score was fetched at or before it. It is a little later than the newest `scores_as_of`, and days later than that of a week whose capture was reused or fell back |
| `stale` | boolean | `true` when `generated_at` is more than 2 days after `data_as_of`. It depends only on the newest results run, so an old `scores_as_of` never makes the page stale |
| `season` | integer | `2026` |
| `attribution` | string | `Data provided by CollegeFootballData.com.` Show it with the data |
| `disclaimer` | string | `Model forecasts for analysis only; not betting advice. Not official NCAA, conference or school data.` Show it with the data |
| `model` | object | The model (below) |
| `season_summary` | object | `overall` and `windows.{week13, week14, week15, postseason}`: a summary each (below) |
| `weeks` | array | One entry per window, in order: Week 13, Week 14, Week 15, Postseason |
| `notes` | array of strings | Caveats to show near the numbers. The first reads: "Each forecast shown was stored before kickoff. This is a demonstration, not approved for operational use: the model was trained on 2022-2024 seasons, and when that historical data was first published can't be verified." "Kickoff" is the scheduled kickoff the forecast used, which is the `kickoff` shown for the game |

### `model`

| Field | Type | Meaning |
| --- | --- | --- |
| `model_id` | string | First 8 hex characters of the approved model's ID (`13af20a7`) |
| `type` | string | `logistic regression, 3 features` |
| `features` | array of strings | Plain-language names of the three inputs |
| `training_seasons` | string | `2022-2024` |
| `holdout` | object | `season` (2025), `games` (740), `brier_score`, `log_loss`, `accuracy` on the 2025 holdout |
| `baseline` | object | The constant baseline: `description`, `home_win_probability` (0.5829535095715588, the training home-win rate) and its `holdout` `brier_score`, `log_loss`, `accuracy` |

### Summary (`season_summary.overall` and each `season_summary.windows.*`)

| Field | Type | Meaning |
| --- | --- | --- |
| `games` | integer | Games listed in this scope, including games that were not forecast |
| `forecasts` | integer | Games with a usable live forecast |
| `scored` | integer | Games whose forecast was scored against a final score |
| `unscored` | integer | Games not scored (each has a reason) |
| `upcoming` | integer | Forecast games that have not kicked off yet |
| `correct` | integer or null | Correct picks among scored games |
| `accuracy` | number or null | `correct / scored` |
| `brier_score` | number or null | Mean squared error of the home win probability (lower is better) |
| `log_loss` | number or null | Mean negative log-likelihood (lower is better) |
| `baseline` | object or null | `correct`, `accuracy`, `brier_score` and `log_loss` of the constant baseline on the same scored games |

Each `season_summary.windows.*` entry also has `scores_as_of` (string, UTC, or null), the same value
as that week's `weeks[].scores_as_of`; `overall` does not. The season totals add up the weeks, so they
combine captures fetched at different times.

The metrics are `null` until at least one game is scored. They are rounded to 4 decimals, and
probabilities to 3. Unscored games are never counted as errors.

### `weeks[]`

| Field | Type | Meaning |
| --- | --- | --- |
| `window` | string | `week13`, `week14`, `week15` or `postseason` |
| `label` | string | Display name, such as `Week 13` or `Postseason (bowls and playoff)` |
| `season_type` | string | `regular` or `postseason` |
| `scores_as_of` | string, UTC, or null | When this week's final scores were fetched from CFBD. A finished week keeps its original time, because later results runs reuse its capture. `null` when no completed capture exists for the week yet (its games show `outcome_capture_pending`). Show it as "Scores as of …" |
| `week` | integer | CFBD week number (`1` for the whole postseason) |
| `games` | array | Games ordered by kickoff, then home team |

### Game

| Field | Type | When | Meaning |
| --- | --- | --- | --- |
| `away_team`, `home_team` | string | always | Team names as plain text. At a neutral site, "home" is CFBD's designation |
| `kickoff` | string, UTC | always | Scheduled kickoff the forecast used |
| `neutral_site` | boolean | always | `true` for a neutral-site game |
| `home_win_probability` | number or null | always | Forecast probability that the home team wins, 3 decimals; `null` when there is no usable live forecast |
| `status` | string | always | `scored`, `unscored` or `upcoming` |
| `final_score` | object | `scored` | `{"away": int, "home": int}` |
| `correct` | boolean | `scored` | Whether the pick (home if the probability is at least 0.5) won |
| `reason_codes` | array of strings | `unscored` | Machine-readable reasons (below) |
| `reason` | string | `unscored` | Plain-language explanation to show |

`upcoming` means a usable forecast exists and kickoff is after `generated_at`. Once kickoff passes,
the game shows as `unscored` (usually `not_final`) until the next results run scores it.

Examples from the offline preview (December 18, 2026):

```json
{"away_team": "Navy", "home_team": "Army", "kickoff": "2026-12-12T20:00:00Z", "neutral_site": true,
 "home_win_probability": 0.488, "status": "scored", "final_score": {"away": 24, "home": 27}, "correct": false}
{"away_team": "Cincinnati", "home_team": "Alabama", "kickoff": "2026-12-18T19:30:00Z", "neutral_site": true,
 "home_win_probability": 0.604, "status": "upcoming"}
```

### Unscored reasons

From the results job (the game had a forecast):

| Code | Text shown |
| --- | --- |
| `no_final_record` | No final score was found for this game (for example, it was postponed or canceled). |
| `not_final` | The game was not final when results were last checked. |
| `matchup_mismatch` | CFBD swapped home and away after the forecast; only exact matchups are scored. |
| `observed_before_kickoff` | The latest final-score record was read before kickoff, so it cannot confirm the result. |
| `kickoff_mismatch` | The final record's kickoff time differs from the forecast's; only exact kickoffs are scored. |
| `tied_score` | The game ended in a tie, which a win probability cannot score. |
| `ambiguous_simultaneous_forecasts` | Two different forecasts were stored at the same moment, so neither is used. (Probability `null`.) |
| `forecast_stored_after_kickoff` | The forecast was stored after kickoff, so it does not count as a live forecast. (Probability `null`.) |
| `outcome_capture_pending` | Final scores for this week were not collected on the latest daily run; the next run tries again. (Shown only when no earlier run collected them either.) |

From the weekly runs (the game was rejected before forecasting; probability `null`):

| Code | Text shown |
| --- | --- |
| `missing_home_history`, `missing_away_history` | Not forecast: the home (away) team has no prior-season results in our data, so the model has no inputs for it. |
| `home_history_not_before_cutoff`, `away_history_not_before_cutoff` | Not forecast: the home (away) team's prior-season results were not complete before kickoff. |
| `home_history_not_before_forecast_cutoff`, `away_history_not_before_forecast_cutoff` | Not forecast: the home (away) team's prior-season results were not complete before the forecast cutoff. |
| `prediction_target_completed`, `completed` | Not forecast: the game had already been played when the forecast ran. |
| `target_uncompleted` | Not forecast: the game was not completed. |
| `kickoff_tbd` | Not forecast: the kickoff time was still to be determined when the forecast ran. |
| `scheduled_start_not_after_cutoff` | Not forecast: the game was scheduled to start before the forecast cutoff. |
| `schedule_observed_at_or_after_cutoff` | Not forecast: the schedule was read at or after the forecast cutoff. |
| `schedule_published_at_or_after_cutoff` | Not forecast: the schedule was published at or after the forecast cutoff. |
| `<season>_observed_at_or_after_cutoff` | Not forecast: prior-season data was read at or after the forecast cutoff. |
| `<season>_published_at_or_after_cutoff` | Not forecast: prior-season data was published at or after the forecast cutoff. |
| `stale_schedule_observation` | Not forecast: the schedule reading was too old at the forecast cutoff. |
| `previous_schedule_started_before_cutoff` | Not forecast: an earlier schedule showed the game starting before the forecast cutoff. |
| `revised_matchup_identity` | Not forecast: the teams changed from an earlier schedule. |
| `other` | Not forecast: the game failed a pipeline eligibility check. (Any future code not listed here.) |

## What the document never contains

Game IDs or any other CFBD IDs, venues, raw CFBD fields or responses, betting data or odds, run or
results tokens, storage keys, hashes (except the 8-character model ID), account numbers, bucket or
prefix names, ARNs or email addresses. Before returning a document, the function walks every key
against a forbidden list. It also scans the serialized body for 12-digit numbers, `arn:`, `s3://`,
`@` and the private bucket and prefix, and fails closed with a 503 if anything matches. The tests
and `bin/build_dashboard_preview.py` run the same scan.

## CFBD terms compliance (terms effective August 12, 2026)

- **Derived outputs.** The document is our model's probabilities and accuracy metrics. Factual data
  is limited to what each game row needs: team names, kickoff, neutral site and the final score,
  for about 120 games, shown as part of a larger portfolio project.
- **No raw feed, mirror, proxy, substitute API or bulk download (Section 5).** There is one fixed
  route with no parameters, so it can't be queried for other data. It never forwards requests to
  CFBD and never exposes stored raw responses or their fields. The function's role can read only
  results objects, four named files per weekly run and the model evaluation. It holds no CFBD key.
- **Names and logos.** Team names are plain text. There are no logos or images.
- **Not official.** The disclaimer says the data is not official NCAA, conference or school data.
- **Attribution.** Every response carries "Data provided by CollegeFootballData.com." The website
  should display it near the data.
- **No odds.** The document has no betting data. The disclaimer says the forecasts are not betting advice.

## Cost

Expected cost is **$0 at portfolio traffic** (a few hundred requests a month):

- HTTP API: $1.00 per million requests after any free tier. 10,000 requests cost about $0.01.
- Lambda: 256 MB and well under a second per uncached request; the always-free tier covers this.
- S3: a rebuild makes about 30 to 70 small GET requests, at most once per 5 minutes per warm
  function instance (reserved concurrency 10). Even constant traffic around the clock would stay
  near 6 million GETs a month (about $2.40, plus about $0.40 for the list requests); real traffic
  is a tiny fraction of that.
- CloudWatch: one alarm over three metrics, one log metric filter (one custom metric) and 14-day
  logs. These fit inside the free tier alongside the existing six alarms.

The stage throttle (5 requests per second) and reserved concurrency (10) cap the worst case.
