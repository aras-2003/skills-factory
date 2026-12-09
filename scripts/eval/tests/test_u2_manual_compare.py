"""Run the U2 integration fixtures in a fresh interpreter.

The legacy intake/adaptation fixture imports a top-level ``common`` module that
collides with the evaluator test suite's different top-level ``common`` module.
A separate interpreter preserves each existing module's import behavior without
changing global module state in either suite. This is test-process isolation,
not execution isolation or runtime attestation for a candidate skill.
"""
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[3]


class ImportOrderTests(unittest.TestCase):
    def test_eval_common_loaded_before_u2_fixture(self):
        code = ("import sys; from pathlib import Path; "
                "sys.path.insert(0, str(Path.cwd() / 'scripts/eval')); "
                "import common; import scripts.eval.tests.test_u2_manual_compare")
        completed = subprocess.run([sys.executable, "-c", code], cwd=ROOT, text=True, capture_output=True, check=False)
        self.assertEqual(0, completed.returncode, completed.stderr)

    def test_manual_comparison_fixture_suite(self):
        completed = subprocess.run([sys.executable, "-m", "scripts.eval.tests.u2_manual_compare_fixture_suite", "-v"],
                                   cwd=ROOT, text=True, capture_output=True, check=False, timeout=180)
        self.assertEqual(0, completed.returncode, completed.stdout + completed.stderr)
        self.assertRegex(completed.stderr, r"Ran [1-9][0-9]* tests?")
        self.assertNotIn("skipped", completed.stderr)
        self.assertIn("OK", completed.stderr)


if __name__ == "__main__":
    unittest.main()
