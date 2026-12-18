"""Offline browser acceptance for render and the installed demo command."""
import csv
import json
import os
import re
import subprocess
from pathlib import Path

from playwright.sync_api import expect

from secondball.report import render


def fixture_report(tmp_path):
    def row(match, num, **kw):
        return dict({
            "match_id": match, "turnover_id": f"{match}-{num}", "period": 1, "t0_seconds": 12.0,
            "t0_frame": 120, "endpoint_frame": 170, "regain_frame": 121, "loss_team_id": "h",
            "gain_team_id": "a", "p_detected": 0.55, "p_augmented": 0.75, "delta_pp": 20,
            "outcome": 1, "n_detected": 2, "n_estimated": 1, "paired_score_eligible": True,
            "local_coverage_fraction": 0.5,
        }, **kw)

    rows = [
        row("m1", 1), row("m1", 2, p_augmented=None, delta_pp=None, outcome=None, outcome_reason="gap",
                          forecast_reason="missing_ball", paired_score_eligible=False), row("m2", 1),
    ]
    match = {"home": "h", "away": "a", "names": {"h": "Harbour", "a": "Vale"}, "length": 105, "width": 68, "hz": 10}
    manifest = {"run_id": "fixture", "matches": {"m1": match, "m2": {**match, "names": {"h": "Town", "a": "Athletic"}}, "m3": match},
                "kind": "synthetic", "family": "logistic", "config": {"radius_m": 10, "min_bin": 20}}
    replays = {}
    for r in rows:
        replays[r["turnover_id"]] = [{
            "frame": i, "seconds": i / 10, "ball": [1.0, 0.0], "polygon": None,
            "players": [["h1", "h", -1.0, 2.0, True], ["a1", "a", 5.0, -2.0, True], ["h2", "h", 4.0, -5.0, False]],
        } for i in range(120,171) if i != 122]
    metrics = {"location": 0.5, "detected": 0.59, "augmented": 0.28, "delta": -0.31}
    group = {"label": "all", "n": 2, "regains": 2, "log_loss": metrics, "brier": metrics}
    results = {"groups": {"overall": [group], "coverage": [{**group, "label": "unknown", "n": 0}]},
               "finding": "Test finding", "calibration": [], "exclusions": {"gap": 1}}
    (tmp_path / "turnovers.csv").write_text("turnover_id\nm1-1\n")
    (tmp_path / "run.json").write_text(json.dumps(manifest))
    render(tmp_path, manifest, rows, replays, results)
    return tmp_path / "report.html"


def test_offline_report_edge_states(chrome, tmp_path):
    source = fixture_report(tmp_path)
    ctx = chrome.new_context(offline=True, viewport={"width": 1240, "height": 860})
    page = ctx.new_page()
    external = []
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("request", lambda req: external.append(req.url) if req.url.startswith(("http:", "https:")) else None)
    try:
        page.goto(source.as_uri())
        expect(page.get_by_role("heading", name="What was the chance of winning it back within five seconds?")).to_be_visible()
        turn = page.get_by_label("Turnover", exact=True)
        play = page.get_by_role("button", name="Play replay")
        expect(play).to_be_enabled()
        expect(page.get_by_text("Camera view unavailable for this frame.")).to_be_visible()
        expect(page.get_by_role("img", name="Detected players at 00:12.0")).to_have_attribute("data-frame","120")
        expect(page.locator("#change")).to_have_text("20.0 percentage points higher")
        # Verify the augmented canvas includes pixels absent from the detected view.
        assert page.locator("canvas").evaluate_all("(list) => list[0].toDataURL() !== list[1].toDataURL()")
        page.get_by_role("button", name="Next frame").click()
        slider = page.get_by_role("slider")
        slider.focus()
        slider.press("ArrowRight")
        expect(page.get_by_text(re.compile("^Tracking gap at"))).to_be_visible()
        expect(page.locator("#pitch-detected")).to_have_attribute("data-frame","122")
        expect(page.locator("#pitch-augmented")).to_have_attribute("data-frame","122")
        expect(page.locator("#p-augmented")).to_have_text("75.0%")
        play.click()
        page.get_by_role("button", name="Pause replay").click()
        slider.focus()
        slider.press("End")
        slider.press("ArrowLeft")
        play.click()
        expect(page.locator("#elapsed")).to_have_text("5.0 s")
        expect(play).to_be_visible()
        expect(page.get_by_role("button", name="Next frame")).to_be_disabled()
        turn.select_option(index=1)
        expect(page.locator("#episode-note")).to_contain_text("Ball position is missing")
        expect(page.locator("#outcome")).to_contain_text("Outcome unknown.")
        page.get_by_label("Breakdown", exact=True).select_option("coverage")
        expect(page.locator("#group-note")).to_contain_text("No scored turnovers in this range.")
        expect(page.locator("#score-table")).to_contain_text("Camera coverage unavailable")
        page.get_by_label("Match", exact=True).select_option("m2")
        expect(page.locator("#summary")).to_contain_text("Town vs Athletic")
        page.set_viewport_size({"width": 360, "height": 740})
        assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        picker = turn.bounding_box()
        arrows = page.get_by_role("button", name="Previous turnover").bounding_box()
        assert picker["x"] + picker["width"] <= arrows["x"]
        page.get_by_role("button", name="Next frame").focus()
        page.keyboard.press("Tab")
        expect(slider).to_be_focused()
        page.get_by_label("Match", exact=True).select_option("m3")
        expect(page.get_by_text(re.compile("No verified live-ball turnovers"))).to_be_visible()
        expect(page.locator("#episode")).to_be_hidden()
        with page.expect_download() as download:
            page.get_by_role("link", name="Download turnover CSV").click()
        assert download.value.suggested_filename == "turnovers.csv"
        page.get_by_role("link", name="Open run record").click()
        assert json.loads(page.locator("body").inner_text())["run_id"] == "fixture"
        assert not external and not errors
    finally:
        ctx.close()


def test_installed_demo_in_offline_browser(chrome, tmp_path):
    import sys
    command = Path(sys.executable).parent / "secondball"
    output = tmp_path / "new example"
    subprocess.run([str(command), "demo", "--out", str(output)], capture_output=True, text=True, check=True)
    with (output / "turnovers.csv").open(newline="") as handle:
        rows = list(csv.DictReader(handle))
    source = output / "report.html"
    ctx = chrome.new_context(offline=True, viewport={"width": 1280, "height": 900})
    try:
        page = ctx.new_page()
        page.goto(source.as_uri())
        evidence = os.environ.get("SECONDBALL_BROWSER_EVIDENCE")
        if evidence:
            path = Path(evidence)
            path.mkdir(parents=True, exist_ok=True)
            expect(page.get_by_role("button", name="Play replay")).to_be_enabled()
            page.screenshot(path=path / "desktop.png")
            page.set_viewport_size({"width": 390, "height": 844})
            page.locator(".at-loss").scroll_into_view_if_needed()
            page.screenshot(path=path / "mobile.png")
            page.set_viewport_size({"width": 1280, "height": 900})
        match = page.get_by_label("Match", exact=True)
        match.select_option(index=1)
        turn = page.get_by_label("Turnover", exact=True)
        turn.select_option(index=1)
        r = next(row for row in rows if row["turnover_id"] == turn.input_value())
        forecast = f"{100*float(r['p_detected']):.1f}%" if r["p_detected"] else "Unavailable"
        expect(page.locator("#p-detected")).to_have_text(forecast)
        expect(page.get_by_role("button", name="Play replay")).to_be_enabled()
        slider = page.get_by_role("slider")
        slider.focus()
        slider.press("End")
        expect(page.locator("#pitch-augmented")).to_have_attribute("data-frame",r["endpoint_frame"])
        expect(page.locator("#pitch-detected")).to_have_attribute("data-frame",r["endpoint_frame"])
        expect(page.locator("#p-detected")).to_have_text(forecast)
        print(f"Offline replay: Chrome {chrome.version}, HTML {source.stat().st_size} bytes, {len(rows)} turnovers")
    finally:
        ctx.close()
