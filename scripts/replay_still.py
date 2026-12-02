"""Export the selected Auckland development cutoff as one accessible paired SVG."""
import argparse
from math import floor, isfinite
from pathlib import Path
import xml.etree.ElementTree as ET

from secondball.native import AUCKLAND_SHA
from secondball.storage import Replays, read, verify_files

PALETTE = ("#d9f288", "#ffc994", "#e3e6da")
PITCH = "#306345"
LINES = "#c7d6c4"


def element(parent, tag, **attrs):
    return ET.SubElement(parent, tag, {k.replace("_", "-"): str(v) for k, v in attrs.items()})


def label(parent, x, y, value, size, *, weight=400, color="#20362e", **attrs):
    node = element(parent, "text", x=x, y=y, fill=color, font_size=size,
                   font_weight=weight, **attrs)
    node.text = value


def marker(parent, x, y, team_index, detected, radius):
    """Filled/hollow encodes source. One/two lines encode team independent of colour."""
    color = PALETTE[team_index]
    group = element(parent, "g", transform=f"translate({x:.3f} {y:.3f})")
    element(group, "circle", cx=0, cy=0, r=radius, fill=color if detected else PITCH,
            stroke="#172c21" if detected else color, stroke_width=radius * .34)
    if team_index < 2:
        ink = "#20362e" if detected else color
        for line_x in ((0,) if team_index == 0 else (-.23, .23)):
            element(group, "line", x1=line_x * radius, x2=line_x * radius,
                    y1=-.42 * radius, y2=.42 * radius, stroke=ink, stroke_width=.24 * radius)


def pitch(svg, x0, y0, width, match, frame, augmented, suffix):
    length, breadth = match["length"], match["width"]
    # Pitch-space geometry uses one scale for both axes. The SVG viewport is letterboxed.
    field = element(svg, "svg", x=x0, y=y0, width=width, height=350,
                    viewBox=f"{-length/2} {-breadth/2} {length} {breadth}",
                    preserveAspectRatio="xMidYMid meet", overflow="hidden", id=f"pitch-{suffix}")
    field.set("aria-label", "Detected and estimated players" if augmented else "Detected players")
    hx, hy = length/2, breadth/2
    clip = element(element(field, "defs"), "clipPath", id=f"bounds-{suffix}")
    element(clip, "rect", x=-hx, y=-hy, width=length, height=breadth)
    surface = element(field, "g", transform="scale(1 -1)", clip_path=f"url(#bounds-{suffix})")
    element(surface, "rect", x=-hx, y=-hy, width=length, height=breadth, fill=PITCH)
    if frame["polygon"]:
        points = " ".join(f"{x:.3f},{y:.3f}" for x, y in frame["polygon"])
        element(surface, "polygon", points=points, fill="#dcf2c5", fill_opacity=".1",
                stroke="#e0ebc8", stroke_width=".27", stroke_dasharray="1.15 0.9")
    lines = element(surface, "g", fill="none", stroke=LINES, stroke_width=".23")
    element(lines, "rect", x=-hx+.1, y=-hy+.1, width=length-.2, height=breadth-.2)
    element(lines, "line", x1=0, y1=-hy, x2=0, y2=hy)
    element(lines, "circle", cx=0, cy=0, r=9.15)
    for side in (-1, 1):
        for depth, area_width in ((16.5, 40.32), (5.5, 18.32)):
            element(lines, "rect", x=-hx if side < 0 else hx-depth, y=-area_width/2,
                    width=depth, height=area_width)
        element(lines, "circle", cx=side*(hx-11), cy=0, r=.25, fill=LINES)
    teams = (match["home"], match["away"])
    for _, club, x, y, detected in frame["players"]:
        if augmented or detected:
            marker(surface, x, y, teams.index(club) if club in teams else 2, detected, 1.05)
    x, y = frame["ball"]
    element(surface, "circle", cx=x, cy=y, r=.72, fill="white", stroke="#132319", stroke_width=".32")


def load_example(run):
    manifest = read(run / "run.json")
    example = manifest.get("example_turnover_id")
    if manifest.get("kind") != "development" or not example:
        raise ValueError("No audited Auckland regain met the replay rule in this development run.")
    mid = "1886347"
    checksum = manifest.get("inputs", {}).get(mid, {}).get(f"{mid}_tracking_extrapolated.jsonl")
    if checksum != AUCKLAND_SHA or not manifest.get("audit", {}).get(mid, {}).get("eligible"):
        raise ValueError("The run has no eligible pinned Auckland payload.")
    filename = f"windows/{Replays.filename(mid)}"
    outputs = manifest.get("outputs", {})
    if "rows.json" not in outputs or filename not in outputs:
        raise ValueError("The run record has no verified episode rows or replay window.")
    verify_files(run, {name: outputs[name] for name in ("rows.json", filename)})
    rows = read(run / "rows.json")
    row = next((r for r in rows if r["turnover_id"] == example), None)
    if not row or row["match_id"] != mid or row["prediction_set"] != "development_oof":
        raise ValueError("The selected turnover has no Auckland out-of-fold forecast.")
    if (row["outcome"] != 1 or not row["n_estimated"] or row["local_coverage_fraction"] is None
            or any(row.get(k) is None or not isfinite(row[k]) or not 0 <= row[k] <= 1
                   for k in ("p_detected", "p_augmented"))):
        raise ValueError("The selected turnover does not have an eligible regain with both forecasts.")
    match = manifest["matches"][mid]
    if not (0 < row["regain_frame"] - row["t0_frame"] <= 5 * match["hz"]):
        raise ValueError("The stored regain is outside the five-second window.")
    eligible = [r for r in rows if r["match_id"] == mid and r["outcome"] == 1
                and r["n_estimated"] and r["local_coverage_fraction"] is not None
                and r.get("p_detected") is not None and r.get("p_augmented") is not None]
    first = min(eligible, key=lambda r: (r["period"], r["t0_frame"]))
    if first["turnover_id"] != example:
        raise ValueError("The selected example differs from the first qualifying audited regain.")
    frames = Replays(run / "windows", [row])[example]
    if (not frames or frames[0]["frame"] != row["t0_frame"] or frames[0]["ball"] is None
            or not frames[0]["polygon"]):
        raise ValueError("The selected cutoff has no verified replay geometry.")
    frame = frames[0]
    if (row["n_detected"] != sum(p[4] is True for p in frame["players"])
            or row["n_estimated"] != sum(p[4] is False for p in frame["players"])):
        raise ValueError("Marker counts differ between the replay and exported row.")
    return match, row, frame


def export(run, out):
    match, row, frame = load_example(run)
    teams = [match["names"][match[k]] for k in ("home", "away")]
    losing = match["names"][row["loss_team_id"]]
    elapsed = row["t0_seconds"]
    clock = f"{floor(elapsed/60):02d}:{elapsed%60:04.1f}"
    fixture = " vs ".join(teams)
    period = row["period"]
    p1, p2 = row["p_detected"], row["p_augmented"]
    svg = ET.Element("svg", xmlns="http://www.w3.org/2000/svg", viewBox="0 0 1192 680",
                     width="1192", height="680", role="img",
                     attrib={"aria-labelledby": "title description",
                             "font-family": "Barlow, Helvetica Neue, Arial, sans-serif"})
    element(svg, "title", id="title").text = f"{fixture}: two forecasts at possession loss"
    element(svg, "desc", id="description").text = (
        f"Period {period}, {clock}. {losing} lost possession. The first pitch shows "
        f"{row['n_detected']} detected positions. The second adds {row['n_estimated']} "
        f"hollow markers for estimated positions. The chance of a regain changes "
        f"from {p1:.1%} to {p2:.1%}."
    )
    element(svg, "rect", x=0, y=0, width=1192, height=680, fill="#f6f7ef")
    label(svg, 32, 52, fixture, 34, weight=700)
    label(svg, 33, 86, f"Period {period}, {clock} (frame {row['t0_frame']}). {losing} lost possession.", 20)
    for i, (x, name, prob) in enumerate(((32, "Detected players", p1),
                                          (608, "Detected and estimated players", p2))):
        element(svg, "rect", x=x, y=112, width=552, height=439, fill="#fcfcf7", rx=8,
                stroke="#c9d1c6")
        label(svg, x+14, 145, name, 21, weight=650)
        label(svg, x+14, 175, "Chance of a regain", 17)
        label(svg, x+538, 174, f"{prob:.1%}", 28, weight=700, text_anchor="end")
        pitch(svg, x+14, 188, 524, match, frame, bool(i), str(i))
    marker(svg, 42, 584, 0, True, 8)
    label(svg, 60, 591, teams[0], 18, weight=600)
    marker(svg, 327, 584, 1, True, 8)
    label(svg, 345, 591, teams[1], 18, weight=600)
    element(svg, "circle", cx=621, cy=584, r=6, fill="white", stroke="#132319", stroke_width=2)
    label(svg, 637, 591, "Ball", 18)
    element(svg, "circle", cx=785, cy=584, r=7, fill="none", stroke="#306345", stroke_width=2.5)
    label(svg, 801, 591, "Estimated position", 18)
    element(svg, "line", x1=1000, y1=584, x2=1025, y2=584, stroke="#306345",
            stroke_width=2, stroke_dasharray="5 3")
    label(svg, 1033, 591, "Camera view", 18)
    regained_in = (row["regain_frame"] - row["t0_frame"]) / match["hz"]
    label(svg, 33, 632, f"{losing} won the ball back after {regained_in:.1f} seconds.", 19, weight=600)
    label(svg, 33, 658, "Development match. Tracking data supplied by SkillCorner.", 16, color="#50625b")
    out.parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(svg).write(out, encoding="utf-8", xml_declaration=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    try:
        export(args.run, args.out)
    except (ValueError, OSError, KeyError) as exc:
        parser.exit(1, f"{exc}\n")
    print(f"Saved {args.out}")


if __name__ == "__main__":
    main()
