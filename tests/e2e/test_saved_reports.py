"""Exercise the real saved evidence without opening a holdout for fresh scoring."""
import csv
import json
import os
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest
from playwright.sync_api import expect


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def load_run(folder):
    with (folder / "turnovers.csv").open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    return read_json(folder / "run.json"), rows, read_json(folder / "results.json")


def test_existing_native_reports_offline(chrome, tmp_path):
    root = Path(os.environ.get("SECONDBALL_REAL_RUNS", "runs")).resolve()
    development, final = root / "development", root / "final"
    if not all((path / "report.html").is_file() for path in (development, final)):
        if "SECONDBALL_REAL_RUNS" in os.environ:
            pytest.fail(f"The selected development and final reports are incomplete in {root}")
        pytest.skip("Set SECONDBALL_REAL_RUNS to a directory containing the audited development and final reports.")

    dev, dev_rows, _ = load_run(development)
    run, final_rows, results = load_run(final)
    assert dev["kind"] == "development" and run["kind"] == "final"
    assert set(dev["split"]["holdout"]).isdisjoint(dev["split"]["development"])
    assert run["parent_run"] == dev["run_id"]
    usable = [row for row in final_rows if row["paired_score_eligible"].lower() == "true"]
    counts = Counter(row["match_id"] for row in usable)
    assert set(counts) == set(run["split"]["holdout"])
    assert results["groups"]["overall"][0]["n"] == len(usable)

    ctx = chrome.new_context(offline=True, viewport={"width": 1280, "height": 900})
    page = ctx.new_page()
    errors = []
    network = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("request", lambda request: network.append(request.url) if request.url.startswith(("http:", "https:")) else None)
    try:
        page.goto((development / "report.html").as_uri())
        example = dev["example_turnover_id"]
        if example:
            row = next(r for r in dev_rows if r["turnover_id"] == example)
            assert row["match_id"] == "1886347" and row["prediction_set"] == "development_oof"
            assert row["outcome"] == "1" and int(row["n_estimated"]) > 0
            expect(page.get_by_label("Turnover", exact=True)).to_have_value(example)
            expect(page.get_by_role("button", name="Play replay")).to_be_enabled()
            for arm in ("detected", "augmented"):
                expect(page.locator(f"#pitch-{arm}")).to_have_attribute("data-frame",row["t0_frame"])
                expect(page.locator(f"#p-{arm}")).to_have_text(f"{100 * float(row[f'p_{arm}']):.1f}%")
            expect(page.locator("#outcome")).to_contain_text("won the ball back")
            slider = page.get_by_role("slider")
            slider.focus()
            slider.press("End")
            expect(page.locator("#pitch-augmented")).to_have_attribute("data-frame",row["endpoint_frame"])
            slider.press("Home")
        else:
            expect(page.locator("#no-example")).to_be_visible()
        expect(page.locator("#scope")).to_have_text("Development matches")
        page.goto((final / "report.html").as_uri())
        expect(page.locator("#scope")).to_have_text("Reserved matches")
        expect(page.locator("#split-note")).to_have_text(run["split"]["note"])
        expect(page.locator("#finding")).to_have_text(results["finding"])
        group = page.get_by_label("Breakdown", exact=True)
        for key in ("match","visibility","coverage"):
            group.select_option(key)
            for metric in ("brier","log_loss"):
                page.get_by_label("Score", exact=True).select_option(metric)
                records = results["groups"][key]
                table_rows = page.locator("#score-table tbody tr")
                expect(table_rows).to_have_count(len(records))
                for ix, record in enumerate(records):
                    cells = table_rows.nth(ix).locator("td").all_text_contents()
                    assert int(cells[1]) == record["n"] and int(cells[2]) == record["regains"]
                    if record["n"]:
                        delta = record[metric]["delta"]
                        expected_delta = f"{delta:+.5f}" if delta else "0.00000"
                        assert cells[6] == expected_delta
                        if record["n"] > 1:
                            assert re.fullmatch(r"±\d\.\d{5}", cells[7])
        calibration = page.locator("#calibration tbody tr")
        expect(calibration).to_have_count(len(results["calibration"]))
        assert [int(s) for s in calibration.locator("td:last-child").all_text_contents()] == [r["n"] for r in results["calibration"]]
        page.get_by_text("Which turnovers were left out?", exact=True).click()
        if results["exclusions"]:
            assert sum(int(s) for s in page.locator("#excluded tbody tr td:last-child").all_text_contents()) == len(final_rows) - len(usable)
        page.get_by_text("Check on clubs left out of training", exact=True).click()
        if results["sensitivity"]["status"] == "available":
            expect(page.locator("#sensitivity")).to_contain_text(str(results["sensitivity"]["summary"]["n"]))
        expect(page.get_by_role("link", name="Open match audit")).to_have_attribute("href","audit.json")
        assert (final / "audit.json").is_file()
        capture = os.environ.get("SECONDBALL_BROWSER_EVIDENCE")
        if capture:
            folder = Path(capture)
            folder.mkdir(parents=True, exist_ok=True)
            page.goto((final / "report.html").as_uri())
            expect(page.get_by_role("button", name="Play replay")).to_be_enabled()
            page.screenshot(path=folder / "final-replay.png")
        # Re-render through the documented CLI. Scoring inputs are intentionally absent.
        rebuilt = tmp_path / "final report"
        command = Path(sys.executable).parent / "secondball"
        subprocess.run([str(command), "report", "--run", str(final), "--out", str(rebuilt)], check=True, capture_output=True)
        restored, restored_rows, restored_results = load_run(rebuilt)
        assert restored["run_id"] == run["run_id"]
        assert restored_rows == final_rows
        assert restored_results == results
        page.goto((rebuilt / "report.html").as_uri())
        expect(page.locator("#finding")).to_have_text(results["finding"])
        expect(page.get_by_role("button", name="Play replay")).to_be_enabled()
        with page.expect_download() as download:
            page.get_by_role("link", name="Download turnover CSV").click()
        assert download.value.path().read_bytes() == (final / "turnovers.csv").read_bytes()
        page.get_by_role("link", name="Open match audit").click()
        assert json.loads(page.locator("body").inner_text()) == read_json(rebuilt / "audit.json")
        assert not network and not errors
        print(f"E2 offline Chrome {chrome.version}: Auckland {example}, {len(usable)} paired losses across {len(counts)} reserved matches, saved CSV unchanged.")
    finally:
        ctx.close()
