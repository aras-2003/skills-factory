"""Synthetic negative preflight tests for #619 U2; not acceptance or runtime evidence."""
from __future__ import annotations

import copy
import hashlib
import importlib
import json
import os
from unittest import mock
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
        self.accepted_baseline = {
            "skill_id": "synthetic-skill", "local_source_sha": "a" * 40,
            "component_version": "1.0.0", "component_sha256": "b" * 64,
            "manifest_sha256": "c" * 64, "intake_receipt_sha256": "d" * 64,
            "channel": "synthetic", "decision_reference": "synthetic-decision", "decision": "ACCEPTED",
        }
        self.owner_decision = self._write("baseline-owner-decision.json", encoded(self.accepted_baseline))
        self.accepted_baseline["owner_decision_path"] = self.owner_decision
        self.accepted_baseline["owner_decision_sha256"] = digest(self.owner_decision.read_bytes())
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

    def test_matched_synthetic_input_is_only_preflight_not_acceptance(self):
        result = self._run()
        self.assertEqual("PREFLIGHT_PASSED", result["status"])
        self.assertEqual("NOT_EVALUATED", result["evaluation_status"])
        self.assertEqual("NOT_AUTHORIZED", result["authorization_state"])
        self.assertEqual("UNKNOWN", result["independence"])
        self.assertIsNone(result["comparison_delta"])
        self.assertIsNone(result["candidate_report"])

    def test_self_consistent_but_foreign_receipt_cannot_be_compared(self):
        # A grade can be re-pinned to arbitrary bytes.  Hash agreement alone must
        # not make an unrelated or malformed execution receipt valid U2 evidence.
        self.receipt.write_bytes(encoded({"case": {"id": "unrelated"}}))
        grade = json.loads(self.grade.read_text())
        grade["receipt_sha256"] = digest(self.receipt.read_bytes())
        self.grade.write_bytes(encoded(grade))
        pin = digest(self.grade.read_bytes())
        self.kwargs["trusted_grade_sha256s"] = {"baseline": [pin], "candidate": [pin]}
        result = self._run()
        self.assertEqual("BLOCKED", result["status"])
        self.assertEqual("NOT_AUTHORIZED", result["authorization_state"])
        self.assertIsNone(result["comparison_delta"])

    def test_symlink_does_not_read_external_inode(self):
        outside = self.root / "external.txt"
        outside.write_bytes(b"outside")
        link = self.approved / "external-link"
        link.symlink_to(outside)
        self.kwargs["candidate"]["output_path"] = link
        external_stat = outside.stat()
        real_read = os.read
        def tracked_read(fd, size):
            info = os.fstat(fd)
            self.assertNotEqual((external_stat.st_dev, external_stat.st_ino), (info.st_dev, info.st_ino))
            return real_read(fd, size)
        with mock.patch("os.read", side_effect=tracked_read):
            self.assert_blocked(self._run(), "EVIDENCE_PATH_OUTSIDE_ROOT")

    def test_unknown_runtime_or_mismatch_fails_closed(self):
        self.kwargs["candidate"]["runtime"]["model_id"] = "UNKNOWN"
        self.assert_blocked(self._run(), "RUNTIME_IDENTITY_UNKNOWN")
        self.kwargs["candidate"]["runtime"]["model_id"] = "different"
        self.assert_blocked(self._run(), "RUNTIME_IDENTITY_MISMATCH")

    def test_baseline_decision_must_match_exact_trusted_tuple(self):
        self.kwargs["accepted_baseline"]["component_sha256"] = "e" * 64
        self.assert_blocked(self._run(), "BASELINE_DECISION_IDENTITY_MISMATCH")

    def test_invalid_grade_or_plan_pin_fails_closed(self):
        self.kwargs["trusted_plan_sha256"] = "0" * 64
        self.assert_blocked(self._run(), "PLAN_DIGEST_MISMATCH")
        self.kwargs["trusted_plan_sha256"] = digest(self.plan.read_bytes())
        self.kwargs["trusted_grade_sha256s"]["candidate"] = ["0" * 64]
        self.assert_blocked(self._run(), "GRADE_DIGEST_MISMATCH")

    def test_pinned_grade_is_bound_to_exact_receipt_and_output(self):
        grade = json.loads(self.grade.read_text())
        grade["receipt_sha256"] = "0" * 64
        self.grade.write_bytes(encoded(grade))
        pin = digest(self.grade.read_bytes())
        self.kwargs["trusted_grade_sha256s"] = {"baseline": [pin], "candidate": [pin]}
        self.assert_blocked(self._run(), "GRADE_BINDING_INVALID")

    def test_dot_dot_and_intermediate_symlink_are_rejected(self):
        self.kwargs["candidate"]["output_path"] = self.approved / ".." / "outside"
        self.assert_blocked(self._run(), "EVIDENCE_PATH_OUTSIDE_ROOT")
        outside = self.root / "external-dir"
        outside.mkdir()
        (outside / "data").write_bytes(b"outside")
        link = self.approved / "dirlink"
        link.symlink_to(outside, target_is_directory=True)
        self.kwargs["candidate"]["output_path"] = link / "data"
        self.assert_blocked(self._run(), "EVIDENCE_PATH_OUTSIDE_ROOT")

    def test_duplicate_assertion_and_unknown_inputs_are_rejected(self):
        plan = json.loads(self.plan.read_text())
        plan["assertion_ids"] = ["assertion-1", "assertion-1"]
        self.plan.write_bytes(encoded(plan))
        self.kwargs["trusted_plan_sha256"] = digest(self.plan.read_bytes())
        self.assert_blocked(self._run(), "PLAN_INVALID")

    def test_bad_types_do_not_crash(self):
        self.kwargs["approved_roots"] = 1
        self.assert_blocked(self._run(), "EVIDENCE_PATH_OUTSIDE_ROOT")
        self.kwargs["accepted_baseline"] = {"skill_id": []}
        self.assert_blocked(self._run(), "BASELINE_ACCEPTANCE_MISSING")

    def test_v1_grade_values_are_accepted_by_preflight(self):
        for value in (0, 0.5, 1):
            with self.subTest(value=value):
                grade = json.loads(self.grade.read_text())
                grade["grade"] = value
                self.grade.write_bytes(encoded(grade))
                pin = digest(self.grade.read_bytes())
                self.kwargs["trusted_grade_sha256s"] = {"baseline": [pin], "candidate": [pin]}
                result = self._run()
                self.assertEqual("PREFLIGHT_PASSED", result["status"])
                self.assertEqual("NOT_AUTHORIZED", result["authorization_state"])
                self.assertEqual("NOT_EVALUATED", result["evaluation_status"])

    def test_caller_must_also_supply_accepted_baseline_status(self):
        for status in ("REJECTED", "UNKNOWN", None):
            with self.subTest(status=status):
                self.kwargs["accepted_baseline"]["decision"] = status
                self.assert_blocked(self._run(), "BASELINE_DECISION_NOT_ACCEPTED")

    def test_fractional_grade_outside_v1_enum_is_rejected(self):
        grade = json.loads(self.grade.read_text())
        grade["grade"] = 0.3
        self.grade.write_bytes(encoded(grade))
        pin = digest(self.grade.read_bytes())
        self.kwargs["trusted_grade_sha256s"] = {"baseline": [pin], "candidate": [pin]}
        self.assert_blocked(self._run(), "GRADE_BINDING_INVALID")

    def test_rejected_or_missing_decision_is_not_accepted(self):
        for status in ("REJECTED", "UNKNOWN", None):
            with self.subTest(status=status):
                decision = json.loads(self.owner_decision.read_text())
                if status is None:
                    decision.pop("decision", None)
                else:
                    decision["decision"] = status
                self.owner_decision.write_bytes(encoded(decision))
                self.kwargs["accepted_baseline"]["owner_decision_sha256"] = digest(self.owner_decision.read_bytes())
                self.assert_blocked(self._run(), "BASELINE_DECISION_NOT_ACCEPTED")

    def test_hardlink_does_not_read_external_inode(self):
        outside = self.root / "external-hardlink-target"
        outside.write_bytes(b"outside")
        link = self.approved / "external-hardlink"
        os.link(outside, link)
        self.kwargs["candidate"]["output_path"] = link
        external_stat = outside.stat()
        real_read = os.read
        def tracked_read(fd, size):
            info = os.fstat(fd)
            self.assertNotEqual((external_stat.st_dev, external_stat.st_ino), (info.st_dev, info.st_ino))
            return real_read(fd, size)
        with mock.patch("os.read", side_effect=tracked_read):
            self.assert_blocked(self._run(), "EVIDENCE_INVALID_FILE")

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
