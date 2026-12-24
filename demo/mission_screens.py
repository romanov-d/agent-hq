#!/usr/bin/env python3
"""Optional Chromium walkthrough, with screenshots of a real synthetic demo run.

Requires Playwright and its Chromium (or set AGENTHQ_BROWSER to a compatible binary).
Writes only to a new output directory. Does not read the user's projects or credentials.
"""
import argparse
import os
from pathlib import Path
import tempfile
import threading
import sys
from contextlib import closing
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agenthq import core, mission, server
from demo import mission_demo


def render(directory):
    from playwright.sync_api import sync_playwright
    directory.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(prefix="hq-mission-screens-") as tmp:
        base = Path(tmp).resolve()
        result = mission_demo.run(base)  # real subprocesses, checkpoints and verification
        if result["verified_tasks"] != 1:
            raise RuntimeError("Demo proof did not complete as expected")
        db = str(base / "missions.db")
        with patch.dict(os.environ, {"AGENTHQ_DB": db, "AGENTHQ_TRANSCRIPTS": ""}):
            with closing(core.connect()) as conn:
                mid = mission.snapshot(conn)["missions"][0]["id"]
                # Label the additional synthetic queue exercise; no fake check evidence.
                interrupted = mission.add_task(conn, mid, "Exercise explicit recovery")["id"]
                lease = mission.claim_next(conn, mid, "fixture-operator")
                assert lease["task_id"] == interrupted
                mission.finish_attempt(conn, interrupted, lease["lease_token"], "interrupted")
                mission.add_task(conn, mid, "Review the release notes", depends_on=[interrupted])
            httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
            thread = threading.Thread(target=httpd.serve_forever, daemon=True)
            thread.start()
            errors = []
            try:
                with sync_playwright() as pw:
                    browser = pw.chromium.launch(headless=True, executable_path=os.getenv("AGENTHQ_BROWSER"),
                                                 args=["--disable-dev-shm-usage"])
                    try:
                        url = "http://127.0.0.1:%d/#missions" % httpd.server_address[1]
                        for mode, width, height in [("dark", 1280, 1000), ("light", 390, 844)]:
                            page = browser.new_page(viewport={"width": width, "height": height}, color_scheme=mode,
                                                    reduced_motion="reduce", device_scale_factor=1)
                            page.on("pageerror", lambda exc: errors.append(str(exc)))
                            page.goto(url)
                            page.get_by_role("heading", name="Mission control").wait_for()
                            assert page.get_by_text("1 of 3 verified").count() == 1
                            page.get_by_role("button", name="Correct the counter").click()
                            assert page.get_by_text("Checks passed", exact=True).count() == 1
                            assert page.get_by_text("Checks failed", exact=True).count() == 1
                            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                            page.evaluate("window.scrollTo(0,0)")
                            page.screenshot(path=str(directory / ("mission-" + mode + ".png")), full_page=True)
                            if mode == "dark":
                                page.get_by_role("button", name="Show all events").click()
                                assert page.get_by_role("button", name="Show fewer").count() == 1
                                page.get_by_role("button", name="Show fewer").click()
                                page.get_by_role("button", name="Exercise explicit recovery").click()
                                assert page.get_by_role("button", name="Requeue task").count() == 1
                                page.screenshot(path=str(directory / "mission-recovery.png"), full_page=True)
                            else:
                                page.get_by_role("button", name="Exercise explicit recovery").click()
                                page.once("dialog", lambda dialog: dialog.accept())
                                page.get_by_role("button", name="Requeue task").click()
                                page.get_by_role("button", name="Exercise explicit recovery").filter(
                                    has_text="Queued").wait_for()
                                page.get_by_role("button", name="Projects").click()
                                page.get_by_role("heading", name="Projects", exact=True).wait_for()
                            page.close()
                        if errors:
                            raise RuntimeError("Browser errors: " + "; ".join(errors))
                    finally:
                        browser.close()
            finally:
                httpd.shutdown()
                httpd.server_close()
                thread.join(2)
            with closing(core.connect()) as conn:
                t = mission.get_task(conn, interrupted)
                assert t["status"] == "queued" and t["attempt_count"] == 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output_directory", type=Path, help="new directory for three PNGs")
    render(parser.parse_args().output_directory)
