"""Contract tests for the bounded U2 baseline/candidate execution pair.

These tests deliberately use opaque synthetic candidate bytes and an injected,
controlled executor probe. They do not execute candidate-provided code and do
not establish model, runtime, deployment, or release acceptance.

Expected callable contract:

    run_pair(baseline, candidate, case, trusted_executor, *, output_dir, trusted_plan_sha256)
    verify_pair_evidence(output_dir, *, trusted_evidence_verifier, trusted_plan_sha256)

The pair and case descriptors are small dictionaries containing immutable
source/artifact/input/rubric/runtime identities. The trusted executor receives
one request per candidate, containing only the candidate identity/artifact,
case identity, prompt bytes, and runtime identity. Rubric content and expected
assertions remain evaluator-side. With no independent evaluator, all completed
pairs remain NOT_EVALUATED and NOT_AUTHORIZED.
"""
from __future__ import annotations

import hashlib
import importlib
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def fixture_pair() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    # Candidate bytes are intentionally non-executable opaque content. The
    # marker string would be created if a runner improperly executed them.
    marker = b"/tmp/u2-candidate-must-remain-inert"
    baseline_bytes = b"synthetic baseline skill instructions\n" + marker
    candidate_bytes = b"synthetic candidate skill instructions\n" + marker
    prompt = b"Return the bounded synthetic decision for fixture case U2-001.\n"
    rubric = b"EVALUATOR ONLY: expected synthetic decision is investigate.\n"
    runtime = {
        "provider": "controlled-test-probe",
        "model": "synthetic-probe-v1",
        "reasoning": "fixed",
        "tools_sha256": sha(b"no-tools"),
        "channel": "TEST",
    }

    def artifact(label: str, revision: str, data: bytes) -> dict[str, Any]:
        return {
            "label": label,
            "source_revision": revision * 40,
            "artifact_sha256": sha(data),
            "artifact_bytes": data,
            "classification": "OWN",
        }

    baseline = artifact("baseline", "a", baseline_bytes)
    candidate = artifact("candidate", "b", candidate_bytes)
    case = {
        "case_id": "U2-001-synthetic-pair",
        "prompt": prompt,
        "prompt_sha256": sha(prompt),
        "rubric": rubric,
        "rubric_sha256": sha(rubric),
        "expected_assertions": ["investigate"],
        "runtime": runtime,
        "runtime_sha256": sha(json.dumps(runtime, sort_keys=True, separators=(",", ":")).encode()),
        "grader_identity": "independent-grader-fixture-v1",
        "grader_sha256": sha(b"synthetic pinned grader"),
        "mode": "manual-paired-test",
    }
    return baseline, candidate, case


def plan_sha256(case):
    fields = ("case_id", "mode", "prompt_sha256", "rubric_sha256", "expected_assertions",
              "grader_identity", "grader_sha256", "runtime_sha256")
    plan = {"schema_version": 1, **{key: case[key] for key in fields}}
    return sha(json.dumps(plan, sort_keys=True, ensure_ascii=False,
                          separators=(",", ":")).encode("utf-8"))


class TrustedSyntheticProbe:
    """A deterministic test double that records real calls without grading."""

    def __init__(self, *, fail_on: str | None = None):
        self.calls: list[dict[str, Any]] = []
        self.fail_on = fail_on

    def __call__(self, request: dict[str, Any]) -> dict[str, Any]:
        # Snapshot the call so mutation after return cannot falsify the evidence.
        self.calls.append(dict(request))
        if request["candidate"]["label"] == self.fail_on:
            raise TimeoutError("synthetic executor timeout")
        # This is deliberately observation-only and contains no score/verdict.
        return {
            "execution_state": "executed",
            "output": b"synthetic observed response",
            "observation_id": f"probe-{len(self.calls)}",
        }


class U2PairedRunnerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        # If implementation is absent, unittest reports an import error. That is
        # missing implementation / NOT_RUN, not a meaningful behavioral RED.
        cls.runner = importlib.import_module("scripts.eval.u2_pair_runner")

    def invoke_pair(self, baseline, candidate, case, executor, *, output_dir):
        return self.runner.run_pair(baseline, candidate, case, executor, output_dir=output_dir,
                                    trusted_plan_sha256=plan_sha256(case))

    def run_pair(self, baseline=None, candidate=None, case=None, executor=None):
        if baseline is None or candidate is None or case is None:
            baseline, candidate, case = fixture_pair()
        executor = executor or TrustedSyntheticProbe()
        with tempfile.TemporaryDirectory() as td:
            result = self.invoke_pair(
                baseline, candidate, case, executor, output_dir=Path(td)
            )
            # Return the output directory contents as immutable test evidence.
            files = {path.name: path.read_bytes() for path in Path(td).iterdir() if path.is_file()}
        return result, executor, files

    def test_pair_invokes_both_candidates_with_same_locked_input_and_separate_identity(self):
        baseline, candidate, case = fixture_pair()
        probe = TrustedSyntheticProbe()
        result, _, files = self.run_pair(baseline, candidate, case, probe)

        self.assertEqual(2, len(probe.calls), "both sides must make real probe calls")
        self.assertEqual(["baseline", "candidate"], [x["candidate"]["label"] for x in probe.calls])
        self.assertEqual([case["prompt"], case["prompt"]], [x["prompt"] for x in probe.calls])
        self.assertEqual([case["prompt_sha256"]] * 2, [x["prompt_sha256"] for x in probe.calls])
        self.assertEqual([baseline["source_revision"], candidate["source_revision"]],
                         [x["candidate"]["source_revision"] for x in probe.calls])
        self.assertEqual([baseline["artifact_sha256"], candidate["artifact_sha256"]],
                         [x["candidate"]["artifact_sha256"] for x in probe.calls])
        self.assertNotEqual(probe.calls[0]["candidate"]["artifact_sha256"],
                            probe.calls[1]["candidate"]["artifact_sha256"])
        self.assertEqual("NOT_EVALUATED", result["evaluation_state"])
        self.assertEqual("NOT_AUTHORIZED", result["authorization_state"])
        self.assertIsNone(result.get("grade"))
        self.assertIsNone(result.get("verdict"))
        self.assertTrue(files, "both bounded observations should be preserved")
        self.assertFalse(any(b"PASS" in value or b"FAIL" in value for value in files.values()))
        manifest = json.loads(files["manifest.json"])
        self.assertEqual(case["prompt_sha256"], manifest["prompt_sha256"])
        self.assertEqual(baseline["source_revision"], manifest["artifacts"]["baseline"]["source_revision"])
        self.assertEqual(candidate["artifact_sha256"], manifest["artifacts"]["candidate"]["artifact_sha256"])

    def test_executor_payload_never_contains_rubric_expected_answers_or_grader(self):
        baseline, candidate, case = fixture_pair()
        result, probe, files = self.run_pair(baseline, candidate, case)
        for request in probe.calls:
            serialized = repr(request).encode()
            self.assertNotIn(case["rubric"], serialized)
            self.assertNotIn(case["rubric_sha256"].encode(), serialized)
            self.assertNotIn(b"expected_assertions", serialized)
            self.assertNotIn(case["grader_identity"].encode(), serialized)
        self.assertNotIn(case["rubric"], b"".join(files.values()))
        self.assertEqual("NOT_EVALUATED", result["evaluation_state"])

    def test_candidate_bytes_are_passed_as_opaque_data_and_never_executed(self):
        baseline, candidate, case = fixture_pair()
        with tempfile.TemporaryDirectory() as td:
            marker = Path(td) / "candidate-must-remain-inert"
            candidate["artifact_bytes"] = f"touch {marker}".encode()
            candidate["artifact_sha256"] = sha(candidate["artifact_bytes"])
            result, probe, _ = self.run_pair(baseline, candidate, case)
            self.assertEqual(baseline["artifact_bytes"], probe.calls[0]["candidate"]["artifact_bytes"])
            self.assertEqual(candidate["artifact_bytes"], probe.calls[1]["candidate"]["artifact_bytes"])
            self.assertFalse(marker.exists(), "candidate-supplied marker must never be executed")
            self.assertEqual("NOT_EVALUATED", result["evaluation_state"])

    def test_prompt_rubric_runtime_and_mode_mismatches_block_before_any_call(self):
        mutations = {
            "prompt": lambda c: c.update(prompt=b"different prompt"),
            "rubric": lambda c: c.update(rubric=b"different rubric"),
            "runtime": lambda c: c["runtime"].update(model="different-model"),
            "mode": lambda c: c.update(mode="untrusted-mode"),
        }
        for name, mutate in mutations.items():
            with self.subTest(identity=name):
                baseline, candidate, case = fixture_pair()
                mutate(case)
                probe = TrustedSyntheticProbe()
                with tempfile.TemporaryDirectory() as td:
                    result = self.invoke_pair(
                        baseline, candidate, case, probe, output_dir=Path(td)
                    )
                self.assertEqual([], probe.calls, "identity mismatch must block before dispatch")
                self.assertIn(result["status"], {"BLOCKED", "NOT_RUN"})
                self.assertIsNone(result.get("grade"))
                self.assertIsNone(result.get("verdict"))

    def test_one_sided_timeout_preserves_partial_observation_without_grade(self):
        baseline, candidate, case = fixture_pair()
        probe = TrustedSyntheticProbe(fail_on="candidate")
        result, _, files = self.run_pair(baseline, candidate, case, probe)
        self.assertEqual(2, len(probe.calls), "candidate attempt must be recorded even when it fails")
        self.assertIn(result["status"], {"BLOCKED", "NOT_RUN", "PARTIAL"})
        self.assertNotEqual("PASS", result.get("evaluation_state"))
        self.assertEqual("NOT_EVALUATED", result.get("evaluation_state"))
        self.assertIsNone(result.get("grade"))
        self.assertIsNone(result.get("verdict"))
        self.assertTrue(files, "baseline observation and/or failure receipt must remain visible")

    def test_missing_required_assertions_blocks_instead_of_fabricating_grade(self):
        baseline, candidate, case = fixture_pair()
        case["expected_assertions"] = []
        probe = TrustedSyntheticProbe()
        with tempfile.TemporaryDirectory() as td:
            result = self.invoke_pair(baseline, candidate, case, probe, output_dir=Path(td))
        self.assertEqual([], probe.calls)
        self.assertIn(result["status"], {"BLOCKED", "NOT_RUN"})
        self.assertIsNone(result.get("grade"))
        self.assertIsNone(result.get("verdict"))
        self.assertEqual("NOT_AUTHORIZED", result["authorization_state"])

    def test_bad_identity_and_missing_executor_never_dispatch(self):
        for field in ("source_revision", "artifact_sha256", "artifact_bytes"):
            with self.subTest(field=field), tempfile.TemporaryDirectory() as td:
                baseline, candidate, case = fixture_pair()
                candidate.pop(field)
                probe = TrustedSyntheticProbe()
                result = self.invoke_pair(baseline, candidate, case, probe, output_dir=Path(td))
                self.assertEqual("BLOCKED", result["status"])
                self.assertEqual([], probe.calls)
        baseline, candidate, case = fixture_pair()
        with tempfile.TemporaryDirectory() as td:
            result = self.invoke_pair(baseline, candidate, case, None, output_dir=Path(td))
            self.assertEqual("BLOCKED", result["status"])

    def test_bad_classification_type_is_blocked_without_dispatch(self):
        baseline, candidate, case = fixture_pair()
        candidate["classification"] = []
        probe = TrustedSyntheticProbe()
        with tempfile.TemporaryDirectory() as td:
            result = self.invoke_pair(baseline, candidate, case, probe, output_dir=Path(td))
        self.assertEqual("BLOCKED", result["status"])
        self.assertEqual([], probe.calls)

    def test_frozen_inputs_survive_callable_mutating_caller_objects(self):
        baseline, candidate, case = fixture_pair()
        original_prompt = case["prompt"]
        original_candidate_sha = candidate["artifact_sha256"]
        original_runtime = dict(case["runtime"])

        class MutatingProbe(TrustedSyntheticProbe):
            def __call__(self, request):
                result = super().__call__(request)
                if len(self.calls) == 1:
                    case["prompt"] = b"different prompt"
                    case["runtime"]["model"] = "different-model"
                    candidate["artifact_bytes"] = b"different artifact"
                    candidate["artifact_sha256"] = sha(candidate["artifact_bytes"])
                return result

        probe = MutatingProbe()
        with tempfile.TemporaryDirectory() as td:
            result = self.invoke_pair(baseline, candidate, case, probe, output_dir=Path(td))
            manifest = json.loads((Path(td) / "manifest.json").read_bytes())
        self.assertEqual("OBSERVATIONS_RECORDED", result["status"])
        self.assertEqual([original_prompt, original_prompt], [call["prompt"] for call in probe.calls])
        self.assertEqual(original_runtime, probe.calls[1]["runtime"])
        self.assertEqual(original_candidate_sha, probe.calls[1]["candidate"]["artifact_sha256"])
        self.assertEqual(sha(original_prompt), manifest["prompt_sha256"])
        self.assertEqual(original_candidate_sha, manifest["artifacts"]["candidate"]["artifact_sha256"])

    def test_manifest_binds_evaluation_plan_without_disclosing_its_contents(self):
        baseline, candidate, first = fixture_pair()
        second = dict(first, rubric=b"different private rubric", grader_identity="different-grader")
        second["rubric_sha256"] = sha(second["rubric"])
        manifests = []
        for case in (first, second):
            with tempfile.TemporaryDirectory() as td:
                result = self.invoke_pair(baseline, candidate, case, TrustedSyntheticProbe(), output_dir=Path(td))
                self.assertEqual("OBSERVATIONS_RECORDED", result["status"])
                contents = (Path(td) / "manifest.json").read_bytes()
                self.assertNotIn(case["rubric"], contents)
                self.assertNotIn(case["grader_identity"].encode(), contents)
                manifests.append(json.loads(contents))
        self.assertNotEqual(manifests[0]["evaluation_plan_sha256"], manifests[1]["evaluation_plan_sha256"])

    def test_existing_attempt_is_never_overwritten_or_executed_again(self):
        baseline, candidate, case = fixture_pair()
        probe = TrustedSyntheticProbe()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            first = self.invoke_pair(baseline, candidate, case, probe, output_dir=root)
            prior = {p.name: p.read_bytes() for p in root.iterdir()}
            second = self.invoke_pair(baseline, candidate, case, probe, output_dir=root)
            self.assertEqual("OBSERVATIONS_RECORDED", first["status"])
            self.assertEqual("BLOCKED", second["status"])
            self.assertEqual(2, len(probe.calls))
            self.assertEqual(prior, {p.name: p.read_bytes() for p in root.iterdir()})

    def test_untrusted_descriptor_fields_are_not_forwarded(self):
        baseline, candidate, case = fixture_pair()
        candidate["arbitrary"] = "MUST-NOT-BE-SENT"
        _, probe, _ = self.run_pair(baseline, candidate, case)
        self.assertNotIn("arbitrary", probe.calls[1]["candidate"])

    def test_missing_and_wrong_plan_pin_block_without_dispatch(self):
        baseline, candidate, case = fixture_pair()
        for pin in (None, "0" * 64):
            with self.subTest(pin=pin), tempfile.TemporaryDirectory() as td:
                probe = TrustedSyntheticProbe()
                result = self.runner.run_pair(baseline, candidate, case, probe, output_dir=Path(td),
                                              trusted_plan_sha256=pin)
                self.assertEqual("BLOCKED", result["status"])
                self.assertEqual([], probe.calls)
                self.assertEqual([], list(Path(td).iterdir()))

    def test_evidence_verification_requires_matching_trusted_plan(self):
        baseline, candidate, case = fixture_pair()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self.invoke_pair(baseline, candidate, case, TrustedSyntheticProbe(), output_dir=root)
            for pin in (None, "0" * 64):
                with self.assertRaises(ValueError):
                    self.runner.verify_pair_evidence(root, trusted_evidence_verifier=lambda p, d: True,
                                                     trusted_plan_sha256=pin)
            self.assertEqual("CONSISTENT_NOT_AUTHENTICATED", self.runner.verify_pair_evidence(
                root, trusted_evidence_verifier=lambda p, d: True,
                trusted_plan_sha256=plan_sha256(case))["status"])

    def test_executor_mutating_request_cannot_complete_pair(self):
        baseline, candidate, case = fixture_pair()
        def mutate(request):
            request["prompt"] = b"mutated"
            return {"execution_state": "executed", "output": b"observation"}
        result, _, files = self.run_pair(baseline, candidate, case, mutate)
        self.assertEqual("PARTIAL", result["status"])
        self.assertNotIn("manifest.json", files)

    def test_invalid_grader_digest_blocks(self):
        baseline, candidate, case = fixture_pair()
        case["grader_sha256"] = "bad"
        result, probe, _ = self.run_pair(baseline, candidate, case)
        self.assertEqual("BLOCKED", result["status"])
        self.assertEqual([], probe.calls)

    def test_self_consistent_rewritten_manifest_is_not_authentication(self):
        baseline, candidate, case = fixture_pair()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self.invoke_pair(baseline, candidate, case, TrustedSyntheticProbe(), output_dir=root)
            output = root / "candidate.output"
            output.write_bytes(b"rewritten synthetic observation")
            manifest_path = root / "manifest.json"
            manifest = json.loads(manifest_path.read_bytes())
            manifest["files"][output.name] = sha(output.read_bytes())
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            verifier = lambda path, digest: sha(path.read_bytes()) == digest
            checked = self.runner.verify_pair_evidence(root, trusted_evidence_verifier=verifier, trusted_plan_sha256=plan_sha256(case))
            self.assertEqual("CONSISTENT_NOT_AUTHENTICATED", checked["status"])
            self.assertEqual("NOT_EVALUATED", checked["evaluation_state"])
            self.assertEqual("NOT_AUTHORIZED", checked["authorization_state"])

    def test_duplicate_manifest_key_is_rejected(self):
        baseline, candidate, case = fixture_pair()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self.invoke_pair(baseline, candidate, case, TrustedSyntheticProbe(), output_dir=root)
            manifest_path = root / "manifest.json"
            data = manifest_path.read_text(encoding="utf-8")
            manifest_path.write_text(data.replace('{', '{"schema_version":1,', 1), encoding="utf-8")
            with self.assertRaises(ValueError):
                self.runner.verify_pair_evidence(root, trusted_evidence_verifier=lambda p, d: True, trusted_plan_sha256=plan_sha256(case))

    def test_runner_cannot_claim_evaluation_from_executor_assertions_or_tampered_receipt(self):
        baseline, candidate, case = fixture_pair()

        class ForgingProbe(TrustedSyntheticProbe):
            def __call__(self, request):
                self.calls.append(dict(request))
                return {"execution_state": "executed", "output": b"OK",
                        "observation_id": "forged", "grade": "PASS",
                        "verdict": "passed", "independent_evaluator": True}

        probe = ForgingProbe()
        result, _, files = self.run_pair(baseline, candidate, case, probe)
        self.assertEqual("NOT_EVALUATED", result["evaluation_state"])
        self.assertIsNone(result.get("grade"))
        self.assertIsNone(result.get("verdict"))
        self.assertEqual("NOT_AUTHORIZED", result["authorization_state"])
        self.assertNotIn(b"independent_evaluator", b"".join(files.values()))

        # Evidence integrity is checked by an explicitly injected trusted
        # verifier. No candidate/skill-provided flag or assertion can stand in
        # for this verifier.
        self.assertTrue(callable(getattr(self.runner, "verify_pair_evidence", None)))
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            self.invoke_pair(baseline, candidate, case, TrustedSyntheticProbe(), output_dir=root)
            evidence = [p for p in root.rglob("*") if p.is_file()]
            self.assertTrue(evidence)

            class TrustedTestEvidenceVerifier:
                def __call__(self, path: Path, expected_sha256: str) -> bool:
                    return path.is_file() and sha(path.read_bytes()) == expected_sha256

            trusted_verifier = TrustedTestEvidenceVerifier()
            with self.assertRaises((ValueError, RuntimeError, TypeError)):
                self.runner.verify_pair_evidence(root)
            self.runner.verify_pair_evidence(root, trusted_evidence_verifier=trusted_verifier, trusted_plan_sha256=plan_sha256(case))
            evidence[0].write_bytes(evidence[0].read_bytes() + b"tampered")
            with self.assertRaises((ValueError, RuntimeError)):
                self.runner.verify_pair_evidence(root, trusted_evidence_verifier=trusted_verifier, trusted_plan_sha256=plan_sha256(case))


if __name__ == "__main__":
    unittest.main()
