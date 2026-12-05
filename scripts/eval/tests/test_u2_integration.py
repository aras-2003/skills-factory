"""Synthetic U2 integration fixtures. No remote source or owner authorization is implied."""
from __future__ import annotations

import argparse
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import zipfile

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/security"))
sys.path.insert(0, str(ROOT / "scripts/eval"))
import external_skill_intake as intake
import external_skill_update as update
import receipt as eval_receipt
import evaluation_report
import external_update_evaluation as u2


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class SyntheticImportedUpdate(unittest.TestCase):
    """Two real local Git commits/archives with entirely synthetic source metadata."""

    def setUp(self):
        # The synthetic checkout must use its own Git revision, not the outer
        # CI job's SOURCE_REVISION override for the repository under test.
        environment = mock.patch.dict(os.environ, {"SOURCE_REVISION": ""})
        environment.start()
        self.addCleanup(environment.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name) / "upstream"
        self.repo.mkdir()
        self._git("init", "-q")
        (self.repo / "evals").mkdir()
        (self.repo / "evals/runtime-fixtures.yaml").write_text(
            "targets:\n  demo-skill:\n    - id: synthetic-case-01\n      mode: explicit\n"
            "      input: evals/case.input.md\n      rubric: evals/case.rubric.yaml\n", encoding="utf-8")
        (self.repo / "evals/case.input.md").write_text("Synthetic input\n", encoding="utf-8")
        (self.repo / "evals/case.rubric.yaml").write_text("assertions: []\n", encoding="utf-8")
        schema_dir = self.repo / "scripts/eval/schemas"
        schema_dir.mkdir(parents=True)
        (schema_dir / "evidence-record.schema.json").write_bytes(
            (ROOT / "scripts/eval/schemas/evidence-record.schema.json").read_bytes())
        (self.repo / "workflows").mkdir()
        (self.repo / "workflows/runtime-registry.yaml").write_text("workflows: []\n", encoding="utf-8")
        skill = self.repo / "skills/demo"
        skill.mkdir(parents=True)
        (skill / "LICENSE").write_text("MIT License\n", encoding="utf-8")
        self.baseline = self._snapshot(skill, "baseline")
        self.candidate = self._snapshot(skill, "candidate")
        self.registry = self._registry(self.baseline)
        self.baseline["checkout"] = self._checkout(self.baseline["commit"], "baseline-checkout")
        self.candidate["checkout"] = self._checkout(self.candidate["commit"], "candidate-checkout")

    def _git(self, *args: str) -> bytes:
        return subprocess.run(["git", "-C", str(self.repo), *args], check=True,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout

    def _snapshot(self, skill: Path, label: str) -> dict:
        (skill / "SKILL.md").write_text(
            "---\nname: demo-skill\ndescription: Synthetic fixture\nmetadata:\n  version: 1.0.0\n---\n"
            f"# Demo\n\nSynthetic {label}.\n", encoding="utf-8")
        self._git("add", "skills/demo", "evals", "scripts/eval/schemas", "workflows")
        self._git("-c", "user.name=Synthetic", "-c", "user.email=synthetic@example.invalid",
                  "commit", "-q", "-m", label)
        commit = self._git("rev-parse", "HEAD").decode().strip()
        # Local git archive ZIP omits Unix file modes. Build a synthetic provider
        # ZIP from exact committed blobs and tree modes so U1 can observe them.
        archive_buffer = io.BytesIO()
        with zipfile.ZipFile(archive_buffer, "w") as archive_writer:
            tree = self._git("ls-tree", "-r", "-z", commit, "--", "skills/demo")
            for entry in tree.split(b"\0"):
                if not entry:
                    continue
                metadata, name_bytes = entry.split(b"\t", 1)
                mode, kind, _ = metadata.split()
                if kind != b"blob" or mode not in {b"100644", b"100755"}:
                    raise ValueError("unsupported synthetic Git tree member")
                name = name_bytes.decode("utf-8")
                info = zipfile.ZipInfo(name)
                info.create_system = 3
                info.external_attr = int(mode, 8) << 16
                archive_writer.writestr(info, self._git("show", f"{commit}:{name}"))
        archive = archive_buffer.getvalue()
        files, modes = intake.inventory_zip_with_modes(archive, subdir="skills/demo")
        source = {
            "type": "github_repository", "repository": "example-org/example-skills", "commit": commit,
            "subdir": "skills/demo", "source_url": f"https://github.com/example-org/example-skills/tree/{commit}/skills/demo",
            "source_digest": sha256(archive),
            "author": {"state": "PROVIDER_COMMIT_METADATA", "name": "Synthetic", "login": "synthetic", "commit_sha": commit},
        }
        receipt, manifest = intake.build_receipt(source, files)
        review = {
            "schema_version": 1, "receipt_sha256": intake.receipt_digest(receipt),
            "inventory_sha256": receipt["inventory_sha256"],
            "source": {"repository": source["repository"], "commit": commit},
            "reviewer": "synthetic-reviewer", "reviewed_at": "2026-11-16T00:00:00Z",
            "rationale": "Synthetic fixture approval, not a real decision.",
            "license_decision": "APPROVED", "security_decision": "APPROVED",
            "license_evidence_reference": "synthetic:license", "security_evidence_reference": "synthetic:security",
        }
        return {"commit": commit, "archive": archive, "files": files, "modes": modes,
                "source": source, "receipt": receipt, "review": review, "manifest": manifest}

    def _checkout(self, commit: str, name: str) -> Path:
        checkout = Path(self.tmp.name) / name
        subprocess.run(["git", "clone", "-q", "--no-hardlinks", "--no-checkout", str(self.repo), str(checkout)],
                       check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        subprocess.run(["git", "-C", str(checkout), "checkout", "-q", "--detach", commit],
                       check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        return checkout

    def _evaluation_receipt(self, side: dict) -> dict:
        root = side["checkout"]
        output = root / "synthetic-output.txt"
        output.write_text("Synthetic output\n", encoding="utf-8")
        version, digest = eval_receipt.current_component_identity(root, "demo-skill")
        args = argparse.Namespace(
            case_id="synthetic-case-01", status="PASS", evidence_scope="current-version",
            source_revision=side["commit"], component="demo-skill", component_version=version,
            component_digest=digest, provider="synthetic", model_id="synthetic", reasoning="none",
            catalog=["demo-skill"], prompt=(root / "evals/case.input.md").read_text(), output=str(output), tool_trace=None,
            reviewer="synthetic", assisted=False, note="Synthetic receipt: no real runtime execution.",
            tools=["synthetic"], evidence_origin="offline",
        )
        with mock.patch.object(eval_receipt, "repo_root", return_value=root):
            return eval_receipt.create_receipt(args)

    def _evaluation_report(self, side: dict, record: dict, *, efficiency_grade: float = 1) -> dict:
        root = side["checkout"]
        receipt_bytes = json.dumps(record, sort_keys=True, separators=(",", ":")).encode()
        (root / "synthetic-receipt.json").write_bytes(receipt_bytes)
        evidence_hash = sha256(receipt_bytes)
        report = json.loads((ROOT / "scripts/eval/examples/evaluation-report-v1.json").read_text())
        report["evaluation_id"] = "synthetic-" + side["commit"][:12]
        report["skill_id"] = "demo-skill"
        report["candidate_version"] = record["component"]["version"]
        report["source_sha"] = side["commit"]
        report["runtime"] = {"provider": "synthetic", "model_id": "synthetic", "tool_identity": ["synthetic"]}
        # A synthetic VALIDATED profile is only for exercising the comparator.
        report["evaluation_profile"]["calibration_status"] = "VALIDATED"
        report["evidence_receipts"] = [{"ref": "synthetic-receipt.json", "sha256": evidence_hash}]
        report["strengths"][0]["evidence_refs"] = [evidence_hash]
        for assertion in report["assertions"]:
            assertion["evidence_refs"] = [evidence_hash]
            if assertion["dimension"] == "efficiency":
                assertion["grade"] = efficiency_grade
        report.update(evaluation_report.calculate_report(report))
        return report

    def _u2_inputs(self) -> dict:
        records = {name: self._evaluation_receipt(side) for name, side in
                   (("baseline", self.baseline), ("candidate", self.candidate))}
        reports = {"baseline": self._evaluation_report(self.baseline, records["baseline"]),
                   "candidate": self._evaluation_report(self.candidate, records["candidate"], efficiency_grade=0.5)}
        defs = [{key: value for key, value in assertion.items() if key not in {"grade", "execution_state", "evidence_refs"}}
                for assertion in reports["baseline"]["assertions"]]
        base_case = records["baseline"]["case"]
        plan = {"case_id": base_case["id"], "assertion_ids": [item["id"] for item in defs],
                "assertion_definitions": defs, "evaluation_profile": reports["baseline"]["evaluation_profile"],
                "evalset": reports["baseline"]["evalset"], "input_sha256": base_case["input_sha256"],
                "rubric_sha256": base_case["rubric_sha256"], "grader_sha256": sha256(b"Synthetic grader\n")}
        plan_bytes = json.dumps(plan, sort_keys=True, separators=(",", ":")).encode()
        plan_hash = sha256(plan_bytes)
        sides, pins = {}, {}
        for name, side in (("baseline", self.baseline), ("candidate", self.candidate)):
            root, record, report = side["checkout"], records[name], reports[name]
            plan_path, grader_path = root / "synthetic-plan.json", root / "synthetic-grader.txt"
            plan_path.write_bytes(plan_bytes)
            grader_path.write_bytes(b"Synthetic grader\n")
            archive_path, manifest_path = root / "synthetic-source.zip", root / "synthetic-intake-manifest.json"
            archive_path.write_bytes(side["archive"])
            manifest_path.write_bytes(intake.canonical_json(side["manifest"]))
            receipt_path = root / "synthetic-receipt.json"
            grade_paths, grade_pins = [], []
            for index, assertion in enumerate(report["assertions"]):
                grade = {"case_id": plan["case_id"], "assertion_id": assertion["id"], "grade": assertion["grade"],
                         "plan_sha256": plan_hash, "receipt_sha256": sha256(receipt_path.read_bytes()),
                         "output_sha256": record["execution"]["actual_output_sha256"]}
                encoded_grade = json.dumps(grade, sort_keys=True, separators=(",", ":")).encode()
                grade_path = root / f"synthetic-grade-{index}.json"
                grade_path.write_bytes(encoded_grade)
                grade_paths.append(grade_path)
                grade_pins.append(sha256(encoded_grade))
            runtime = {key: record["runtime"][key] for key in ("provider", "model_id", "reasoning", "tools", "catalog")}
            sides[name] = {"root": root, "plan_path": plan_path, "input_path": root / record["case"]["input_path"],
                           "rubric_path": root / record["case"]["rubric_path"], "grader_path": grader_path,
                           "receipt_path": receipt_path, "grade_paths": grade_paths,
                           "output_path": root / record["execution"]["actual_output_path"], "runtime": runtime,
                           "archive_path": archive_path, "intake_manifest_path": manifest_path,
                           "source": copy.deepcopy(side["source"]), "intake_receipt": copy.deepcopy(side["receipt"]),
                           "intake_review": copy.deepcopy(side["review"]), "report": report}
            pins[name] = grade_pins
        base = sides["baseline"]
        accepted = {"skill_id": "demo-skill", "local_source_sha": self.baseline["commit"],
                    "component_version": records["baseline"]["component"]["version"],
                    "component_sha256": records["baseline"]["component"]["content_sha256"],
                    "manifest_sha256": sha256(base["intake_manifest_path"].read_bytes()),
                    "intake_receipt_sha256": intake.receipt_digest(self.baseline["receipt"]),
                    "channel": "source-offline", "decision_reference": "synthetic:owner-decision", "decision": "ACCEPTED"}
        owner_path = base["root"] / "synthetic-owner-decision.json"
        owner_path.write_bytes(json.dumps(accepted, sort_keys=True, separators=(",", ":")).encode())
        accepted["owner_decision_path"] = owner_path
        accepted["owner_decision_sha256"] = sha256(owner_path.read_bytes())
        return {**sides, "registry": copy.deepcopy(self.registry), "accepted_baseline": accepted,
                "trusted_plan_sha256": plan_hash, "trusted_grade_sha256s": pins,
                "trusted_registry_sha256": sha256(intake.canonical_json(self.registry)),
                "trusted_review_sha256s": {name: sha256(intake.canonical_json(side["review"]))
                                           for name, side in (("baseline", self.baseline), ("candidate", self.candidate))},
                "approved_roots": [Path(self.tmp.name)]}

    def _registry(self, baseline: dict) -> dict:
        return {"schema_version": 1, "records": [{
            "kind": "skill", "name": "demo-skill", "source": "skills/demo/SKILL.md",
            "source_sha256": sha256(baseline["files"]["SKILL.md"]), "classification": "IMPORTED",
            "upstream": {"provider": "github", "url": "https://github.com/example-org/example-skills",
                         "path": "skills/demo", "content_sha256": baseline["receipt"]["inventory_sha256"],
                         "version": None, "commit": baseline["commit"], "attribution": ["synthetic"]},
            "components": [], "dependencies": [], "basis_evidence": ["synthetic:review"],
            "local_modifications": {"status": "NONE", "items": []},
            "license": {"status": "VERIFIED", "spdx_id": "MIT", "attribution": ["synthetic"]},
            "update_policy": "PINNED_MANUAL",
            "verification": {"state": "VERIFIED", "reviewed_at": "2026-11-16", "owner": "synthetic"},
        }]}

    def test_u1_and_both_intake_reviews_bind_distinct_archives(self):
        for side in (self.baseline, self.candidate):
            self.assertEqual(side["source"]["source_digest"], sha256(side["archive"]))
            self.assertEqual((True, []), intake.validate_review_authorization(side["receipt"], side["review"]))
            update._validate_snapshot(side["receipt"], side["source"], side["files"])
        self.assertNotEqual(self.baseline["commit"], self.candidate["commit"])
        self.assertFalse(intake.validate_review_authorization(self.candidate["receipt"], self.baseline["review"])[0])
        report = update.build_update_report(
            baseline_receipt=self.baseline["receipt"], baseline_review=self.baseline["review"],
            baseline_source=self.baseline["source"], baseline_files=self.baseline["files"],
            baseline_modes=self.baseline["modes"], candidate_source=self.candidate["source"],
            candidate_files=self.candidate["files"], candidate_modes=self.candidate["modes"], registry=self.registry,
        )
        self.assertEqual("REVIEW_REQUIRED", report["comparison_status"])
        self.assertEqual([], report["blockers"])
        self.assertTrue(report["consumer_impact"]["complete"])
        self.assertEqual("NOT_AUTHORIZED", report["authorization_state"])

    def test_existing_eval_receipts_bind_each_actual_checkout(self):
        for side in (self.baseline, self.candidate):
            with self.subTest(commit=side["commit"]):
                record = self._evaluation_receipt(side)
                self.assertEqual(side["commit"], record["source_revision"])
                self.assertEqual("offline", record["execution"]["evidence_origin"])
                self.assertEqual([], eval_receipt.validate_receipt_data(
                    record, root=side["checkout"], current_revision=side["commit"]))
        self.assertNotEqual(self.baseline["checkout"], self.candidate["checkout"])

    def test_existing_v1_calculator_compares_separately_calculated_reports(self):
        base = self._evaluation_report(self.baseline, self._evaluation_receipt(self.baseline))
        candidate = self._evaluation_report(self.candidate, self._evaluation_receipt(self.candidate), efficiency_grade=0.5)
        self.assertEqual([], evaluation_report.validate_report(base, root=self.baseline["checkout"]))
        self.assertEqual([], evaluation_report.validate_report(candidate, root=self.candidate["checkout"]))
        score = evaluation_report.calculate_report(copy.deepcopy(base))["score"]["value"]
        candidate["comparator"] = {
            "id": base["skill_id"], "version": base["candidate_version"], "source_sha": base["source_sha"],
            "score": score, "profile_id": base["evaluation_profile"]["profile_id"],
            "profile_version": base["evaluation_profile"]["version"], "evalset_id": base["evalset"]["id"],
            "evalset_version": base["evalset"]["version"], "case_ids": [case["case_id"] for case in base["cases"]],
            "assertion_ids": [assertion["id"] for assertion in base["assertions"]],
            "runtime_identity": base["runtime"], "not_applicable_reason": None,
        }
        candidate.update(evaluation_report.calculate_report(candidate))
        self.assertEqual([], evaluation_report.validate_report(candidate, root=self.candidate["checkout"]))
        self.assertEqual({"value": -0.2, "reason": None}, candidate["comparison_delta"])

    def test_source_offline_integration_requires_complete_bound_evidence(self):
        result = u2.evaluate_imported_update(**self._u2_inputs())
        self.assertEqual("COMPARED_OFFLINE", result["status"])
        self.assertEqual("NOT_AUTHORIZED", result["authorization_state"])
        self.assertEqual("UNKNOWN", result["runtime_status"])
        self.assertEqual("UNKNOWN", result["grader_independence"])
        self.assertEqual("BLOCKED", result["package_status"])
        self.assertEqual(-0.2, result["comparison_delta"])
        self.assertEqual(10.0, result["baseline_report"]["score"]["value"])

    def test_integration_blocks_missing_baseline_approval(self):
        inputs = self._u2_inputs()
        inputs["accepted_baseline"] = None
        result = u2.evaluate_imported_update(**inputs)
        self.assertEqual("BLOCKED", result["status"])
        self.assertIsNone(result["comparison_delta"])
        self.assertEqual("NOT_AUTHORIZED", result["authorization_state"])

    def test_integration_blocks_changed_case_mode_at_distinct_commit(self):
        registry_path = self.repo / "evals/runtime-fixtures.yaml"
        registry_path.write_text(registry_path.read_text().replace("mode: explicit", "mode: natural-routing"),
                                 encoding="utf-8")
        self.candidate = self._snapshot(self.repo / "skills/demo", "candidate")
        self.candidate["checkout"] = self._checkout(self.candidate["commit"], "candidate-routing-checkout")
        result = u2.evaluate_imported_update(**self._u2_inputs())
        self.assertEqual("BLOCKED", result["status"])
        self.assertIsNone(result["comparison_delta"])
        self.assertIn("EVAL_CASE_DEFINITION_MISMATCH", result["reasons"])

    def test_integration_blocks_prompt_not_matching_frozen_input(self):
        original = self._evaluation_receipt

        def altered(side):
            record = original(side)
            if side is self.candidate:
                record["execution"]["prompt"] = "entirely different task"
            return record

        with mock.patch.object(self, "_evaluation_receipt", side_effect=altered):
            result = u2.evaluate_imported_update(**self._u2_inputs())
        self.assertEqual("BLOCKED", result["status"])
        self.assertIsNone(result["comparison_delta"])
        self.assertIn("EVAL_PROMPT_MISMATCH", result["reasons"])

    def test_integration_blocks_unpinned_registry_and_review_mutation(self):
        inputs = self._u2_inputs()
        inputs["registry"]["records"][0]["basis_evidence"] = ["synthetic:substituted"]
        result = u2.evaluate_imported_update(**inputs)
        self.assertEqual("BLOCKED", result["status"])
        self.assertIn("REGISTRY_PIN_MISMATCH", result["reasons"])
        inputs = self._u2_inputs()
        inputs["candidate"]["intake_review"]["reviewer"] = "substituted-reviewer"
        result = u2.evaluate_imported_update(**inputs)
        self.assertEqual("BLOCKED", result["status"])
        self.assertIn("INTAKE_REVIEW_PIN_MISMATCH", result["reasons"])

    def test_integration_blocks_malformed_nested_source(self):
        inputs = self._u2_inputs()
        inputs["candidate"]["source"] = []
        result = u2.evaluate_imported_update(**inputs)
        self.assertEqual("BLOCKED", result["status"])
        self.assertIn("INTAKE_EVIDENCE_INVALID", result["reasons"])

    def test_integration_blocks_untracked_component_file(self):
        inputs = self._u2_inputs()
        (inputs["candidate"]["root"] / "skills/demo/extra.py").write_text("synthetic extra\n", encoding="utf-8")
        result = u2.evaluate_imported_update(**inputs)
        self.assertEqual("BLOCKED", result["status"])
        self.assertIsNone(result["comparison_delta"])

    def test_integration_blocks_component_executable_bit_drift(self):
        inputs = self._u2_inputs()
        (inputs["candidate"]["root"] / "skills/demo/SKILL.md").chmod(0o755)
        result = u2.evaluate_imported_update(**inputs)
        self.assertEqual("BLOCKED", result["status"])
        self.assertIsNone(result["comparison_delta"])

    def test_integration_blocks_tampered_source_and_denied_candidate_review(self):
        inputs = self._u2_inputs()
        inputs["candidate"]["archive_path"].write_bytes(b"not the pinned archive")
        result = u2.evaluate_imported_update(**inputs)
        self.assertEqual("BLOCKED", result["status"])
        self.assertIsNone(result["comparison_delta"])
        inputs = self._u2_inputs()
        inputs["candidate"]["intake_review"]["security_decision"] = "REJECTED"
        result = u2.evaluate_imported_update(**inputs)
        self.assertEqual("BLOCKED", result["status"])
        self.assertIsNone(result["comparison_delta"])

    def test_integration_blocks_missing_artifact_and_grade(self):
        inputs = self._u2_inputs()
        inputs["candidate"]["archive_path"] = None
        result = u2.evaluate_imported_update(**inputs)
        self.assertEqual("BLOCKED", result["status"])
        self.assertIsNone(result["comparison_delta"])
        inputs = self._u2_inputs()
        inputs["candidate"]["grade_paths"] = []
        result = u2.evaluate_imported_update(**inputs)
        self.assertEqual("BLOCKED", result["status"])
        self.assertIsNone(result["comparison_delta"])

    def test_integration_blocks_source_root_outside_approved_before_git(self):
        inputs = self._u2_inputs()
        inputs["candidate"]["root"] = ROOT
        original = u2._git
        def guarded(root, *args):
            self.assertNotEqual(ROOT, root)
            return original(root, *args)
        with mock.patch.object(u2, "_git", side_effect=guarded):
            result = u2.evaluate_imported_update(**inputs)
        self.assertEqual("BLOCKED", result["status"])
        self.assertIsNone(result["comparison_delta"])
        self.assertIn("SOURCE_ROOT_OUTSIDE_APPROVED", result["reasons"])

    def test_integration_blocks_modified_rubric_and_foreign_receipt(self):
        inputs = self._u2_inputs()
        original_rubric = inputs["candidate"]["rubric_path"].read_bytes()
        inputs["candidate"]["rubric_path"].write_text("changed despite same ID\n", encoding="utf-8")
        result = u2.evaluate_imported_update(**inputs)
        self.assertEqual("BLOCKED", result["status"])
        self.assertIsNone(result["comparison_delta"])
        inputs["candidate"]["rubric_path"].write_bytes(original_rubric)
        inputs = self._u2_inputs()
        inputs["candidate"]["receipt_path"].write_text('{"case":{"id":"foreign"}}', encoding="utf-8")
        result = u2.evaluate_imported_update(**inputs)
        self.assertEqual("BLOCKED", result["status"])
        self.assertIsNone(result["comparison_delta"])

    def test_integration_blocks_false_grade_and_incomplete_lineage(self):
        inputs = self._u2_inputs()
        inputs["candidate"]["report"]["assertions"][0]["grade"] = 0
        result = u2.evaluate_imported_update(**inputs)
        self.assertEqual("BLOCKED", result["status"])
        self.assertIsNone(result["comparison_delta"])
        inputs = self._u2_inputs()
        inputs["registry"]["records"][0]["verification"]["state"] = "NOT_CLASSIFIED"
        result = u2.evaluate_imported_update(**inputs)
        self.assertEqual("BLOCKED", result["status"])
        self.assertIsNone(result["comparison_delta"])

    def test_integration_blocks_forged_baseline_score_and_unrun_security_scan(self):
        inputs = self._u2_inputs()
        inputs["baseline"]["report"]["score"]["value"] = 0.1
        result = u2.evaluate_imported_update(**inputs)
        self.assertEqual("BLOCKED", result["status"])
        self.assertIsNone(result["comparison_delta"])
        inputs = self._u2_inputs()
        record = inputs["candidate"]["intake_receipt"]
        record["security_review"]["status"] = "NOT_RUN"
        inputs["candidate"]["intake_review"]["receipt_sha256"] = intake.receipt_digest(record)
        inputs["trusted_review_sha256s"]["candidate"] = sha256(intake.canonical_json(inputs["candidate"]["intake_review"]))
        result = u2.evaluate_imported_update(**inputs)
        self.assertEqual("BLOCKED", result["status"])
        self.assertIsNone(result["comparison_delta"])
        self.assertIn("INTAKE_REQUIRED_EVIDENCE_BLOCKED", result["reasons"])


if __name__ == "__main__":
    unittest.main()
