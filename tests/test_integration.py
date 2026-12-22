"""End-to-end test: the whole system in one path (CSAI302 Milestone 6).

Runs demo/run_demo.py as a subprocess, the same way a reader would, and checks
that every milestone reports success and that the exit code is zero.
"""
import os
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")


class TestIntegrationDemo(unittest.TestCase):
    def test_demo_runs_end_to_end(self):
        result = subprocess.run([sys.executable, os.path.join(ROOT, "demo", "run_demo.py")],
                                capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr)
        for milestone in ("M1 storage", "M2 indexes", "M3 queries", "M3 joins",
                          "M4 transactions", "M4 recovery", "M5 sharding",
                          "M5 raft", "M5 commit", "M5 vectors"):
            self.assertIn(f"[ok] {milestone}", result.stdout)

    def test_demo_is_reproducible(self):
        first = subprocess.run([sys.executable, os.path.join(ROOT, "demo", "run_demo.py")],
                               capture_output=True, text=True, timeout=120)
        second = subprocess.run([sys.executable, os.path.join(ROOT, "demo", "run_demo.py")],
                                capture_output=True, text=True, timeout=120)
        stable = [line for line in first.stdout.splitlines() if line.startswith("[ok]")]
        again = [line for line in second.stdout.splitlines() if line.startswith("[ok]")]
        self.assertEqual(len(stable), len(again))
        self.assertEqual(len(stable), 10)


if __name__ == "__main__":
    unittest.main()
