"""Characterize the existing receipt wrapper before any pure-validator extraction."""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/eval"))
import receipt


class ReceiptWrapperCompatibilityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.output = Path(self.tmp.name) / "output.txt"
        self.output.write_text("synthetic output\n", encoding="utf-8")
        self.trace = Path(self.tmp.name) / "trace.txt"
        self.trace.write_text("synthetic trace\n", encoding="utf-8")
        self.revision = receipt.current_source_revision(ROOT)
        version, digest = receipt.current_component_identity(ROOT, "commerce-product-deep-dive")
        self.args = argparse.Namespace(
            case_id="case-001-premium-vs-generic", status="PASS", evidence_scope="current-version",
            source_revision=self.revision, component="commerce-product-deep-dive",
            component_version=version, component_digest=digest, provider="fixture", model_id="fixture",
            reasoning="none", catalog=["commerce-product-deep-dive"], prompt="fixture",
            output=str(self.output), tool_trace=str(self.trace), reviewer="fixture", assisted=False, note=None,
        )

    def _record(self, status="PASS", scope="current-version"):
        args = copy.deepcopy(self.args)
        args.status, args.evidence_scope = status, scope
        if status == "NOT_RUN":
            args.output = args.tool_trace = None
            args.note = "synthetic not run"
        if scope == "historical":
            args.source_revision = "a" * 40
        return receipt.create_receipt(args)

    def _validate(self, record, revision=None):
        return receipt.validate_receipt_data(record, root=ROOT, current_revision=revision or self.revision)

    def test_pass_fail_not_run_historical_and_external_paths(self):
        # These output and trace paths are deliberately outside the source root.
        for status in ("PASS", "FAIL", "NOT_RUN"):
            with self.subTest(status=status):
                record = self._record(status)
                self.assertEqual([], self._validate(record))
                if status != "NOT_RUN":
                    self.assertTrue(Path(record["execution"]["actual_output_path"]).is_absolute())
                    self.assertTrue(Path(record["execution"]["tool_trace_path"]).is_absolute())
        self.assertEqual([], self._validate(self._record(scope="historical")))

    def test_case_identity_and_input_hash_errors_keep_order(self):
        record = self._record()
        record["case"].update(target="foreign", input_path="foreign/input", rubric_path="foreign/rubric",
                              input_sha256="0" * 64, rubric_sha256="1" * 64)
        self.assertEqual([
            "stale evidence: case target mismatch", "stale evidence: input path mismatch",
            "stale evidence: rubric path mismatch", "stale evidence: input digest mismatch",
            "stale evidence: rubric digest mismatch",
        ], self._validate(record))

    def test_output_trace_missing_or_changed_and_order(self):
        record = self._record()
        self.output.write_text("changed", encoding="utf-8")
        self.trace.write_text("changed", encoding="utf-8")
        self.assertEqual(["runtime evidence output digest mismatch", "runtime evidence tool trace digest mismatch"],
                         self._validate(record))
        self.output.unlink()
        self.trace.unlink()
        self.assertEqual(["runtime evidence output is missing", "runtime evidence tool trace is missing"],
                         self._validate(record))

    def test_fallback_errors_are_not_lost(self):
        record = self._record()
        with mock.patch.object(receipt, "component_identity_at_revision", side_effect=ValueError("snapshot unavailable")):
            self.assertEqual([], self._validate(record))
            self.assertEqual(["snapshot unavailable", "stale evidence: source revision mismatch"],
                             self._validate(record, revision="b" * 40))

    def test_unknown_case_stops_after_case_lookup(self):
        record = self._record()
        record["case"]["id"] = "unknown-synthetic-case"
        errors = self._validate(record)
        self.assertEqual(["'unknown case id: unknown-synthetic-case'"], errors)

    def test_resolved_checks_use_supplied_digests_without_file_access(self):
        record = self._record()
        _, definition = receipt.find_case(ROOT, record["case"]["id"])
        resolved_case = {
            "target": record["case"]["target"], "input_path": definition["input"],
            "rubric_path": definition["rubric"],
            "input_sha256": receipt.sha256_file(ROOT / definition["input"]),
            "rubric_sha256": receipt.sha256_file(ROOT / definition["rubric"]),
        }
        output = {"state": "VERIFIED", "sha256": record["execution"]["actual_output_sha256"]}
        trace = {"state": "VERIFIED", "sha256": record["execution"]["tool_trace_sha256"]}
        identity = {"version": record["component"]["version"], "content_sha256": record["component"]["content_sha256"]}
        with mock.patch.object(Path, "open", side_effect=AssertionError("unexpected file access")):
            self.assertEqual([], receipt._compare_resolved_case(record["case"], resolved_case))
            self.assertEqual([], receipt._compare_resolved_runtime_files("PASS", record["execution"], output, trace))
            self.assertEqual([], receipt._compare_resolved_component(record["component"], identity))

    def test_resolved_file_states_are_distinct_and_fail_closed(self):
        record = self._record()
        execution = record["execution"]
        absent = {"state": "ABSENT", "sha256": None}
        missing = {"state": "MISSING", "sha256": None}
        wrong = {"state": "VERIFIED", "sha256": "0" * 64}
        self.assertEqual(["runtime evidence output is missing", "runtime evidence tool trace digest mismatch"],
                         receipt._compare_resolved_runtime_files("PASS", execution, missing, wrong))
        self.assertEqual(["runtime evidence output is missing", "runtime evidence tool trace is missing"],
                         receipt._compare_resolved_runtime_files("PASS", execution, absent, absent))
        no_files = dict(execution, actual_output_path=None, tool_trace_path=None)
        self.assertEqual([], receipt._compare_resolved_runtime_files("NOT_RUN", no_files, absent, absent))
        self.assertEqual(["runtime evidence output is missing", "runtime evidence tool trace is missing"],
                         receipt._compare_resolved_runtime_files("PASS", execution, {"state": "UNKNOWN"},
                                                                 {"state": "UNKNOWN"}))

    def test_missing_resolved_case_and_component_identity_never_match(self):
        record = self._record()
        self.assertEqual([
            "stale evidence: case target mismatch", "stale evidence: input path mismatch",
            "stale evidence: rubric path mismatch", "stale evidence: input digest mismatch",
            "stale evidence: rubric digest mismatch",
        ], receipt._compare_resolved_case(record["case"], {}))
        self.assertEqual(["stale evidence: component version mismatch",
                          "stale evidence: component content digest mismatch"],
                         receipt._compare_resolved_component(record["component"], {}))

    def _u2_inputs(self, record):
        _, definition = receipt.find_case(ROOT, record["case"]["id"])
        return {
            "schema": json.loads((ROOT / "scripts/eval/schemas/evidence-record.schema.json").read_text()),
            "resolved_case": {"id": record["case"]["id"], "target": record["case"]["target"], "mode": definition["mode"],
                "input_path": definition["input"], "rubric_path": definition["rubric"],
                "input_sha256": receipt.sha256_file(ROOT / definition["input"]),
                "rubric_sha256": receipt.sha256_file(ROOT / definition["rubric"])},
            "output": {"state": "VERIFIED", "sha256": record["execution"]["actual_output_sha256"]},
            "trace": {"state": "VERIFIED", "sha256": record["execution"]["tool_trace_sha256"]},
            "identity": {**record["component"], "source_revision": record["source_revision"]},
        }

    def test_u2_validates_entire_receipt_without_file_access(self):
        record = self._record()
        inputs = self._u2_inputs(record)
        with mock.patch.object(Path, "open", side_effect=AssertionError("unexpected file access")):
            self.assertEqual([], receipt.validate_u2_resolved_receipt(record, **inputs))

    def test_u2_schema_pin_matches_repository_canonical_schema(self):
        schema = self._u2_inputs(self._record())["schema"]
        encoded = json.dumps(schema, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                             allow_nan=False).encode("utf-8")
        self.assertEqual(receipt.U2_RECEIPT_SCHEMA_CANONICAL_SHA256, hashlib.sha256(encoded).hexdigest())

    def test_u2_rejects_foreign_case_even_with_same_inputs_and_target(self):
        record = self._record()
        inputs = self._u2_inputs(record)
        inputs["resolved_case"]["id"] = "foreign-case"
        self.assertIn("U2 case ID mismatch", receipt.validate_u2_resolved_receipt(record, **inputs))

    def test_u2_rejects_mismatched_execution_mode(self):
        record = self._record()
        inputs = self._u2_inputs(record)
        inputs["resolved_case"]["mode"] = "natural-routing" if record["case"]["mode"] == "explicit" else "explicit"
        self.assertIn("U2 case mode mismatch", receipt.validate_u2_resolved_receipt(record, **inputs))

    def test_u2_rejects_incomplete_schema_even_when_digests_match(self):
        record = self._record()
        inputs = self._u2_inputs(record)
        inputs["schema"] = {}
        record["execution"]["actual_output_sha256"] = "x"
        inputs["output"]["sha256"] = "x"
        self.assertTrue(receipt.validate_u2_resolved_receipt(record, **inputs))

    def test_u2_incomplete_schema_and_malformed_artifact_return_error(self):
        record = self._record()
        inputs = self._u2_inputs(record)
        inputs["schema"] = {}
        record["runtime_artifact"] = ["bad"]
        self.assertTrue(receipt.validate_u2_resolved_receipt(record, **inputs))

    def test_u2_rejects_modified_schema_and_malformed_canonical_inputs(self):
        record = self._record()
        inputs = self._u2_inputs(record)
        inputs["schema"]["required"] = []
        self.assertTrue(receipt.validate_u2_resolved_receipt(record, **inputs))
        for field, malformed in (("runtime_artifact", ["bad"]), ("case", []),
                                 ("runtime", None), ("execution", "invalid")):
            with self.subTest(field=field):
                candidate = copy.deepcopy(record)
                candidate[field] = malformed
                self.assertTrue(receipt.validate_u2_resolved_receipt(candidate, **self._u2_inputs(record)))

    def test_u2_rejects_unknown_status_missing_output_and_empty_identity(self):
        record = self._record()
        inputs = self._u2_inputs(record)
        for mutation in ("invalid_status", "missing_output", "empty_identity"):
            with self.subTest(mutation=mutation):
                candidate = copy.deepcopy(record)
                args = copy.deepcopy(inputs)
                if mutation == "invalid_status":
                    candidate["evaluation"]["status"] = "BROKEN"
                elif mutation == "missing_output":
                    candidate["execution"]["actual_output_path"] = None
                    candidate["execution"]["actual_output_sha256"] = None
                    args["output"] = {"state": "ABSENT", "sha256": None}
                else:
                    candidate["component"]["version"] = ""
                    args["identity"]["version"] = ""
                self.assertTrue(receipt.validate_u2_resolved_receipt(candidate, **args))


if __name__ == "__main__":
    unittest.main()
