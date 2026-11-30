# Week 13 results

This record completes the plan in the [Week 13 update](week13-update.md). That
file, including its **Frozen evaluation rule**, is unchanged. Every value below
was checked against the private evidence files named in each section. Forecasts
remain retrospective, and operational approval remains withheld.

## Week 13 update run (November 23, 2026)

| Item | Value |
| --- | --- |
| Execution | `pm16-week13-20261123`, **SUCCEEDED** |
| Started / stopped (UTC) | Nov 23 21:02:23 / 21:03:41 |
| CFBD capture (UTC) | 21:02:34 |
| Predictions stored (UTC) | 21:03:20 |
| Run cutoff (UTC) | 22:30 |
| Scored | 67: 63 in the 65-game slate, plus 4 outside it |
| Rejected | 2, both `missing_away_history` (401864549 North Dakota State at San José State, 401864547 Sacramento State at Hawai'i) |

The four games outside the slate are 401860926, 401860927, 401860928 and
401860929. Sources are in private `data/processed/pm16-week13/`:

- `frozen-final.json`, SHA-256 `260a3c7def726a5a1047fb8b81c5692088eb701684377cbb5cd7d381d020013b`
- `issued-update.json`, SHA-256 `218575462a418dc21b0214284ff3b94a15913aa1071e4b12115d9c215f1064eb`

## Outcome capture (November 30, 2026)

One CFBD capture ran, once, at **2026-11-30T14:18:17Z**, after Hampton's
separate go-ahead. It requested 2026 regular-season Week 13 FBS games and
returned HTTP 200 with 69 records (snapshot `4a3d189f90504cd5b941f3f704dc9430`).
It was not repeated.

| File | SHA-256 |
| --- | --- |
| Raw response | `41ec07c85a83179bc87c8b2197208c4282c12bd408f40caf7cbe7cd70fa5667f` |
| Manifest | `17e2bbe42698ce10516a386641cdc8eba2a946a3e13c96b0fdb848025992bb6e` |
| Supplement declaration (created 2026-11-29T14:54:29Z) | `d942fb33f10588d4898bc677eb1943fd4dcdd3663b6dad6d827b6f2b79174456` |

The supplement declaration fixed the groups, the constant baseline and the
scoring plan before any outcome was consulted. It also records that the
evaluator and the frozen rule match commit `c1fdc3e`.

## Results

Groups A and B follow the frozen rule. Group C is a supplement outside that rule:
it was declared after the batch's kickoffs began, though before any outcome was
consulted, so it is reported separately. Group B takes the earliest eligible
stored prediction per game: 53 from the November 20 run and 10 from the
November 23 update.

The constant baseline assigns every game the training home-win rate,
**0.5829535095715588** (1,279 of 2,194 games). It is scored on the same games,
with the same outcomes, by the same evaluator. A home probability of at least
0.5 picks home, so the baseline always picks the home team. Accuracy is correct
picks divided by matched games.

| Group | Predictions | Games | Matched | Correct picks | Accuracy | Brier score | Log loss |
| --- | --- | --- | --- | --- | --- | --- | --- |
| A original (frozen rule) | Model | 53 | 52 | 37 | 71.15% | 0.2054 | 0.5973 |
| A original (frozen rule) | Constant baseline | 53 | 52 | 28 | 53.85% | 0.2505 | 0.6942 |
| B expanded (frozen rule) | Model | 63 | 62 | 41 | 66.13% | 0.2182 | 0.6229 |
| B expanded (frozen rule) | Constant baseline | 63 | 62 | 34 | 54.84% | 0.2489 | 0.6909 |
| C Nov 23 batch (supplement) | Model | 67 | 66 | 43 | 65.15% | 0.2229 | 0.6338 |
| C Nov 23 batch (supplement) | Constant baseline | 67 | 66 | 36 | 54.55% | 0.2493 | 0.6919 |

Lower Brier score and log loss are better. All six reports are `measured`, with
0 pending and 1 mismatched game in each group.

### Unscored game

Game **401858536** (Nebraska at Iowa) is the one mismatch in every group. CFBD
lists its start as 2026-11-27T17:08Z, while the stored prediction recorded
17:00Z. The frozen rule requires an exact kickoff match, so the game stays
unscored and in the coverage denominator.

## Caveat

One week of 52 to 66 matched games is an early check, not proof. The 740-game
2025 holdout is a separate population. Forecasts remain retrospective and
operational approval remains withheld.

## Evidence

All evidence is private and untracked in
`data/processed/pm18-week13-evaluation/`. `results.sha256` lists the hashes of
`outcomes.json` and the four evaluation reports; its own SHA-256 is
`e88be9bcd3c02a95aec8c8055825962ee41f6388631e97b704404e96e6a4a8a1`.
