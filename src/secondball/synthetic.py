"""Small, deterministic invented matches for the offline walkthrough and test suite."""
from math import cos, sin

from .contracts import Frame, Match, Player

_FIXTURES = (
    ("fen", "glen"), ("vale", "glen"), ("fen", "vale"), ("glen", "marsh"),
    ("reed", "shore"), ("shore", "fell"), ("fell", "fen"), ("reed", "vale"),
)
_CLUBS = {
    "fen": "Fenbridge", "glen": "Glen Orchard", "vale": "Vale End",
    "marsh": "Marsh Quay", "reed": "Reedbank", "shore": "Shoregate", "fell": "Fell Green",
}


def config() -> dict:
    return {
        "schema_version": 1, "seed": 41, "holdout": ["demo-07", "demo-08"],
        "sensitivity_match": "demo-05", "sensitivity_exclude": ["demo-06"],
        "radius_m": 10.0, "min_bin": 3, "family_margin": 0.005, "finding_margin": 0.005,
    }


def _match_frames(match: Match, variant: int) -> list[Frame]:
    frames = []
    for period in (1, 2):
        # Independent from the player-position generator; durations span the five-second boundary.
        switches = (16, 32 + variant, 99, 155 + variant, 201, 264, 290)
        team = match.home
        direction = match.home_sign[period]
        for number in range(350):
            if number in switches:
                team = match.away if team == match.home else match.home
            wave = number / 32 + 0.7 * variant + period
            ball = (round(direction * (17 * sin(wave) + 10 * cos(wave / 2)), 2),
                    round(20 * cos(wave / 1.4), 2))
            camera_x = 15 * sin(wave / 2)
            camera_low = max(-52.5, camera_x - 26)
            camera_high = min(52.5, camera_x + 26)
            polygon = ((camera_low, -34), (camera_high, -34), (camera_high, 34), (camera_low, 34))
            players = []
            for club, side in ((match.home, 1), (match.away, -1)):
                for shirt in range(1, 12):
                    x = side * (shirt - 6) * 7 + 6 * sin(wave + shirt / 3)
                    y = (shirt % 3 - 1) * 17 + 4 * cos(wave + shirt)
                    if shirt == 7:
                        if club == team:
                            x, y = ball[0] + 0.4, ball[1] - 0.3
                        else:
                            x, y = ball[0] + 4.5 * sin(wave), ball[1] + 3.5 * cos(wave)
                    xy = (round(x, 2), round(y, 2))
                    detected = camera_low <= x <= camera_high
                    if shirt == 11 and club == match.home:
                        xy = None
                    if shirt == 10 and club == match.away:
                        detected = None
                    players.append(Player(f"{club}-{shirt}", club, xy, detected))
            # Retain actual frame numbers through the dropout; never compress the gap.
            if period == 1 and number == 177:
                continue
            missing_ball = period == 2 and number == 264
            unknown_possession = period == 2 and number == 48 + variant
            stopped = period == 2 and number == 183
            frames.append(Frame(
                period=period, number=number, seconds=number / match.hz, live=not stopped,
                team=None if unknown_possession or stopped else team,
                carrier=None if unknown_possession or stopped else f"{team}-7",
                ball=None if missing_ball else ball, players=tuple(players),
                polygon=None if period == 2 and 90 <= number <= 149 else polygon,
                n_on_pitch=None if period == 2 and number == 201 else 22,
            ))
    return frames


def dataset() -> dict[str, tuple[Match, list[Frame]]]:
    result = {}
    for index, (home, away) in enumerate(_FIXTURES, 1):
        match = Match(
            id=f"demo-{index:02}", home=home, away=away,
            names={home: _CLUBS[home], away: _CLUBS[away]},
            length=105.0, width=68.0, hz=10, home_sign={1: 1, 2: -1},
        )
        result[match.id] = (match, _match_frames(match, index))
    return result
