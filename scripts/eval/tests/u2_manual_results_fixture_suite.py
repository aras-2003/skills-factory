"""MAN-01–10: pinned manual-result contract. All data is synthetic.

Test evidence is a caller submission and never authenticates model execution,
reviewer identity, isolation or release approval.
"""
from __future__ import annotations

import copy
import hashlib
import importlib
import json
from pathlib import Path
import subprocess
import sys
import unittest

from scripts.eval.tests import u2_manual_compare_fixture_suite as fixtures
from scripts.eval.evaluation_report import validate_report

digest = fixtures.digest

def sha(data):
    return hashlib.sha256(data).hexdigest()


class ManualResultsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.runner = importlib.import_module("scripts.eval.u2_manual_results")
        except ModuleNotFoundError as exc:
            if exc.name != "scripts.eval.u2_manual_results":
                raise
            # Baseline accepts a run_job request but rejects the manual backend.
            # This is a behavioral RED against existing code, not a skipped test.
            cls.runner = importlib.import_module("scripts.eval.u2_manual_compare")

    def setUp(self):
        self.base = fixtures.ManualCompareIntegrationTests(methodName="runTest")
        self.base.setUp()
        self.addCleanup(self.base.doCleanups)
        self.data = self.base.root / "input-evidence"
        self.data.mkdir()
        for label in ("baseline", "candidate"):
            (self.data / f"{label}.receipt").write_bytes(f"synthetic {label} evidence\n".encode())
        self.runtime = {"provider": "manual-provider", "model_id": "manual-model",
                        "tool_identity": ["test-tools-v1"]}

    def job(self, name="own"):
        src = self.base.job(name)
        profile = {"profile_id": "manual-profile", "version": "1", "calibration_status": "VALIDATED",
                   "dimensions": [{"name": "quality", "weight": 100, "critical": True}],
                   "excluded_dimensions": [], "thresholds": {"pass_minimum": 8.5,
                   "critical_dimension_minimum": 7, "reject_below": 5}}
        plan = {"evalset": {"id": "manual-suite", "version": "1"}, "profile": profile,
                "grader_identity": "manual-grader-v1", "grader_sha256": "a" * 64,
                "runtime": copy.deepcopy(self.runtime),
                "cases": [{"case_id": "C1", "input_sha256": "b" * 64,
                           "fixture_sha256": "c" * 64, "rubric_sha256": "d" * 64}],
                "assertions": [{"id": "A1", "case_id": "C1", "dimension": "quality", "required": True,
                                "importance": 4, "blocking_gate": False},
                               {"id": "A2", "case_id": "C1", "dimension": "quality", "required": True,
                                "importance": 4, "blocking_gate": False},
                               {"id": "A3", "case_id": "C1", "dimension": "quality", "required": True,
                                "importance": 4, "blocking_gate": False},
                               {"id": "A4", "case_id": "C1", "dimension": "quality", "required": True,
                                "importance": 1, "blocking_gate": False}]}
        plan_pin = digest(plan)
        accepted = {"kind": "accepted_baseline", "source_revision": src["baseline"]["source_revision"],
                    "root_source": src["baseline"]["root_source"], "registry_sha256": src["baseline"]["registry_sha256"],
                    "reviewer": "manual-reviewer"}
        review = {"kind": "candidate_review", "source_revision": src["candidate"]["source_revision"],
                  "root_source": src["candidate"]["root_source"], "registry_sha256": src["candidate"]["registry_sha256"],
                  "reviewer": "manual-reviewer", "license_decision": "APPROVED", "security_decision": "APPROVED"}
        job = {"schema_version": 1, "backend": "manual-submission-v1", "baseline": src["baseline"],
               "candidate": src["candidate"], "accepted_baseline": accepted, "accepted_baseline_sha256": digest(accepted),
               "candidate_review": review, "candidate_review_sha256": digest(review),
               "plan": plan, "plan_sha256": plan_pin, "evidence_root": str(self.data), "submissions": {}}
        for label in ("baseline", "candidate"):
            path = self.data / f"{label}.receipt"
            job["submissions"][label] = {"source_revision": job[label]["source_revision"], "plan_sha256": plan_pin,
                "runtime": copy.deepcopy(self.runtime), "case_results": [{"case_id": "C1", "input_sha256": "b" * 64,
                "fixture_sha256": "c" * 64, "rubric_sha256": "d" * 64, "execution_state": "executed",
                "grades": [{"id": f"A{i}", "grade": 1} for i in range(1, 5)],
                "evidence": [{"path": path.name, "sha256": sha(path.read_bytes())}]}]}
        return job

    def run_job(self, job):
        output = self.base.root / f"manual-{len(list(self.base.root.glob('manual-*')))}"
        output.mkdir()
        return self.runner.run_job(job, evidence_dir=output), output

    def assert_fail_closed(self, result, reason):
        self.assertIn(result["status"], {"CANNOT_ASSESS", "BLOCKED"})
        self.assertIn(reason, result["reasons"])
        self.assertIsNone(result["delta"])
        self.assertEqual("NOT_AUTHORIZED", result["authorization_state"])

    def test_MAN_01_manual_pair_and_valid_reports(self):
        result, output = self.run_job(self.job())
        self.assertEqual("READY_FOR_HUMAN_REVIEW", result["status"])
        self.assertEqual("MANUAL_SUBMISSION", result["evidence_class"])
        self.assertEqual("CALLER_ATTESTED_ONLY", result["authority"])
        self.assertEqual("UNKNOWN", result["runtime_attestation"])
        self.assertEqual("NOT_AUTHORIZED", result["authorization_state"])
        self.assertEqual("NOT_VERIFIED", result["review_evidence_authentication"])
        self.assertEqual(4, len(result["assertion_differences"]))
        for side in ("baseline", "candidate"):
            report = json.loads((output / f"{side}.report.json").read_text())
            self.assertEqual([], validate_report(report, root=output))
            self.assertEqual(self.job()[side]["source_revision"], report["source_sha"])
        self.assertEqual(0, result["delta"])

    def test_MAN_02_all_four_classifications(self):
        for name, kind in (("own", "OWN"), ("imported", "IMPORTED"), ("demo-skill", "EXTENDED"), ("composed", "COMPOSED")):
            with self.subTest(kind=kind):
                result, _ = self.run_job(self.job(name))
                self.assertEqual("READY_FOR_HUMAN_REVIEW", result["status"])
                self.assertEqual(kind, result["classification"])

    def test_MAN_03_missing_or_tampered_lineage(self):
        job = self.job()
        job["candidate"]["source_revision"] = "0" * 40
        result, _ = self.run_job(job)
        self.assert_fail_closed(result, "CANDIDATE_LINEAGE_INVALID")

    def test_MAN_04_missing_case_or_evidence(self):
        for modify in (lambda j: j["submissions"]["candidate"]["case_results"].clear(),
                       lambda j: j["submissions"]["candidate"]["case_results"][0]["evidence"].clear()):
            job = self.job()
            modify(job)
            result, _ = self.run_job(job)
            self.assert_fail_closed(result, "MISSING_RESULTS_OR_EVIDENCE")

    def test_MAN_05_changed_case_rubric_profile_or_grader(self):
        for key in ("input_sha256", "fixture_sha256", "rubric_sha256"):
            job = self.job()
            job["submissions"]["candidate"]["case_results"][0][key] = "e" * 64
            result, _ = self.run_job(job)
            self.assert_fail_closed(result, "PLAN_MISMATCH")
        job = self.job()
        job["submissions"]["candidate"]["plan_sha256"] = "f" * 64
        result, _ = self.run_job(job)
        self.assert_fail_closed(result, "PLAN_MISMATCH")

    def test_MAN_06_unknown_or_different_runtime(self):
        for baseline, candidate in ((None, None), (self.runtime, dict(self.runtime, model_id="different"))):
            job = self.job()
            job["submissions"]["baseline"]["runtime"] = baseline
            job["submissions"]["candidate"]["runtime"] = candidate
            result, _ = self.run_job(job)
            self.assert_fail_closed(result, "RUNTIME_NOT_COMPARABLE")

    def test_MAN_07_required_regression_even_with_high_score(self):
        job = self.job()
        job["submissions"]["candidate"]["case_results"][0]["grades"][3]["grade"] = 0
        result, output = self.run_job(job)
        self.assert_fail_closed(result, "REGRESSION")
        self.assertEqual(0, result["assertion_differences"][3]["candidate"])
        report = json.loads((output / "candidate.report.json").read_text())
        self.assertGreaterEqual(report["score"]["value"], 8.5)
        self.assertNotEqual("PASS", report["decision"]["status"])

    def test_MAN_08_missing_or_rejected_security_license_review(self):
        for gate in ("license_decision", "security_decision"):
            for value in ("REJECTED", "UNKNOWN", None):
                job = self.job()
                job["candidate_review"][gate] = value
                job["candidate_review_sha256"] = digest(job["candidate_review"])
                result, _ = self.run_job(job)
                self.assert_fail_closed(result, "REVIEW_NOT_APPROVED")

    def test_MAN_09_duplicate_assertion_bad_grade_or_empty_contract(self):
        for modifier in ("duplicate", "bad-grade", "empty"):
            job = self.job()
            row = job["submissions"]["candidate"]["case_results"][0]["grades"]
            if modifier == "duplicate":
                row.append(copy.deepcopy(row[0]))
            elif modifier == "bad-grade":
                row[0]["grade"] = 1.1
            else:
                job["plan"]["assertions"] = []
                job["plan_sha256"] = digest(job["plan"])
            result, _ = self.run_job(job)
            self.assert_fail_closed(result, "INVALID_CONTRACT_OR_RESULTS")

    def test_MAN_10_evidence_tamper_and_path_escape(self):
        for value in ("../outside", "candidate.receipt"):
            job = self.job()
            ev = job["submissions"]["candidate"]["case_results"][0]["evidence"][0]
            if value.startswith(".."): ev["path"] = value
            else: ev["sha256"] = "0" * 64
            result, _ = self.run_job(job)
            self.assert_fail_closed(result, "EVIDENCE_INVALID")

    def test_MAN_11_cli_and_invalid_job_write_report(self):
        jobfile = self.base.root / "manual-job.json"
        output = self.base.root / "cli-output"
        output.mkdir()
        jobfile.write_text(json.dumps(self.job()), encoding="utf-8")
        command = [sys.executable, "-m", "scripts.eval.u2_manual_results", "--job", str(jobfile), "--evidence-dir", str(output)]
        proc = subprocess.run(command, capture_output=True, text=True, check=False)
        self.assertEqual(0, proc.returncode, proc.stderr)
        self.assertEqual("READY_FOR_HUMAN_REVIEW", json.loads((output / "report.json").read_text())["status"])
        bad_output = self.base.root / "bad-cli-output"
        bad_output.mkdir()
        jobfile.write_text("invalid json", encoding="utf-8")
        proc = subprocess.run(command[:-1] + [str(bad_output)], capture_output=True, text=True, check=False)
        self.assertEqual(1, proc.returncode)
        self.assertIn("JOB_INVALID", json.loads((bad_output / "report.json").read_text())["reasons"])

    def test_MAN_12_optional_observed_regression_also_blocks(self):
        job = self.job()
        job["plan"]["assertions"][3]["required"] = False
        job["plan_sha256"] = digest(job["plan"])
        for label in ("baseline", "candidate"):
            job["submissions"][label]["plan_sha256"] = job["plan_sha256"]
        job["submissions"]["candidate"]["case_results"][0]["grades"][3]["grade"] = 0
        result, output = self.run_job(job)
        self.assert_fail_closed(result, "REGRESSION")
        report = json.loads((output / "candidate.report.json").read_text())
        self.assertEqual("REJECT", report["decision"]["status"])

    def test_MAN_13_optional_blocking_gate_failure_on_both_sides(self):
        job = self.job()
        assertion = job["plan"]["assertions"][3]
        assertion["required"] = False
        assertion["blocking_gate"] = True
        job["plan_sha256"] = digest(job["plan"])
        for label in ("baseline", "candidate"):
            submission = job["submissions"][label]
            submission["plan_sha256"] = job["plan_sha256"]
            submission["case_results"][0]["grades"][3]["grade"] = 0
        result, output = self.run_job(job)
        self.assert_fail_closed(result, "BLOCKING_ASSERTION_FAILED")
        report = json.loads((output / "candidate.report.json").read_text())
        self.assertEqual("REJECT", report["decision"]["status"])

    def test_MAN_14_case_without_any_assertion_cannot_pass(self):
        job = self.job()
        case = copy.deepcopy(job["plan"]["cases"][0])
        case["case_id"] = "C2"
        job["plan"]["cases"].append(case)
        job["plan_sha256"] = digest(job["plan"])
        for label in ("baseline", "candidate"):
            submission = job["submissions"][label]
            submission["plan_sha256"] = job["plan_sha256"]
            row = copy.deepcopy(submission["case_results"][0])
            row["case_id"] = "C2"
            row["grades"] = []
            submission["case_results"].append(row)
        result, _ = self.run_job(job)
        self.assert_fail_closed(result, "INVALID_CONTRACT_OR_RESULTS")

    def test_MAN_15_empty_receipt_is_not_evidence(self):
        job = self.job()
        path = self.data / "candidate.receipt"
        path.write_bytes(b"")
        job["submissions"]["candidate"]["case_results"][0]["evidence"][0]["sha256"] = sha(b"")
        result, _ = self.run_job(job)
        self.assert_fail_closed(result, "EVIDENCE_INVALID")


if __name__ == "__main__":
    unittest.main()
