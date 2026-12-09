"""Run manual-results integration cases in an isolated test interpreter."""
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[3]


class ManualResultsSuite(unittest.TestCase):
    def test_integration_cases(self):
        result = subprocess.run(
            [sys.executable, "-m", "scripts.eval.tests.u2_manual_results_fixture_suite", "-v"],
            cwd=ROOT, text=True, capture_output=True, timeout=180, check=False,
        )
        self.assertEqual(0, result.returncode, result.stdout + result.stderr)
        self.assertIn("Ran 12 tests", result.stderr)
        self.assertNotIn("skipped", result.stderr)


if __name__ == "__main__":
    unittest.main()
