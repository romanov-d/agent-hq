#!/usr/bin/env python3
"""Optional Chromium walkthrough, with screenshots of a real synthetic demo run.

Requires Playwright and its Chromium (or set AGENTHQ_BROWSER to a compatible binary).
Writes only to a new output directory. Does not read the user's projects or credentials.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import tempfile
import threading
import time
import sys
from contextlib import closing
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agenthq import core, mission, server
from demo import mission_demo


def prepare_fixture(base):
    """Real proof plus isolated synthetic queue and historical-session records."""
    result = mission_demo.run(base)  # real subprocesses, checkpoints and verification
    if result["verified_tasks"] != 1:
        raise RuntimeError("Demo proof did not complete as expected")
    db = str(base / "missions.db")
    with patch.dict(os.environ, {"AGENTHQ_DB": db, "AGENTHQ_TRANSCRIPTS": ""}):
        with closing(core.connect()) as conn:
            mid = mission.snapshot(conn)["missions"][0]["id"]
            # Label the additional synthetic queue exercise; no fake check evidence.
            projectile = mission.snapshot(conn)["missions"][0]["project_id"]
            independent = {mission.add_task(conn, mid, task)["id"]
                           for task in ("Run compatibility checks", "Inspect packaging")}
            conn.execute("INSERT INTO sessions(project_id,session_id,cwd,started_at,ended_at,provider)"
                         " VALUES(?,?,?,?,?,?)",
                         (projectile, "history", str(base / "example"),
                          "2025-01-01 10:00:00", "2025-01-01 11:00:00", "legacy-provider"))
            conn.commit()
        barrier = threading.Barrier(2)

        def claim(name):
            with closing(core.connect()) as conn:
                barrier.wait(timeout=5)
                return mission.claim_next(conn, mid, name, lease_seconds=600)

        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = list(pool.map(claim, ["fixture-packaging", "fixture-checks"]))
        assert {job["task_id"] for job in jobs} == independent
        with closing(core.connect()) as conn:
            interrupted = mission.add_task(conn, mid, "Exercise explicit recovery")["id"]
            lease = mission.claim_next(conn, mid, "fixture-operator", lease_seconds=.01)
            assert lease["task_id"] == interrupted
            mission.add_task(conn, mid, "Review the release notes", depends_on=[interrupted])
            time.sleep(.025)  # expired lease without a terminal worker event
    return db, projectile, interrupted


def render(directory):
    from playwright.sync_api import sync_playwright
    directory.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(prefix="hq-mission-screens-") as tmp:
        db, projectile, interrupted = prepare_fixture(Path(tmp).resolve())
        with patch.dict(os.environ, {"AGENTHQ_DB": db, "AGENTHQ_TRANSCRIPTS": ""}):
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
                        for mode, width, height in ((mode, w, h) for mode in ("light", "dark")
                                                    for w, h in ((320, 740), (390, 844), (768, 1024), (1440, 1000))):
                            page = browser.new_page(viewport={"width": width, "height": height}, color_scheme=mode,
                                                    reduced_motion="reduce", device_scale_factor=1)
                            page.on("pageerror", lambda exc: errors.append(str(exc)))
                            page.goto(url)
                            page.get_by_role("heading", name="Mission control").wait_for()
                            assert page.get_by_text("1 of 5 verified").count() == 1
                            claims = page.get_by_role("region", name="Worker claims")
                            assert claims.get_by_role("button").count() == 3
                            assert claims.get_by_text("2 valid leases · 1 expired", exact=True).count() == 1
                            page.get_by_role("button", name="Correct the counter").click()
                            assert page.get_by_text("Checks passed", exact=True).count() == 1
                            assert page.get_by_text("Checks failed", exact=True).count() == 1
                            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                            page.evaluate("window.scrollTo(0,0)")
                            if (mode, width) in {("dark", 1440), ("light", 390)}:
                                page.screenshot(path=str(directory / ("mission-" + mode + ".png")), full_page=True)
                            if mode == "dark" and width == 1440:
                                page.get_by_role("button", name="Show all events").click()
                                assert page.get_by_role("button", name="Show fewer").count() == 1
                                page.get_by_role("button", name="Show fewer").click()
                                page.evaluate("window.scrollTo(0,0)")
                                claims.screenshot(path=str(directory / "mission-workers.png"))
                                claims.locator('[data-worker-task="%s"]' % interrupted).click()
                                assert page.get_by_role("button", name="Requeue task").count() == 1
                                assert page.locator("#mission-inspector").get_by_text("Lease expired", exact=True).count() == 2
                                page.screenshot(path=str(directory / "mission-recovery.png"), full_page=True)
                                # Requeue in the last viewport, after proving expiry visible in all widths.
                                initial_attempt_count = page.locator('[data-mtask="%s"]' % interrupted).inner_text()
                                assert "1/3 attempts" in initial_attempt_count
                                page.once("dialog", lambda dialog: dialog.accept())
                                page.get_by_role("button", name="Requeue task").click()
                                page.locator('[data-mtask="%s"]' % interrupted).filter(
                                    has_text="Queued").wait_for()
                                assert page.get_by_role("region", name="Worker claims").get_by_role("button").count() == 2
                                assert page.get_by_role("region", name="Worker claims").get_by_text("2 valid leases · 0 expired").count() == 1
                            else:
                                expired = page.locator('[data-mtask="%s"]' % interrupted)
                                assert "Lease expired" in expired.inner_text()
                                expired.click()
                                assert page.get_by_role("button", name="Requeue task").count() == 1
                            for name in ("Overview", "Projects", "Tasks", "Clients", "Agents", "Journal",
                                         "Capabilities", "Skills", "Access", "Crash Lab"):
                                menu = page.locator("#menu")
                                if menu.is_visible():
                                    menu.click()
                                page.locator('#nav [data-view="%s"]' % name).click()
                                page.get_by_role("heading", name=name, exact=True).wait_for()
                                assert menu.get_attribute("aria-expanded") == "false"
                                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (mode, width, name)
                                if name == "Agents":
                                    codex_count = page.locator(".sys-metric").filter(has_text="Codex records")
                                    assert codex_count.locator("strong").inner_text() == "0"
                                    imported = page.locator(".sys-metric").filter(has_text="Imported records")
                                    assert imported.locator("strong").inner_text() == "1"
                                    assert imported.get_by_text("Historical, not live", exact=True).count() == 1
                                    page.get_by_role("button", name="Imported · 1", exact=True).click()
                                    imported_rows = page.locator(".sys-sessions tbody tr")
                                    assert imported_rows.count() == 1
                                    assert imported_rows.get_by_text("Imported", exact=True).count() == 1
                                    assert imported_rows.get_by_text("Closed", exact=True).count() == 1
                                    assert "legacy-provider" not in page.locator("#app").inner_text()
                                    assert page.get_by_role("button", name="Codex · 0", exact=True).count() == 1
                            page.close()
                        with closing(core.connect()) as conn:
                            mission.create_mission(conn, projectile, "Fresh unclaimed mission")
                        page = browser.new_page(viewport={"width": 390, "height": 844}, color_scheme="dark")
                        page.on("pageerror", lambda exc: errors.append(str(exc)))
                        page.goto(url)
                        page.get_by_role("heading", name="Fresh unclaimed mission").wait_for()
                        assert page.get_by_text("No current worker claims.", exact=False).count() == 1
                        assert page.get_by_text("0 valid leases · 0 expired", exact=True).count() == 1
                        assert page.locator("[data-worker-task]").count() == 0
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
    parser.add_argument("output_directory", type=Path, help="new directory for four PNGs")
    render(parser.parse_args().output_directory)
