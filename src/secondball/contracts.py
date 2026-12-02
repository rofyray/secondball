"""Version 1 interchange records. Time is period-relative; coordinates are metres."""
from dataclasses import dataclass

SCHEMA_VERSION = 1
XY = tuple[float, float]


@dataclass(frozen=True, slots=True)
class Player:
    id: str
    team: str | None
    xy: XY | None
    detected: bool | None


@dataclass(frozen=True, slots=True)
class Frame:
    period: int
    number: int
    seconds: float
    live: bool | None
    team: str | None
    carrier: str | None
    ball: XY | None
    players: tuple[Player, ...]
    polygon: tuple[XY, ...] | None
    n_on_pitch: int | None


@dataclass(frozen=True, slots=True)
class Match:
    id: str
    home: str
    away: str
    names: dict[str, str]
    length: float
    width: float
    hz: int
    # Sign of the home team's attack by period, in the native tracking axes.
    home_sign: dict[int, int]


@dataclass(slots=True)
class Sample:
    row: dict
    features: dict[str, list[float | None]]
    replay: list[dict]


ARMS = ("location", "detected", "augmented")
CSV_FIELDS = (
    "turnover_id match_id period t0_frame t0_seconds loss_team_id gain_team_id "
    "endpoint_frame regain_frame outcome outcome_reason prediction_set p_location "
    "p_detected p_augmented delta_pp forecast_reason n_detected n_estimated "
    "n_unknown_xy_source n_missing_xy n_on_pitch visibility_fraction "
    "visibility_reason local_coverage_fraction coverage_reason max_feature_frame paired_score_eligible "
    "score_exclusion run_id"
).split()
