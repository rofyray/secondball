"""Isolated offline Chromium browser for installed-report acceptance."""
import shutil
from pathlib import Path

import pytest
from playwright.sync_api import sync_playwright


@pytest.fixture(scope="module")
def chrome():
    with sync_playwright() as driver:
        # Use a provisioned Playwright browser or a locally installed Chrome.
        mac = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
        args = {}
        if not Path(driver.chromium.executable_path).is_file():
            binary = str(mac) if mac.is_file() else (shutil.which("chromium") or shutil.which("google-chrome"))
            if binary:
                args["executable_path"] = binary
        browser = driver.chromium.launch(**args)
        yield browser
        browser.close()


