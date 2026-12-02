from __future__ import annotations

import hashlib
import io
import json
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator, FormatChecker

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import external_skill_intake as intake
import external_skill_update as update


REPO = "example-org/example-skills"
BASE_COMMIT = "a" * 40
CANDIDATE_COMMIT = "b" * 40
BASE_FILES = {
    "SKILL.md": b"---\nname: demo-skill\ndescription: Synthetic fixture\nallowed-tools: [Read]\n---\n# Demo\n",
    "LICENSE": b"MIT License\n",
}


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def source(commit: str, files: dict[str, bytes]) -> dict:
    archive_digest = sha((commit + "archive").encode())
    return {
        "type": "github_repository", "repository": REPO, "commit": commit, "subdir": "skills/demo",
        "source_url": f"https://github.com/{REPO}/tree/{commit}/skills/demo",
        "source_digest": archive_digest,
        "author": {"state": "PROVIDER_COMMIT_METADATA", "name": "Fixture", "login": "fixture", "commit_sha": commit},
    }


def receipt_and_review() -> tuple[dict, dict, dict]:
    return receipt_and_review_for(BASE_FILES)


def receipt_and_review_for(files: dict[str, bytes]) -> tuple[dict, dict, dict]:
    """Build a fresh, correctly bound intake receipt/review for exact fixture bytes."""
    baseline_source = source(BASE_COMMIT, files)
    receipt, _manifest = intake.build_receipt(baseline_source, files, scan_fn=lambda _root, today=None: ([], []))
    receipt["license_decision"] = "APPROVED"
    review = {
        "schema_version": 1,
        "receipt_sha256": intake.receipt_digest(receipt),
        "inventory_sha256": receipt["inventory_sha256"],
        "source": {"repository": REPO, "commit": BASE_COMMIT},
        "reviewer": "fixture-reviewer", "reviewed_at": "2026-11-16T00:00:00Z",
        "rationale": "Synthetic accepted baseline for deterministic update review tests.",
        "license_decision": "APPROVED", "security_decision": "APPROVED",
        "license_evidence_reference": "fixture:license", "security_evidence_reference": "fixture:security",
    }
    return receipt, review, baseline_source


def registry_for(receipt: dict, *, include_unknown: bool = False) -> dict:
    inventory = receipt["inventory_sha256"]
    anchor = {
        "kind": "skill", "name": "demo-skill", "source": "skills/demo/SKILL.md", "source_sha256": sha(b"local baseline"),
        "classification": "IMPORTED",
        "upstream": {"provider": "github", "url": f"https://github.com/{REPO}", "path": "skills/demo", "content_sha256": inventory, "version": None, "commit": BASE_COMMIT, "attribution": ["example-org"]},
        "components": [], "dependencies": [], "basis_evidence": ["fixture:review"],
        "local_modifications": {"status": "NONE", "items": []},
        "license": {"status": "VERIFIED", "spdx_id": "MIT", "attribution": ["example-org"]},
        "update_policy": "PINNED_MANUAL", "verification": {"state": "VERIFIED", "reviewed_at": "2026-11-16", "owner": "fixture"},
    }
    direct = {
        "kind": "skill", "name": "direct-user", "source": "skills/tool/SKILL.md", "source_sha256": sha(b"direct"),
        "classification": "OWN", "upstream": None, "components": [], "dependencies": [anchor["source"]], "basis_evidence": ["fixture:owned"],
        "local_modifications": {"status": "NONE", "items": []},
        "license": {"status": "NOT_APPLICABLE", "spdx_id": None, "attribution": []},
        "update_policy": "MANUAL_REVIEW", "verification": {"state": "VERIFIED", "reviewed_at": "2026-11-16", "owner": "fixture"},
    }
    transitive = {
        "kind": "workflow", "name": "workflow-user", "source": "workflows/demo/WORKFLOW.md", "source_sha256": sha(b"workflow"),
        "classification": "OWN", "upstream": None, "components": [], "dependencies": [direct["source"]], "basis_evidence": ["fixture:workflow"],
        "local_modifications": {"status": "NONE", "items": []},
        "license": {"status": "NOT_APPLICABLE", "spdx_id": None, "attribution": []},
        "update_policy": "MANUAL_REVIEW", "verification": {"state": "VERIFIED", "reviewed_at": "2026-11-16", "owner": "fixture"},
    }
    records = [anchor, direct, transitive]
    if include_unknown:
        unknown = {
            "kind": "skill", "name": "unknown-skill", "source": "skills/unknown/SKILL.md", "source_sha256": sha(b"unknown"),
            "classification": "UNKNOWN", "upstream": None, "components": [], "dependencies": [], "basis_evidence": [],
            "local_modifications": {"status": "UNKNOWN", "items": []},
            "license": {"status": "UNKNOWN", "spdx_id": None, "attribution": []},
            "update_policy": "MANUAL_REVIEW", "verification": {"state": "NOT_CLASSIFIED", "reviewed_at": None, "owner": "fixture"},
        }
        records.append(unknown)
    return {"schema_version": 1, "records": records}


def build_report(*, candidate_files: dict[str, bytes] | None = None, registry: dict | None = None, candidate_commit: str = CANDIDATE_COMMIT, candidate_modes: dict | None = None) -> dict:
    receipt, review, baseline_source = receipt_and_review()
    baseline_modes = {path: 0o644 for path in BASE_FILES}
    if registry is None:
        registry = registry_for(receipt)
    candidate_source = source(candidate_commit, candidate_files) if candidate_files is not None else None
    return update.build_update_report(
        baseline_receipt=receipt, baseline_review=review,
        baseline_source=baseline_source, baseline_files=BASE_FILES, baseline_modes=baseline_modes,
        candidate_source=candidate_source, candidate_files=candidate_files,
        candidate_modes=candidate_modes if candidate_modes is not None else ({path: 0o644 for path in candidate_files} if candidate_files else None),
        registry=registry,
    )


class ExternalSkillUpdateTests(unittest.TestCase):
    def test_same_pin_changed_inventory_blocks_unknown_comparison(self) -> None:
        """U1-PIN-01: unchanged identity cannot authorize different source bytes."""
        files = {**BASE_FILES, "LICENSE": b"Changed license bytes\n"}
        report = build_report(candidate_files=files, candidate_commit=BASE_COMMIT)
        self.assertEqual("BLOCKED", report["status"])
        self.assertEqual("BLOCKED", report["comparison_status"])
        self.assertIn("CANDIDATE_DIGEST_MISMATCH", report["blockers"])
        self.assertEqual("UNKNOWN", report["permission_changes"]["candidate_status"])
        self.assertEqual("UNKNOWN", report["executable_mode"]["status"])
        self.assertEqual("NOT_AUTHORIZED", report["authorization_state"])
        Draft202012Validator(json.loads(update.REPORT_SCHEMA.read_text(encoding="utf-8")), format_checker=FormatChecker()).validate(report)

    def test_same_pin_changed_archive_digest_blocks_even_with_identical_files(self) -> None:
        """U1-PIN-02: archive drift may be repackaging; still require fresh review."""
        receipt, review, baseline_source = receipt_and_review()
        candidate_source = {**baseline_source, "source_digest": sha(b"repacked archive")}
        modes = {path: 0o644 for path in BASE_FILES}
        report = update.build_update_report(
            baseline_receipt=receipt, baseline_review=review, baseline_source=baseline_source,
            baseline_files=BASE_FILES, baseline_modes=modes, candidate_source=candidate_source,
            candidate_files=BASE_FILES, candidate_modes=modes, registry=registry_for(receipt),
        )
        self.assertEqual("BLOCKED", report["status"])
        self.assertEqual("BLOCKED", report["comparison_status"])
        self.assertIn("CANDIDATE_DIGEST_MISMATCH", report["blockers"])
        self.assertEqual("NOT_AUTHORIZED", report["authorization_state"])
        Draft202012Validator(json.loads(update.REPORT_SCHEMA.read_text(encoding="utf-8")), format_checker=FormatChecker()).validate(report)

    def test_same_pin_repository_case_variant_is_not_a_new_source(self) -> None:
        """U1-PIN-03: GitHub repository casing cannot bypass the mismatch check."""
        receipt, review, baseline_source = receipt_and_review()
        files = {**BASE_FILES, "LICENSE": b"Changed license bytes\n"}
        candidate_source = {**baseline_source, "repository": REPO.upper()}
        modes = {path: 0o644 for path in BASE_FILES}
        report = update.build_update_report(
            baseline_receipt=receipt, baseline_review=review, baseline_source=baseline_source,
            baseline_files=BASE_FILES, baseline_modes=modes, candidate_source=candidate_source,
            candidate_files=files, candidate_modes=modes, registry=registry_for(receipt),
        )
        self.assertEqual("BLOCKED", report["status"])
        self.assertIn("CANDIDATE_DIGEST_MISMATCH", report["blockers"])

    def test_same_commit_different_subdir_remains_review_candidate(self) -> None:
        """U1-PIN-04: a different path is a new pin, not an integrity mismatch."""
        receipt, review, baseline_source = receipt_and_review()
        candidate_source = {**baseline_source, "subdir": "skills/other"}
        files = {**BASE_FILES, "LICENSE": b"Changed license bytes\n"}
        modes = {path: 0o644 for path in BASE_FILES}
        report = update.build_update_report(
            baseline_receipt=receipt, baseline_review=review, baseline_source=baseline_source,
            baseline_files=BASE_FILES, baseline_modes=modes, candidate_source=candidate_source,
            candidate_files=files, candidate_modes=modes, registry=registry_for(receipt),
        )
        self.assertEqual("NOT_READY", report["status"])
        self.assertEqual("REVIEW_REQUIRED", report["comparison_status"])
        self.assertNotIn("CANDIDATE_DIGEST_MISMATCH", report["blockers"])
        self.assertEqual("NOT_AUTHORIZED", report["authorization_state"])

    def test_valid_declarations_preserve_canonical_digest_and_merge_is_blocked(self) -> None:
        for declaration in ('allowed-tools: [Read]', 'tools: [Search]',
                            'allowed-tools: [Read]\ntools: [Search]', '"allowed-tools": [Read]'):
            with self.subTest(declaration=declaration):
                raw = f'---\nname: demo\n{declaration}\n---\n# Demo\n'.encode()
                parsed, errors = update._normalized_tool_declarations({'SKILL.md': raw})
                expected = {k: v for k, v in yaml.safe_load(declaration).items()}
                canonical = json.dumps(expected, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()
                self.assertEqual([], errors)
                self.assertEqual(sha(canonical), parsed['SKILL.md']['sha256'])
        parsed, errors = update._normalized_tool_declarations({'SKILL.md': b'---\n<<: {tools: [Read]}\nname: demo\n---\n'})
        self.assertEqual({}, parsed)
        self.assertTrue(errors)

    def test_duplicate_error_redacts_values_and_cli_blocks(self) -> None:
        sentinel = 'SENTINEL_PRIVATE_619'
        candidate = {**BASE_FILES, 'SKILL.md': f'---\nname: demo\nallowed-tools: {sentinel}\nallowed-tools: Read\n---\n'.encode()}
        receipt, review, baseline_source = receipt_and_review()
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for name, value in (('receipt.json', json.dumps(receipt)), ('review.json', json.dumps(review)),
                                ('registry.yaml', yaml.safe_dump(registry_for(receipt)))):
                (root / name).write_text(value, encoding='utf-8')
            class StdoutBuffer:
                def __init__(self):
                    self.buffer = io.BytesIO()
            output, stderr = StdoutBuffer(), io.StringIO()
            with patch.object(update.intake, 'fetch_github_source_with_modes', side_effect=[
                (baseline_source, BASE_FILES, {path: 0o644 for path in BASE_FILES}),
                (source(CANDIDATE_COMMIT, candidate), candidate, {path: 0o644 for path in candidate}),
            ]), patch.object(sys, 'stdout', output), patch.object(sys, 'stderr', stderr):
                code = update.main(['--baseline-receipt', str(root / 'receipt.json'), '--baseline-review', str(root / 'review.json'),
                                    '--candidate-repository', REPO, '--candidate-commit', CANDIDATE_COMMIT, '--registry', str(root / 'registry.yaml')])
            rendered = output.buffer.getvalue().decode()
            report = json.loads(rendered)
            Draft202012Validator(json.loads(update.REPORT_SCHEMA.read_text()), format_checker=FormatChecker()).validate(report)
            self.assertEqual(2, code)
            self.assertEqual('BLOCKED', report['status'])
            self.assertEqual('UNKNOWN', report['permission_changes']['candidate_status'])
            self.assertIn('TOOL_PERMISSION_PARSE_UNKNOWN', report['blockers'])
            self.assertEqual('NOT_AUTHORIZED', report['authorization_state'])
            self.assertNotIn(sentinel, rendered + stderr.getvalue())

    def test_duplicate_yaml_tool_declarations_fail_closed(self) -> None:
        duplicate_frontmatters = {
            "allowed-tools last value hides Shell": "allowed-tools: Shell\nallowed-tools: Read",
            "duplicate tools": "tools: [Shell]\ntools: [Read]",
            "quoted equivalent key": 'allowed-tools: Shell\n"allowed-tools": Read',
            "identical duplicate values": "allowed-tools: Read\nallowed-tools: Read",
            "flow mapping": "{name: demo-skill, description: fixture, allowed-tools: Shell, allowed-tools: Read}",
            "inline merge collision": "name: demo-skill\ndescription: fixture\n<<: {allowed-tools: Shell}\nallowed-tools: Read",
        }
        for label, frontmatter in duplicate_frontmatters.items():
            with self.subTest(case=label):
                skill = f"---\nname: demo-skill\ndescription: Synthetic fixture\n{frontmatter}\n---\n# Demo\n".encode()
                # Flow mappings contain their own top-level keys, so exercise them as
                # the complete YAML document rather than nesting them under metadata.
                if label == "flow mapping":
                    skill = f"---\n{frontmatter}\n---\n# Demo\n".encode()
                files = {**BASE_FILES, "SKILL.md": skill}
                report = build_report(candidate_files=files)
                self.assertEqual("UNKNOWN", report["permission_changes"]["candidate_status"])
                self.assertIn("TOOL_PERMISSION_PARSE_UNKNOWN", report["blockers"])
                self.assertEqual("BLOCKED", report["status"])
                self.assertEqual("NOT_AUTHORIZED", report["authorization_state"])
                self.assertEqual("REVIEW_REQUIRED", report["comparison_status"])

    def test_ambiguous_bound_baseline_is_unknown_and_blocks_even_when_candidate_is_clean(self) -> None:
        ambiguous = {
            **BASE_FILES,
            "SKILL.md": b"---\nname: demo-skill\ndescription: Synthetic fixture\nallowed-tools: Shell\nallowed-tools: Read\n---\n# Demo\n",
        }
        receipt, review, baseline_source = receipt_and_review_for(ambiguous)
        candidate_files = BASE_FILES
        candidate_source = source(CANDIDATE_COMMIT, candidate_files)
        report = update.build_update_report(
            baseline_receipt=receipt, baseline_review=review, baseline_source=baseline_source,
            baseline_files=ambiguous, baseline_modes={path: 0o644 for path in ambiguous},
            candidate_source=candidate_source, candidate_files=candidate_files,
            candidate_modes={path: 0o644 for path in candidate_files}, registry=registry_for(receipt),
        )
        self.assertEqual("UNKNOWN", report["permission_changes"]["baseline_status"])
        self.assertEqual("KNOWN", report["permission_changes"]["candidate_status"])
        self.assertIn("TOOL_PERMISSION_PARSE_UNKNOWN", report["blockers"])
        self.assertEqual("BLOCKED", report["status"])
        self.assertEqual("NOT_AUTHORIZED", report["authorization_state"])
        self.assertEqual("REVIEW_REQUIRED", report["comparison_status"])

        identical = update.build_update_report(
            baseline_receipt=receipt, baseline_review=review, baseline_source=baseline_source,
            baseline_files=ambiguous, baseline_modes={path: 0o644 for path in ambiguous},
            candidate_source=baseline_source, candidate_files=ambiguous,
            candidate_modes={path: 0o644 for path in ambiguous}, registry=registry_for(receipt),
        )
        self.assertEqual('UNCHANGED', identical['comparison_status'])
        self.assertEqual('BLOCKED', identical['status'])
        self.assertEqual('NOT_AUTHORIZED', identical['authorization_state'])

    def test_exact_accepted_pin_is_unchanged_only_when_receipt_and_inventory_match(self) -> None:
        receipt, review, baseline_source = receipt_and_review()
        report = update.build_update_report(
            baseline_receipt=receipt, baseline_review=review, baseline_source=baseline_source,
            baseline_files=BASE_FILES, baseline_modes={path: 0o644 for path in BASE_FILES},
            candidate_source=baseline_source, candidate_files=BASE_FILES,
            candidate_modes={path: 0o644 for path in BASE_FILES}, registry=registry_for(receipt),
        )
        self.assertEqual("UNCHANGED", report["comparison_status"])
        self.assertEqual("UNCHANGED", report["status"])
        self.assertEqual("APPROVED", report["license_changes"]["decision"])
        self.assertEqual([], report["blockers"])

    def test_changed_candidate_reports_permissions_license_resources_modes_and_deprecation(self) -> None:
        candidate_files = {
            "SKILL.md": b"---\nname: demo-skill\ndescription: Synthetic fixture\nallowed-tools: [Read, Write]\n---\nThis API is deprecated.\n",
            "LICENSE": b"Apache License\n",
            "scripts/helper.sh": b"#!/bin/sh\necho fixture\n",
        }
        report = build_report(candidate_files=candidate_files, candidate_modes={"SKILL.md": 0o644, "LICENSE": 0o600, "scripts/helper.sh": 0o755})
        self.assertEqual("NOT_READY", report["status"])
        self.assertEqual("REVIEW_REQUIRED", report["comparison_status"])
        self.assertEqual(["SKILL.md"], report["permission_changes"]["changed_paths"])
        self.assertEqual("REVIEW_REQUIRED", report["license_changes"]["decision"])
        self.assertEqual(["LICENSE"], report["license_changes"]["changed"])
        self.assertEqual(["scripts/helper.sh"], [row["path"] for row in report["resource_changes"]["added"]])
        self.assertEqual([{"path": "scripts/helper.sh", "mode": 0o755, "executable": True}], report["executable_mode"]["added"])
        self.assertEqual([{"path": "LICENSE", "before_mode": 0o644, "after_mode": 0o600, "before_executable": False, "after_executable": False}], report["executable_mode"]["changed"])
        self.assertIn({"path": "SKILL.md", "before": {}, "after": {"DEPRECATED": 1}}, report["deprecation_signals"])
        self.assertEqual("NOT_AUTHORIZED", report["authorization_state"])
        self.assertTrue(report["review_required"])
        self.assertEqual([], report["blockers"])
        schema = json.loads(update.REPORT_SCHEMA.read_text(encoding="utf-8"))
        Draft202012Validator(schema, format_checker=FormatChecker()).validate(report)

    def test_current_incomplete_registry_blocks_consumer_completeness_without_claiming_none(self) -> None:
        receipt, _review, _source = receipt_and_review()
        report = build_report(candidate_files=BASE_FILES, candidate_commit=BASE_COMMIT, registry=registry_for(receipt, include_unknown=True))
        self.assertEqual("UNKNOWN", report["consumer_impact"]["status"])
        self.assertFalse(report["consumer_impact"]["complete"])
        self.assertEqual(["skills/tool/SKILL.md"], report["consumer_impact"]["direct_consumers"])
        self.assertEqual(["workflows/demo/WORKFLOW.md"], report["consumer_impact"]["transitive_consumers"])
        self.assertIn("CONSUMER_LINEAGE_INCOMPLETE", report["blockers"])
        self.assertEqual("UNCHANGED", report["comparison_status"])
        self.assertEqual("BLOCKED", report["status"])

    def test_repository_registry_does_not_claim_complete_or_empty_impact_without_verified_lineage(self) -> None:
        registry_path = Path(__file__).resolve().parents[3] / "provenance/registry.yaml"
        registry = yaml.safe_load(registry_path.read_text(encoding="utf-8"))
        receipt, review, baseline_source = receipt_and_review()
        baseline_modes = {path: 0o644 for path in BASE_FILES}
        report = update.build_update_report(
            baseline_receipt=receipt, baseline_review=review,
            baseline_source=baseline_source, baseline_files=BASE_FILES,
            baseline_modes=baseline_modes, candidate_source=baseline_source,
            candidate_files=BASE_FILES, candidate_modes=baseline_modes,
            registry=registry,
        )

        self.assertEqual("UNKNOWN", report["consumer_impact"]["status"])
        self.assertFalse(report["consumer_impact"]["complete"])
        self.assertIn("ACCEPTED_LINEAGE_NOT_FOUND", report["blockers"])
        self.assertIn("CONSUMER_LINEAGE_INCOMPLETE", report["blockers"])
        self.assertEqual("BLOCKED", report["status"])

    def test_dependency_cycles_terminate_and_mark_impact_incomplete(self) -> None:
        receipt, _review, _source = receipt_and_review()
        registry = registry_for(receipt)
        registry["records"][0]["dependencies"] = ["workflows/demo/WORKFLOW.md"]
        report = build_report(candidate_files=BASE_FILES, candidate_commit=BASE_COMMIT, registry=registry)
        self.assertFalse(report["consumer_impact"]["complete"])
        self.assertTrue(any("cycle detected" in error for error in report["consumer_impact"]["errors"]))
        self.assertIn("CONSUMER_LINEAGE_INCOMPLETE", report["blockers"])

    def test_missing_consumer_edge_target_marks_impact_incomplete(self) -> None:
        receipt, _review, _source = receipt_and_review()
        registry = registry_for(receipt)
        registry["records"][1]["dependencies"] = ["skills/missing/SKILL.md"]
        report = build_report(candidate_files=BASE_FILES, candidate_commit=BASE_COMMIT, registry=registry)
        self.assertFalse(report["consumer_impact"]["complete"])
        self.assertTrue(any("missing" in error for error in report["consumer_impact"]["errors"]))
        self.assertIn("CONSUMER_LINEAGE_INCOMPLETE", report["blockers"])

    def test_unavailable_candidate_is_blocked_and_never_reported_unchanged(self) -> None:
        report = build_report(candidate_files=None)
        self.assertEqual("BLOCKED", report["comparison_status"])
        self.assertEqual("BLOCKED", report["status"])
        self.assertIn("CANDIDATE_SOURCE_UNAVAILABLE", report["blockers"])
        schema = json.loads(update.REPORT_SCHEMA.read_text(encoding="utf-8"))
        Draft202012Validator(schema, format_checker=FormatChecker()).validate(report)

    def test_unavailable_candidate_does_not_invent_license_removal(self) -> None:
        # UNAVAILABLE-01: an unobserved candidate cannot establish a license diff.
        report = build_report(candidate_files=None)
        self.assertEqual("BLOCKED", report["status"])
        self.assertEqual("BLOCKED", report["comparison_status"])
        self.assertEqual("NOT_AUTHORIZED", report["authorization_state"])
        self.assertIn("CANDIDATE_SOURCE_UNAVAILABLE", report["blockers"])
        self.assertIn("EXECUTABLE_MODE_UNKNOWN", report["blockers"])
        changes = report["license_changes"]
        self.assertEqual([{"path": "LICENSE", "sha256": sha(BASE_FILES["LICENSE"])}], changes["before"])
        for field in ("after", "added", "removed", "changed"):
            self.assertEqual([], changes[field], field)
        self.assertEqual("UNKNOWN", changes["decision"])
        Draft202012Validator(json.loads(update.REPORT_SCHEMA.read_text(encoding="utf-8")), format_checker=FormatChecker()).validate(report)

    def test_observed_candidate_without_license_reports_removal(self) -> None:
        # UNAVAILABLE-02: a fetched inventory without LICENSE is actual evidence.
        report = build_report(candidate_files={"SKILL.md": BASE_FILES["SKILL.md"]})
        self.assertNotIn("CANDIDATE_SOURCE_UNAVAILABLE", report["blockers"])
        self.assertEqual("NOT_AUTHORIZED", report["authorization_state"])
        self.assertEqual(["LICENSE"], report["license_changes"]["removed"])
        self.assertEqual("REVIEW_REQUIRED", report["license_changes"]["decision"])
        Draft202012Validator(json.loads(update.REPORT_SCHEMA.read_text(encoding="utf-8")), format_checker=FormatChecker()).validate(report)

    def test_missing_baseline_mode_evidence_blocks_a_clean_unchanged_result(self) -> None:
        receipt, review, baseline_source = receipt_and_review()
        report = update.build_update_report(
            baseline_receipt=receipt, baseline_review=review, baseline_source=baseline_source,
            baseline_files=BASE_FILES, baseline_modes={path: None for path in BASE_FILES},
            candidate_source=baseline_source, candidate_files=BASE_FILES,
            candidate_modes={path: 0o644 for path in BASE_FILES}, registry=registry_for(receipt),
        )
        self.assertEqual("UNCHANGED", report["comparison_status"])
        self.assertEqual("BLOCKED", report["status"])
        self.assertIn("EXECUTABLE_MODE_UNKNOWN", report["blockers"])

    def test_unavailable_baseline_has_schema_valid_blocked_report(self) -> None:
        receipt, review, _baseline_source = receipt_and_review()
        report = update._baseline_unavailable_report(
            receipt, review, registry_for(receipt),
            {"repository": REPO, "commit": CANDIDATE_COMMIT, "subdir": "skills/demo"},
            "IntakeError", "BASELINE_DIGEST_MISMATCH",
        )
        schema = json.loads(update.REPORT_SCHEMA.read_text(encoding="utf-8"))
        Draft202012Validator(schema, format_checker=FormatChecker()).validate(report)
        self.assertEqual("BLOCKED", report["status"])
        self.assertIn("BASELINE_DIGEST_MISMATCH", report["blockers"])

    def test_cli_reuses_baseline_subdirectory_and_emits_review_report(self) -> None:
        receipt, review, baseline_source = receipt_and_review()
        registry = registry_for(receipt)
        candidate_source = source(CANDIDATE_COMMIT, BASE_FILES)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            receipt_path, review_path, registry_path = root / "receipt.json", root / "review.json", root / "registry.yaml"
            receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
            review_path.write_text(json.dumps(review), encoding="utf-8")
            registry_path.write_text(yaml.safe_dump(registry), encoding="utf-8")

            class StdoutBuffer:
                def __init__(self) -> None:
                    self.buffer = io.BytesIO()

            output = StdoutBuffer()
            with patch.object(update.intake, "fetch_github_source_with_modes", side_effect=[
                (baseline_source, BASE_FILES, {path: 0o644 for path in BASE_FILES}),
                (candidate_source, BASE_FILES, {path: 0o644 for path in BASE_FILES}),
            ]) as fetch, patch.object(sys, "stdout", output):
                status = update.main([
                    "--baseline-receipt", str(receipt_path), "--baseline-review", str(review_path),
                    "--candidate-repository", REPO, "--candidate-commit", CANDIDATE_COMMIT,
                    "--registry", str(registry_path),
                ])
            self.assertEqual(0, status)
            self.assertEqual("skills/demo", fetch.call_args_list[1].args[2])
            report = json.loads(output.buffer.getvalue())
            self.assertEqual("REVIEW_REQUIRED", report["comparison_status"])
            self.assertEqual(CANDIDATE_COMMIT, report["candidate"]["commit"])

    def test_cli_same_pin_inventory_mismatch_emits_blocked_report(self) -> None:
        receipt, review, baseline_source = receipt_and_review()
        candidate_files = {**BASE_FILES, "LICENSE": b"Changed license bytes\n"}
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            receipt_path, review_path, registry_path = root / "receipt.json", root / "review.json", root / "registry.yaml"
            receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
            review_path.write_text(json.dumps(review), encoding="utf-8")
            registry_path.write_text(yaml.safe_dump(registry_for(receipt)), encoding="utf-8")

            class StdoutBuffer:
                def __init__(self) -> None:
                    self.buffer = io.BytesIO()

            output = StdoutBuffer()
            with patch.object(update.intake, "fetch_github_source_with_modes", side_effect=[
                (baseline_source, BASE_FILES, {path: 0o644 for path in BASE_FILES}),
                (baseline_source, candidate_files, {path: 0o644 for path in candidate_files}),
            ]), patch.object(sys, "stdout", output):
                status = update.main([
                    "--baseline-receipt", str(receipt_path), "--baseline-review", str(review_path),
                    "--candidate-repository", REPO, "--candidate-commit", BASE_COMMIT,
                    "--registry", str(registry_path),
                ])
            self.assertEqual(2, status)
            report = json.loads(output.buffer.getvalue())
            Draft202012Validator(json.loads(update.REPORT_SCHEMA.read_text(encoding="utf-8")), format_checker=FormatChecker()).validate(report)
            self.assertEqual("BLOCKED", report["status"])
            self.assertEqual("BLOCKED", report["comparison_status"])
            self.assertIn("CANDIDATE_DIGEST_MISMATCH", report["blockers"])
            self.assertEqual("UNKNOWN", report["permission_changes"]["candidate_status"])
            self.assertEqual("NOT_AUTHORIZED", report["authorization_state"])

    def test_cli_fetch_failure_emits_blocked_report_for_requested_candidate(self) -> None:
        receipt, review, baseline_source = receipt_and_review()
        registry = registry_for(receipt)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            receipt_path, review_path, registry_path = root / "receipt.json", root / "review.json", root / "registry.yaml"
            receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
            review_path.write_text(json.dumps(review), encoding="utf-8")
            registry_path.write_text(yaml.safe_dump(registry), encoding="utf-8")

            class StdoutBuffer:
                def __init__(self) -> None:
                    self.buffer = io.BytesIO()

            output = StdoutBuffer()
            with patch.object(update.intake, "fetch_github_source_with_modes", side_effect=[
                (baseline_source, BASE_FILES, {path: 0o644 for path in BASE_FILES}),
                intake.IntakeError("synthetic unavailable source"),
            ]), patch.object(sys, "stdout", output):
                status = update.main([
                    "--baseline-receipt", str(receipt_path), "--baseline-review", str(review_path),
                    "--candidate-repository", REPO, "--candidate-commit", CANDIDATE_COMMIT,
                    "--registry", str(registry_path),
                ])
            self.assertEqual(2, status)
            report = json.loads(output.buffer.getvalue())
            self.assertEqual("BLOCKED", report["comparison_status"])
            self.assertEqual(CANDIDATE_COMMIT, report["candidate"]["commit"])
            self.assertIn("CANDIDATE_SOURCE_UNAVAILABLE", report["blockers"])
            # UNAVAILABLE-03: the real CLI fetch-failure path has the same contract.
            self.assertEqual("BLOCKED", report["status"])
            self.assertEqual("NOT_AUTHORIZED", report["authorization_state"])
            self.assertIn("EXECUTABLE_MODE_UNKNOWN", report["blockers"])
            self.assertEqual([{"path": "LICENSE", "sha256": sha(BASE_FILES["LICENSE"])}], report["license_changes"]["before"])
            for field in ("after", "added", "removed", "changed"):
                self.assertEqual([], report["license_changes"][field], field)
            self.assertEqual("UNKNOWN", report["license_changes"]["decision"])
            Draft202012Validator(json.loads(update.REPORT_SCHEMA.read_text(encoding="utf-8")), format_checker=FormatChecker()).validate(report)

    def test_baseline_inventory_or_approval_mismatch_fails_closed(self) -> None:
        receipt, review, baseline_source = receipt_and_review()
        with self.assertRaisesRegex(update.UpdateError, "inventory does not match"):
            update.build_update_report(
                baseline_receipt=receipt, baseline_review=review, baseline_source=baseline_source,
                baseline_files={"SKILL.md": b"changed"}, baseline_modes={},
                candidate_source=baseline_source, candidate_files=BASE_FILES, candidate_modes={}, registry=registry_for(receipt),
            )
        bad_review = dict(review, receipt_sha256="0" * 64)
        with self.assertRaisesRegex(update.UpdateError, "lacks a valid approval"):
            update.build_update_report(
                baseline_receipt=receipt, baseline_review=bad_review, baseline_source=baseline_source,
                baseline_files=BASE_FILES, baseline_modes={path: 0o644 for path in BASE_FILES}, candidate_source=baseline_source,
                candidate_files=BASE_FILES, candidate_modes={path: 0o644 for path in BASE_FILES}, registry=registry_for(receipt),
            )

    def test_report_schema_is_valid_and_deterministic(self) -> None:
        schema = json.loads(update.REPORT_SCHEMA.read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(schema)
        receipt, review, baseline_source = receipt_and_review()
        registry = registry_for(receipt)
        before = json.dumps({"receipt": receipt, "review": review, "registry": registry}, sort_keys=True)
        report_a = build_report(candidate_files=BASE_FILES, candidate_commit=BASE_COMMIT)
        report_b = build_report(candidate_files=BASE_FILES, candidate_commit=BASE_COMMIT)
        self.assertEqual(report_a, report_b)
        Draft202012Validator(schema, format_checker=FormatChecker()).validate(report_a)
        update.build_update_report(
            baseline_receipt=receipt, baseline_review=review, baseline_source=baseline_source,
            baseline_files=BASE_FILES, baseline_modes={path: 0o644 for path in BASE_FILES},
            candidate_source=baseline_source, candidate_files=BASE_FILES,
            candidate_modes={path: 0o644 for path in BASE_FILES}, registry=registry,
        )
        self.assertEqual(before, json.dumps({"receipt": receipt, "review": review, "registry": registry}, sort_keys=True))


if __name__ == "__main__":
    unittest.main()
