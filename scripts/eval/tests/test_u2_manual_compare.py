"""Integration contract for the manual U2 diagnostic (synthetic data only).

These tests exercise actual lineage and pair modules using Git snapshots and
existing intake/adaptation fixture evidence. They intentionally do not establish
model execution, reviewer independence, release approval or host isolation.

The job is JSON-compatible: archive_b64 is the base64 encoding of the exact
archive in the lineage evidence; caller-supplied pins are *not* authenticated.
The CLI entry point is ``python -m scripts.eval.u2_manual_compare run --job ...
--evidence-dir ...``. The Python entry point has the same semantics, and the
synthetic backend is a code-owned function, not a configurable command.
"""
from __future__ import annotations

import base64
import copy
import importlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from scripts.security import external_skill_intake as intake
from scripts.security.tests import test_u2_lineage as lineage_fixture

git = lineage_fixture.git


def digest(value):
    return intake.canonical_digest(value)


class ManualCompareIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Missing implementation is NOT_RUN, never a behavioral RED.
        try:
            cls.manual = importlib.import_module("scripts.eval.u2_manual_compare")
        except ModuleNotFoundError as exc:
            if exc.name == "scripts.eval.u2_manual_compare":
                raise unittest.SkipTest("manual orchestrator not implemented: integration NOT_RUN") from exc
            raise

    def setUp(self):
        self.fixture = lineage_fixture.U2LineageTests(methodName="runTest")
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.candidate_root = self.root / "candidate"
        subprocess.run(["git", "clone", "-q", str(self.fixture.snapshot), str(self.candidate_root)], check=True)
        # A distinct revision with an auxiliary change. The source remains a
        # valid, independently verified snapshot in all four classifications.
        auxiliary = self.candidate_root / "skills/demo/own/references/guide.md"
        auxiliary.parent.mkdir(parents=True, exist_ok=True)
        auxiliary.write_text("synthetic candidate auxiliary resource\n", encoding="utf-8")
        git(self.candidate_root, "add", ".")
        git(self.candidate_root, "-c", "user.name=Synthetic", "-c", "user.email=synthetic@example.invalid", "commit", "-qm", "candidate")
        self.candidate_revision = git(self.candidate_root, "rev-parse", "HEAD").decode().strip()
        self.assertNotEqual(self.fixture.revision, self.candidate_revision)

    def job(self, name="own"):
        source = f"skills/demo/{name}/SKILL.md"
        external = {}
        for path, evidence in self.fixture.evidence.items():
            external[path] = {key: (base64.b64encode(value).decode("ascii") if key == "archive" else copy.deepcopy(value))
                              for key, value in evidence.items()}
            external[path]["archive_b64"] = external[path].pop("archive")
        def side(root, revision):
            return {"snapshot_root": str(root), "source_revision": revision, "root_source": source,
                    "registry_sha256": self.fixture.registry_pin,
                    "external_evidence": copy.deepcopy(external),
                    "external_evidence_pins": copy.deepcopy(self.fixture.pins)}
        baseline = side(self.fixture.snapshot, self.fixture.revision)
        candidate = side(self.candidate_root, self.candidate_revision)
        accepted = {"kind": "synthetic_accepted_baseline", "source_revision": self.fixture.revision,
                    "root_source": source, "registry_sha256": self.fixture.registry_pin,
                    "reviewer": "SYNTHETIC_ONLY"}
        review = {"kind": "synthetic_candidate_review", "source_revision": self.candidate_revision,
                  "root_source": source, "registry_sha256": self.fixture.registry_pin,
                  "license_decision": "APPROVED", "security_decision": "APPROVED",
                  "reviewer": "SYNTHETIC_ONLY"}
        plan = {"case_id": "U2-INTEGRATION-001", "prompt": "Synthetic diagnostic request.",
                "rubric": {"assertions": {"deterministic": [{"contains": "synthetic observed response"}]}},
                "grader_identity": "synthetic-deterministic-assertions-v1",
                "mode": "manual-paired-test"}
        return {"schema_version": 1, "backend": "synthetic-inert-v1", "baseline": baseline,
                "candidate": candidate, "accepted_baseline": accepted, "accepted_baseline_sha256": digest(accepted),
                "candidate_review": review, "candidate_review_sha256": digest(review),
                "plan": plan, "plan_sha256": digest(plan)}

    def run_job(self, job):
        evidence = self.root / f"evidence-{len(list(self.root.glob('evidence-*')))}"
        evidence.mkdir()
        return self.manual.run_job(job, evidence_dir=evidence), evidence

    def assert_never_authorized(self, result):
        self.assertEqual("NOT_AUTHORIZED", result["authorization_state"])
        self.assertEqual("UNKNOWN", result["runtime_attestation"])
        self.assertEqual("UNKNOWN", result["model_attestation"])
        self.assertEqual("UNKNOWN", result["evaluator_independence"])
        self.assertEqual("SYNTHETIC_TEST_ONLY", result["evidence_class"])

    def test_all_four_lineages_run_two_real_paired_observations(self):
        from scripts.eval import u2_pair_runner
        for name, classification in (("own", "OWN"), ("imported", "IMPORTED"),
                                     ("demo-skill", "EXTENDED"), ("composed", "COMPOSED")):
            with self.subTest(classification=classification):
                calls = []
                original = u2_pair_runner.run_pair
                def spy_pair(baseline, candidate, case, executor, **kwargs):
                    def observe(request):
                        calls.append(copy.deepcopy(request))
                        return executor(request)
                    return original(baseline, candidate, case, observe, **kwargs)
                with mock.patch.object(u2_pair_runner, "run_pair", side_effect=spy_pair):
                    result, evidence = self.run_job(self.job(name))
                self.assertEqual(2, len(calls))
                self.assertEqual(["baseline", "candidate"], [call["candidate"]["label"] for call in calls])
                self.assertEqual(calls[0]["prompt"], calls[1]["prompt"])
                self.assertEqual(self.fixture.revision, calls[0]["candidate"]["source_revision"])
                self.assertEqual(self.candidate_revision, calls[1]["candidate"]["source_revision"])
                self.assertEqual([classification] * 2, [call["candidate"]["classification"] for call in calls])
                self.assertEqual("COMPARED_SYNTHETIC", result["status"])
                self.assertTrue((evidence / "report.json").is_file())
                self.assertTrue((evidence / "baseline.report.json").is_file())
                self.assertTrue((evidence / "candidate.report.json").is_file())
                from scripts.eval.evaluation_report import validate_report
                for side in ("baseline", "candidate"):
                    report = json.loads((evidence / f"{side}.report.json").read_text(encoding="utf-8"))
                    self.assertEqual([], validate_report(report, root=evidence))
                self.assert_never_authorized(result)

    def test_changed_source_after_pin_blocks_before_backend_call(self):
        job = self.job()
        path = self.candidate_root / "skills/demo/own/SKILL.md"
        path.write_bytes(path.read_bytes() + b"\nUNCOMMITTED TAMPER\n")
        with mock.patch.object(self.manual, "synthetic_backend", wraps=self.manual.synthetic_backend) as backend:
            result, _ = self.run_job(job)
        self.assertEqual("BLOCKED", result["status"])
        self.assertIsNone(result["delta"])
        self.assertEqual(0, backend.call_count)
        self.assert_never_authorized(result)

    def test_changed_rubric_after_plan_pin_blocks_before_backend_call(self):
        job = self.job()
        job["plan"]["rubric"]["assertions"]["deterministic"][0]["contains"] = "different rubric"
        with mock.patch.object(self.manual, "synthetic_backend", wraps=self.manual.synthetic_backend) as backend:
            result, _ = self.run_job(job)
        self.assertEqual("BLOCKED", result["status"])
        self.assertIsNone(result["delta"])
        self.assertEqual(0, backend.call_count)

    def test_required_assertion_regression_is_blocked_even_if_executor_claims_success(self):
        original = self.manual.synthetic_backend
        def regression(request):
            response = original(request)
            if request["candidate"]["label"] == "candidate":
                response = dict(response, output=b"missing required response", grade=1, verdict="PASS")
            return response
        with mock.patch.object(self.manual, "synthetic_backend", side_effect=regression):
            result, _ = self.run_job(self.job())
        self.assertEqual("BLOCKED", result["status"])
        self.assertIn("REGRESSION", result["reasons"])
        self.assert_never_authorized(result)

    def test_failed_required_baseline_cannot_pass_even_when_candidate_passes(self):
        original = self.manual.synthetic_backend
        def baseline_fails(request):
            response = original(request)
            if request["candidate"]["label"] == "baseline":
                response = dict(response, output=b"missing required response")
            return response
        with mock.patch.object(self.manual, "synthetic_backend", side_effect=baseline_fails):
            result, _ = self.run_job(self.job())
        self.assertEqual("BLOCKED", result["status"])
        self.assertIn("REQUIRED_ASSERTION_FAILED", result["reasons"])

    def test_blocked_job_writes_sanitized_missing_evidence_report(self):
        job = self.job()
        job["plan"].pop("grader_identity")
        job["plan_sha256"] = digest(job["plan"])
        result, evidence = self.run_job(job)
        persisted = json.loads((evidence / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(result, persisted)
        self.assertIn("EVALUATOR_MISSING", persisted["reasons"])

    def test_missing_evaluator_is_not_scorable(self):
        job = self.job()
        job["plan"].pop("grader_identity")
        job["plan_sha256"] = digest(job["plan"])
        result, _ = self.run_job(job)
        self.assertEqual("BLOCKED", result["status"])
        self.assertIsNone(result["delta"])
        self.assertIn("EVALUATOR_MISSING", result["reasons"])
        self.assert_never_authorized(result)

    def test_submitted_baseline_score_is_not_used_as_evaluation(self):
        job = self.job()
        job["baseline"]["score"] = 10
        job["baseline"]["verdict"] = "PASS"
        result, _ = self.run_job(job)
        self.assertNotEqual("COMPARED_SYNTHETIC", result["status"])
        self.assertIsNone(result["delta"])

    def test_rejected_review_blocks_even_with_consistent_pin(self):
        for gate in ("license_decision", "security_decision"):
            with self.subTest(gate=gate):
                job = self.job()
                job["candidate_review"][gate] = "REJECTED"
                job["candidate_review_sha256"] = digest(job["candidate_review"])
                result, _ = self.run_job(job)
                self.assertEqual("BLOCKED", result["status"])
                self.assertIn("REVIEW_REJECTED", result["reasons"])
                self.assert_never_authorized(result)

    def test_accepted_baseline_and_review_are_bound_to_actual_revision(self):
        for section, pin in (("accepted_baseline", "accepted_baseline_sha256"),
                             ("candidate_review", "candidate_review_sha256")):
            with self.subTest(section=section):
                job = self.job()
                job[section]["source_revision"] = "0" * 40
                job[pin] = digest(job[section])
                result, _ = self.run_job(job)
                self.assertEqual("BLOCKED", result["status"])
                self.assertIsNone(result["delta"])

    def test_cli_writes_local_report_and_does_not_authorize(self):
        job_path = self.root / "job.json"
        job_path.write_text(json.dumps(self.job()), encoding="utf-8")
        evidence = self.root / "cli-evidence"
        evidence.mkdir()
        process = subprocess.run([sys.executable, "-m", "scripts.eval.u2_manual_compare", "run", "--job", str(job_path),
                                  "--evidence-dir", str(evidence)], text=True, capture_output=True, check=False)
        self.assertEqual(0, process.returncode, process.stderr)
        report = json.loads((evidence / "report.json").read_text(encoding="utf-8"))
        self.assert_never_authorized(report)
        self.assertEqual("COMPARED_SYNTHETIC", report["status"])

    def test_cli_invalid_or_missing_job_writes_blocked_report(self):
        invalid = self.root / "invalid-job.json"
        invalid.write_text("{invalid", encoding="utf-8")
        for index, path in enumerate((invalid, self.root / "missing-job.json")):
            with self.subTest(path=path.name):
                evidence = self.root / f"bad-cli-{index}"
                evidence.mkdir()
                process = subprocess.run([sys.executable, "-m", "scripts.eval.u2_manual_compare", "run", "--job", str(path),
                                          "--evidence-dir", str(evidence)], text=True, capture_output=True, check=False)
                self.assertNotEqual(0, process.returncode)
                report = json.loads((evidence / "report.json").read_text(encoding="utf-8"))
                self.assertEqual("BLOCKED", report["status"])
                self.assertIn("JOB_INVALID", report["reasons"])
                self.assertNotIn(str(path), json.dumps(report))

    def test_lineage_error_identifies_side_and_missing_pin_without_private_values(self):
        source = "skills/demo/imported/SKILL.md"
        for side in ("baseline", "candidate"):
            with self.subTest(side=side):
                job = self.job("imported")
                job[side]["external_evidence_pins"][source]["receipt_sha256"] = "0" * 64
                result, evidence = self.run_job(job)
                self.assertEqual("BLOCKED", result["status"])
                self.assertIn(f"{side.upper()}_LINEAGE_EVIDENCE_PIN_MISMATCH", result["reasons"])
                self.assertEqual(result, json.loads((evidence / "report.json").read_text(encoding="utf-8")))
                self.assertNotIn(str(self.root), json.dumps(result))

    def test_unreadable_evidence_directory_fails_closed(self):
        evidence = self.root / "unreadable-evidence"
        evidence.mkdir()
        original = Path.iterdir
        def guarded(path):
            if path == evidence:
                raise PermissionError("private path should not appear")
            return original(path)
        with mock.patch.object(Path, "iterdir", guarded):
            result = self.manual.run_job(self.job(), evidence_dir=evidence)
        self.assertEqual("BLOCKED", result["status"])
        self.assertIn("EVIDENCE_DIRECTORY_UNSAFE", result["reasons"])
        self.assertNotIn(str(evidence), json.dumps(result))

    def test_unrecognized_lineage_reason_is_not_disclosed(self):
        from scripts.security import u2_lineage
        private_reason = "private path /sensitive/example"
        with mock.patch.object(u2_lineage, "verify_lineage", return_value={"status": "BLOCKED", "reasons": [private_reason]}):
            result, _ = self.run_job(self.job())
        self.assertIn("BASELINE_LINEAGE_UNKNOWN", result["reasons"])
        self.assertNotIn(private_reason, json.dumps(result))

    def test_no_real_backend_means_blocked_not_simulated_success(self):
        job = self.job()
        job["backend"] = "real-authenticated-runtime"
        result, _ = self.run_job(job)
        self.assertEqual("BLOCKED", result["status"])
        self.assertIn("BACKEND_UNAVAILABLE", result["reasons"])
        self.assertIsNone(result["delta"])
        self.assertEqual("NOT_AUTHORIZED", result["authorization_state"])


if __name__ == "__main__":
    unittest.main()
