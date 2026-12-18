<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="media/logo-wordmark-on-dark.svg">
    <img src="media/logo-wordmark.svg" alt="SecondBall" width="340">
  </picture>
</h1>

A team loses the ball. The camera follows the next touch. Some of the players close enough to win it back may already be out of shot.

SecondBall estimates the chance the team will regain possession within five seconds. One forecast uses detected players. A second adds positions estimated by SkillCorner. The replay shows what changed at one loss. The match results show how those probabilities held up across games.

## Try the replay

Clone this repository and open its root on macOS or Linux. The reference run used CPython 3.13.7. Install the locked dependencies with uv, activate the environment and generate the synthetic example.

```sh
uv sync --frozen --python 3.13.7
source .venv/bin/activate
secondball demo --out sample-report
```

Open `sample-report/report.html`. Pick a turnover and scrub to the five-second mark. Hollow circles are estimated positions. The forecasts stay fixed at the moment possession changed. The report, CSV and run record open locally.

## Reproduce the Cup analysis

The scripts require Python, curl and about 3 GB of free disk space for inputs and reports. Obtain the pinned SkillCorner files separately. The download helper reads Git LFS pointers and verifies each payload. The source revision is `4340d274572876239c154c90bc507a9b3250a656`. Begin with Auckland FC vs Newcastle Jets.

```sh
python scripts/fetch_matches.py --out matches --match 1886347
secondball audit --matches matches --match 1886347 --out auckland-audit
```

Review the native frame and coordinate checks before expanding to the other fixtures.

```sh
python scripts/fetch_matches.py --out matches --remaining
secondball audit --matches matches --out match-audit
secondball develop --matches matches --audit match-audit/audit.json --config configs/cup.json --out development
secondball final --matches matches --audit match-audit/audit.json --run development --out final-results
python scripts/verify_results.py final-results
python scripts/replay_still.py --run development --out auckland-replay.svg
```

Open `development/report.html` for the Auckland replay. Open `final-results/report.html` for the reserved matches and `final-results/turnovers.csv` for individual losses. Use `secondball report --run final-results --out rebuilt-report` to rebuild the report from saved forecasts. Keep each HTML file with its companion files. For other fixtures, change the match IDs before inspecting outcomes.

## What counts as a regain?

The clock starts when the opponent takes possession in live play. A regain on the five-second mark counts. If play stops, a frame is missing or team possession becomes unclear before the outcome is settled, the turnover stays in the export with a reason and contributes no score.

## What the matches showed

Adding estimated positions lowered pooled log loss from **0.5904 to 0.5615** on 359 turnovers in two reserved matches. Both matches moved the same way. The pooled change is about 2.5 times its sampling error of 0.011. The Perth change is smaller than its own sampling error of 0.015, so most of the evidence comes from one game. We kept 63 additional losses in the export with an unresolved outcome. The location-only baseline scored 0.6740. Lower log loss is better.

| Reserved match | Paired turnovers | Regains | Detected log loss | With estimates | Change |
| --- | ---: | ---: | ---: | ---: | ---: |
| Perth Glory vs Brisbane Roar | 166 | 64 | 0.5870 | 0.5753 | −0.0117 |
| Melbourne City vs Macarthur | 193 | 85 | 0.5933 | 0.5496 | −0.0437 |
| Both matches | 359 | 149 | 0.5904 | 0.5615 | −0.0289 |

On 18 development matches, regularized logistic regression beat shallow boosted trees on average across the two shape models. We froze logistic regression before scoring the reserved matches. Binary Brier score also fell, from 0.2029 to 0.1905. The report gives calibration, match counts and both visibility breakdowns.

All four clubs also played in development, including the reverse Brisbane vs Perth fixture. Eight development fixtures took place after the earlier reserved game. The camera covered at least three quarters of the 10-metre area around the ball at 348 of the 359 scored losses. These matches offer little evidence about turnovers with poor coverage near the ball.

As an exploratory check on the development matches, the gain did not grow when fewer players were visible. With a quarter to half of the players detected (335 losses), the change was −0.0002 with a sampling error of 0.016.

![Two pitches at Auckland’s possession loss, with 9 detected players on the left and 13 additional estimated positions on the right.](media/auckland-replay.svg)

Auckland FC vs Newcastle Jets, first period, 00:27.6. Adding estimated positions moved the forecast from 34.1% to 36.5%. Auckland won the ball back four seconds later. This example was the first audited regain with usable coverage and an estimate at the loss. Its shift is smaller than most. Across the 359 scored losses the two forecasts differed by a median of 6.1 points, and estimates lowered the forecast (212 losses) more often than they raised it (147).

## What a coach can take from this

Use the replay to see how much a forecast depends on players out of shot. Read the results at the level of camera coverage that resembles your own matches. Where only a few turnovers qualify, the report shows how little evidence there is.

## Use your own data

Another tracking provider can supply the same frame, possession and position-source fields. The [adapter guide](docs/adapter.md) lists them and explains the turnover CSV. The [method notes](docs/method.md) give the label, the features, the model selection rule and the thresholds behind each finding.

```sh
uv sync --frozen --python 3.13.7 --group test
python -m pytest
```

Browser tests use a local Chrome or Chromium. Tests that need the Cup files or the saved real runs skip when those are absent.

## Data and credit

SkillCorner supplied the A-League tracking data. The public code includes a synthetic sample. Use match files you have permission to analyze. The estimates have no independent location check in this export, and the provider’s use of later frames is unknown. A regain records who won the ball back. Its tactical cause remains open. [SkillCorner Open Data](https://github.com/SkillCorner/opendata). The scoring and run-record design draws on [GYAN](https://github.com/rofyray/gyan). [MIT license](LICENSE.md)
