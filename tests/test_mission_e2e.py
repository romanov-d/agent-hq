"""Cross-layer contract: run the same no-account demo a contributor runs."""
import json
from pathlib import Path
import subprocess
import sys
import unittest


class MissionDemoEndToEnd(unittest.TestCase):
    def test_recovery_proof_and_single_concurrent_claim(self):
        demo = Path(__file__).resolve().parents[1] / "demo" / "mission_demo.py"
        run = subprocess.run([sys.executable, str(demo)], capture_output=True,
                             text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stderr)
        out = json.loads(run.stdout)
        self.assertEqual(out["states"], ["queued", "interrupted", "review", "failed", "review", "verified"])
        self.assertEqual(out["claim_race"], {"concurrent_workers": 6, "winners": 1, "recorded_attempts": 1})
        self.assertEqual(out["attempts"], 3)
        self.assertEqual(out["verified_tasks"], 1)
        self.assertTrue(out["original_checkout_unchanged"])
        red, green = out["evidence"]
        self.assertNotEqual(red["sha"], green["sha"])
        self.assertNotEqual(red["results"][0]["exit_code"], 0)
        self.assertEqual(green["results"][0]["exit_code"], 0)
        self.assertEqual(green["results"][0]["argv"], red["results"][0]["argv"])
