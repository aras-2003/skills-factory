"""Synthetic negative preflight tests for #619 U2; not acceptance or runtime evidence."""
from __future__ import annotations

import copy
import hashlib
import importlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/eval"))


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def encoded(data: dict) -> bytes:
    return json.dumps(data, sort_keys=True, separators=(",", ":")).encode()


class ImportedUpdatePreflightTests(unittest.TestCase):
    """Fixtures exercise preflight only; no fixture stands in for approved U1 evidence."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.approved = self.root / "approved"
        self.approved.mkdir()
        self.input = self._write("input.txt", b"synthetic case input\n")
        self.rubric = self._write("rubric.txt", b"synthetic rubric v1\n")
        self.grader = self._write("grader.txt", b"synthetic grading procedure\n")
        self.output = self._write("output.txt", b"synthetic output\n")
        self.receipt = self._write("receipt.json", encoded({
            "case": {"id": "case-1", "input_sha256": digest(self.input.read_bytes()),
                     "rubric_sha256": digest(self.rubric.read_bytes())},
            "execution": {"actual_output_path": str(self.output),
                          "actual_output_sha256": digest(self.output.read_bytes())},
            "evaluation": {"status": "PASS"},
        }))
        self.plan = self._write("plan.json", encoded({
            "case_id": "case-1", "assertion_ids": ["assertion-1"],
            "input_sha256": digest(self.input.read_bytes()),
            "rubric_sha256": digest(self.rubric.read_bytes()),
            "grader_sha256": digest(self.grader.read_bytes()),
        }))
        self.grade = self._write("grade.json", encoded({
            "case_id": "case-1", "assertion_id": "assertion-1", "grade": 1,
            "plan_sha256": digest(self.plan.read_bytes()),
            "receipt_sha256": digest(self.receipt.read_bytes()),
            "output_sha256": digest(self.output.read_bytes()),
        }))
        self.owner_decision = self._write("baseline-owner-decision.json", b"synthetic owner decision\n")
        self.accepted_baseline = {
            "skill_id": "synthetic-skill", "local_source_sha": "a" * 40,
            "component_version": "1.0.0", "component_sha256": "b" * 64,
            "manifest_sha256": "c" * 64, "intake_receipt_sha256": "d" * 64,
            "owner_decision_path": self.owner_decision,
            "owner_decision_sha256": digest(self.owner_decision.read_bytes()),
        }
        self.side = {
            "plan_path": self.plan, "input_path": self.input, "rubric_path": self.rubric,
            "grader_path": self.grader, "receipt_path": self.receipt,
            "grade_paths": [self.grade], "output_path": self.output,
            "runtime": {"provider": "synthetic", "model_id": "fixture", "reasoning": "fixture",
                        "tools": ["fixture"]},
        }
        self.kwargs = {
            "baseline": copy.deepcopy(self.side), "candidate": copy.deepcopy(self.side),
            "accepted_baseline": copy.deepcopy(self.accepted_baseline),
            "trusted_plan_sha256": digest(self.plan.read_bytes()),
            "trusted_grade_sha256s": {"baseline": [digest(self.grade.read_bytes())],
                                      "candidate": [digest(self.grade.read_bytes())]},
            "approved_roots": [self.approved],
        }

    def _write(self, name: str, data: bytes) -> Path:
        path = self.approved / name
        path.write_bytes(data)
        return path

    def _run(self):
        # Importing lazily records a separate failure for each unimplemented scenario.
        adapter = importlib.import_module("external_update_evaluation")
        return adapter.preflight_imported_update(**self.kwargs)

    def assert_blocked(self, result, reason):
        self.assertEqual("BLOCKED", result["status"])
        self.assertEqual("NOT_AUTHORIZED", result["authorization_state"])
        self.assertEqual("NOT_EVALUATED", result["evaluation_status"])
        self.assertIsNone(result.get("comparison_delta"))
        self.assertIn(reason, result["reasons"])

    def test_missing_independent_baseline_acceptance_blocks(self):
        self.kwargs["accepted_baseline"] = None
        self.assert_blocked(self._run(), "BASELINE_ACCEPTANCE_MISSING")

    def test_pass_without_independent_assertion_grades_does_not_invent_report(self):
        self.kwargs["candidate"]["grade_paths"] = []
        result = self._run()
        self.assert_blocked(result, "ASSERTION_GRADES_MISSING")
        self.assertIsNone(result.get("candidate_report"))

    def test_changed_rubric_bytes_with_same_plan_id_blocks(self):
        self.rubric.write_bytes(b"changed synthetic rubric, same identifier\n")
        self.assert_blocked(self._run(), "RUBRIC_DIGEST_MISMATCH")

    def test_symlink_to_outside_root_is_rejected(self):
        outside = self.root / "outside.txt"
        outside.write_bytes(b"synthetic outside evidence\n")
        link = self.approved / "outside-link"
        link.symlink_to(outside)
        self.kwargs["candidate"]["output_path"] = link
        self.assert_blocked(self._run(), "EVIDENCE_PATH_OUTSIDE_ROOT")


if __name__ == "__main__":
    unittest.main()
