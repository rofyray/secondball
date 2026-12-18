# Use a different tracking provider

Start with one match whose pitch dimensions, frame rate and lineups you can verify. Supply a Match and an ordered stream of Frame records using the versioned types in [contracts.py](../src/secondball/contracts.py). For a Python integration, pass that source to the development and final functions in [workflow.py](../src/secondball/workflow.py). The CLI reads local SkillCorner folders. The [synthetic provider](../src/secondball/synthetic.py) demonstrates the frame interface.

For each frame supply the match, period, native frame number, period-relative time, ball XY and team in possession. Preserve the player in possession where known. Distinguish live play, a stoppage and an unknown ball state. For each player, supply team, player ID, centred metric XY and nullable detection flag. A missing position stays empty. Supply a verified camera footprint in the same coordinates and an active lineup count when supported. Number frames at a known positive integral frequency. The endpoint is inclusive.

A detected position belongs in both pitch views. An estimated position belongs in the second. For coordinates of unknown provenance use a null flag. Without a verified footprint, compare forecasts by the share of players detected. Without a verified active lineup, inspect the detected count and the recorded visibility reason.

A source passed to the workflow exposes matches keyed by ID, an outcome-blind audit keyed by ID (including eligible and hashes), frames(match_id), and check() to verify input integrity. Derive hashes from the source payloads and include them in the freeze. Support required frame keys, stable team and player identities, validated pitch orientation and honest provenance before comparing your provider’s results.

## Read the turnover CSV

Find the match, period and cutoff frame in the replay. Each row identifies the losing and gaining teams and the inclusive endpoint. The probabilities range from 0 to 1. The change with estimates is in percentage points. An outcome of 1 means the team regained possession in time. A 0 means five verified seconds passed without a regain. A blank has a reason. Use paired_score_eligible when reproducing scores.

The column names and their order are listed as CSV_FIELDS in [contracts.py](../src/secondball/contracts.py). The field visibility_reason explains a missing overall visibility fraction. A development forecast is out of fold. A final forecast is from the frozen model. The stored maximum feature frame records the latest native frame used for the features.
