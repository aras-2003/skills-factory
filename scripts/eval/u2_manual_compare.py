"""Offline synthetic U2 diagnostic; never executes skill code or authorizes release.

Caller-supplied pins only establish consistency. A real authenticated executor,
independent review, model/runtime attestation and promotion are NOT provided.
The source roots and output directory must be private and quiescent throughout.
"""
from __future__ import annotations

import argparse
import base64
import binascii
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
import sys
from typing import Any

from scripts.eval import assertions, evaluation_report, u2_pair_runner
from scripts.security import external_skill_intake, u2_lineage

_LINEAGE_REASONS = frozenset({
    "ADAPTATION_CHANGE_MISMATCH", "ADAPTATION_EVIDENCE_MISSING", "ADAPTATION_IDENTITY_MISMATCH",
    "ADAPTATION_MODE_UNREVIEWED", "ADAPTATION_REVIEW_MISSING", "EVIDENCE_PIN_MISMATCH",
    "EXTERNAL_EVIDENCE_INVALID", "EXTERNAL_EVIDENCE_MISSING", "IMPORTED_CONTENT_MISMATCH",
    "INTAKE_REVIEW_NOT_APPROVED", "LICENSE_EVIDENCE_MISMATCH", "LICENSE_EVIDENCE_MISSING",
    "LICENSE_UNVERIFIED", "LINEAGE_CYCLE", "LINEAGE_SOURCE_MISMATCH", "LINEAGE_SOURCE_MISSING",
    "LINEAGE_UNVERIFIED", "REGISTRY_IDENTITY_MISMATCH", "REGISTRY_PIN_MISMATCH", "REGISTRY_SCHEMA_MISMATCH",
    "SECURITY_REVIEW_BLOCKED", "SECURITY_SCAN_BLOCKED", "SOURCE_GIT_UNAVAILABLE", "SOURCE_PATH_INVALID",
    "SOURCE_REVISION_INVALID", "SOURCE_REVISION_MISMATCH", "SOURCE_ROOT_INVALID", "SOURCE_TREE_INCOMPLETE",
    "SOURCE_TREE_INVALID", "SOURCE_TREE_MISMATCH", "UPSTREAM_ARCHIVE_MISMATCH", "UPSTREAM_LINEAGE_MISMATCH",
    "UPSTREAM_MODE_UNKNOWN", "UPSTREAM_SKILL_AMBIGUOUS", "LINEAGE_EVIDENCE_INVALID",
})


class _LineageBlocked(ValueError):
    pass


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _json_bytes(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def synthetic_backend(request: dict[str, Any]) -> dict[str, Any]:
    """Fixed inert observation; candidate bytes are never interpreted or executed."""
    return {"execution_state": "executed", "output": b"synthetic observed response"}


def _blocked(reason: str) -> dict[str, Any]:
    return {"status": "BLOCKED", "reasons": [reason], "delta": None,
            "authorization_state": "NOT_AUTHORIZED", "runtime_attestation": "UNKNOWN",
            "model_attestation": "UNKNOWN", "evaluator_independence": "UNKNOWN",
            "evidence_class": "SYNTHETIC_TEST_ONLY"}


def _decode_external(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError("invalid external evidence")
    decoded = {}
    for key, row in value.items():
        if not isinstance(key, str) or not isinstance(row, dict) or "archive" in row:
            raise ValueError("invalid external evidence")
        item = dict(row)
        archive = item.pop("archive_b64", None)
        if not isinstance(archive, str) or len(archive) > 30_000_000:
            raise ValueError("invalid archive")
        item["archive"] = base64.b64decode(archive, validate=True)
        decoded[key] = item
    return decoded


def _bound_record(record: Any, pin: Any, side: dict[str, Any], kind: str) -> bool:
    if not isinstance(record, dict) or not isinstance(pin, str):
        return False
    return (external_skill_intake.canonical_digest(record) == pin and record.get("kind") == kind
            and record.get("reviewer") == "SYNTHETIC_ONLY"
            and all(record.get(k) == side.get(k) for k in ("source_revision", "root_source", "registry_sha256")))


def _side(value: Any, label: str) -> tuple[dict[str, Any], dict[str, Any]]:
    if not isinstance(value, dict) or set(value) != {"snapshot_root", "source_revision", "root_source", "registry_sha256", "external_evidence", "external_evidence_pins"}:
        raise _LineageBlocked(f"{label.upper()}_LINEAGE_SOURCE_INPUT_INVALID")
    try:
        root = Path(value["snapshot_root"])
    except (ValueError, TypeError):
        raise _LineageBlocked(f"{label.upper()}_LINEAGE_SOURCE_INPUT_INVALID") from None
    try:
        external = _decode_external(value["external_evidence"])
    except (ValueError, TypeError, binascii.Error):
        raise _LineageBlocked(f"{label.upper()}_LINEAGE_EXTERNAL_EVIDENCE_INVALID") from None
    lineage = u2_lineage.verify_lineage(root, value["source_revision"], value["root_source"],
                                       external,
                                       trusted_registry_sha256=value["registry_sha256"],
                                       trusted_evidence_pins=value["external_evidence_pins"])
    if lineage["status"] != "READY":
        reasons = lineage.get("reasons", [])
        reason = reasons[0] if isinstance(reasons, list) and reasons and reasons[0] in _LINEAGE_REASONS else "UNKNOWN"
        raise _LineageBlocked(f"{label.upper()}_LINEAGE_{reason}")
    # Revalidate and derive bytes from the same commit, rather than accepting
    # artifact bytes, classifications, hashes or scores supplied by the caller.
    try:
        snapshot = u2_lineage._snapshot(root, value["source_revision"])
    except u2_lineage._Blocked as exc:
        reason = str(exc)
        raise _LineageBlocked(f"{label.upper()}_LINEAGE_{reason if reason in _LINEAGE_REASONS else 'UNKNOWN'}") from None
    data = snapshot[value["root_source"]][0]
    row = next(item for item in lineage["lineage"] if item["source"] == value["root_source"])
    if _sha(data) != row["source_sha256"]:
        raise ValueError("source changed")
    return ({"label": label, "source_revision": value["source_revision"], "artifact_bytes": data,
             "artifact_sha256": _sha(data), "classification": row["classification"]}, lineage)


def _case(plan: Any, pin: Any) -> tuple[dict[str, Any], list[dict[str, str]]]:
    if not isinstance(plan, dict) or external_skill_intake.canonical_digest(plan) != pin:
        raise ValueError("plan mismatch")
    if set(plan) != {"case_id", "prompt", "rubric", "grader_identity", "mode"}:
        raise ValueError("plan invalid")
    if plan["grader_identity"] != "synthetic-deterministic-assertions-v1" or plan["mode"] != "manual-paired-test":
        raise ValueError("evaluator missing")
    case_id, prompt = plan["case_id"], plan["prompt"]
    if not isinstance(case_id, str) or not case_id or len(case_id) > 128 or not isinstance(prompt, str) or not prompt or len(prompt) > 8192:
        raise ValueError("plan invalid")
    rubric = plan["rubric"]
    if not isinstance(rubric, dict) or set(rubric) != {"assertions"} or not isinstance(rubric["assertions"], dict) or set(rubric["assertions"]) != {"deterministic"}:
        raise ValueError("rubric invalid")
    checks = rubric["assertions"]["deterministic"]
    if not isinstance(checks, list) or not 1 <= len(checks) <= 32:
        raise ValueError("rubric invalid")
    for check in checks:
        if not isinstance(check, dict) or len(check) != 1:
            raise ValueError("rubric invalid")
        key, val = next(iter(check.items()))
        if key not in {"contains", "not_contains"} or not isinstance(val, str) or not val or len(val) > 512:
            raise ValueError("rubric invalid")
    prompt_bytes, rubric_bytes = prompt.encode(), _json_bytes(rubric)
    runtime = {"provider": "synthetic-inert-test", "model": "synthetic-no-model", "reasoning": "fixed",
               "tools_sha256": _sha(b"no-tools"), "channel": "TEST"}
    case = {"case_id": case_id, "mode": plan["mode"], "prompt": prompt_bytes, "prompt_sha256": _sha(prompt_bytes),
            "rubric": rubric_bytes, "rubric_sha256": _sha(rubric_bytes),
            "expected_assertions": [f"assertion-{i}" for i in range(len(checks))],
            "grader_identity": plan["grader_identity"], "grader_sha256": _sha(Path(assertions.__file__).read_bytes()),
            "runtime": runtime, "runtime_sha256": _sha(_json_bytes(runtime))}
    return case, checks


def _write(directory: Path, name: str, obj: Any) -> None:
    u2_pair_runner._write_once(directory, name, _json_bytes(obj) + b"\n")


def _report(side: dict[str, Any], case: dict[str, Any], checks: list[dict], output_file: Path, root: Path) -> tuple[dict, list[bool]]:
    data = output_file.read_bytes()
    output = data.decode("utf-8")
    grades = [assertions.evaluate(output, {"assertions": {"deterministic": [check]}})[0] for check in checks]
    evidence_hash = _sha(data)
    profile = {"profile_id": "synthetic-deterministic", "version": "1", "calibration_status": "PROPOSED",
               "dimensions": [{"name": "fixture_assertions", "weight": 100, "critical": True}],
               "excluded_dimensions": [], "thresholds": {"pass_minimum": 8.5, "critical_dimension_minimum": 7, "reject_below": 5}}
    comparator = {key: None for key in ("id", "version", "source_sha", "score", "profile_id", "profile_version", "evalset_id", "evalset_version", "case_ids", "assertion_ids", "runtime_identity")}
    comparator["not_applicable_reason"] = "Synthetic diagnostic only; no authenticated final comparator."
    case_id = case["case_id"]
    report = {"schema_version": "1.0", "evaluation_id": f"synthetic-{side['label']}",
              "skill_id": "synthetic-inert", "candidate_version": "synthetic-only", "source_sha": side["source_revision"],
              "runtime": {"provider": "synthetic", "model_id": None, "tool_identity": ["inert-test"]},
              "evaluation_profile": profile, "evalset": {"id": "synthetic", "version": case["rubric_sha256"]},
              "comparator": comparator, "evaluated_at": datetime.now(timezone.utc).isoformat(),
              "evidence_receipts": [{"ref": output_file.relative_to(root).as_posix(), "sha256": evidence_hash}],
              "strengths": [], "strengths_empty_reason": "Synthetic diagnostic; no real skill assessment.",
              "weaknesses": [], "weaknesses_empty_reason": "Synthetic diagnostic; no real skill assessment.",
              "reasoning": "Inert fixture output evaluated by deterministic assertions; no model, release or review attestation.",
              "assertions": [{"id": f"assertion-{i}", "case_id": case_id, "dimension": "fixture_assertions",
                              "required": True, "importance": 1, "execution_state": "executed", "grade": int(ok),
                              "evidence_refs": [evidence_hash], "blocking_gate": True} for i, ok in enumerate(grades)],
              "cases": [{"case_id": case_id, "execution_state": "executed", "execution_reason": None,
                         "outcome": "passed" if all(grades) else "failed", "evaluation_status": "PASS" if all(grades) else "FAIL",
                         "compatibility_status": "NOT_APPLICABLE"}],
              "decision": {"blocking_gates": [], "next_actions": ["Obtain authenticated runtime and independent review."]}}
    report.update(evaluation_report.calculate_report(report))
    errors = evaluation_report.validate_report(report, root=root)
    if errors:
        raise ValueError("invalid generated v1 report: " + "; ".join(errors))
    return report, grades


def _run_job(job: Any, *, evidence_dir: Path) -> dict[str, Any]:
    if not isinstance(job, dict) or job.get("backend") != "synthetic-inert-v1":
        return _blocked("BACKEND_UNAVAILABLE")
    try:
        safe_directory = (isinstance(evidence_dir, Path) and not evidence_dir.is_symlink()
                          and evidence_dir.is_dir() and not any(evidence_dir.iterdir()))
    except OSError:
        safe_directory = False
    if not safe_directory:
        return _blocked("EVIDENCE_DIRECTORY_UNSAFE")
    try:
        if job.get("schema_version") != 1:
            return _blocked("JOB_INVALID")
        plan = job.get("plan")
        if not isinstance(plan, dict) or not plan.get("grader_identity"):
            return _blocked("EVALUATOR_MISSING")
        try:
            case, checks = _case(plan, job.get("plan_sha256"))
        except ValueError:
            return _blocked("PLAN_OR_EVALUATOR_INVALID")
        baseline, baseline_lineage = _side(job.get("baseline"), "baseline")
        candidate, candidate_lineage = _side(job.get("candidate"), "candidate")
        if (job["baseline"]["root_source"] != job["candidate"]["root_source"]
                or baseline["classification"] != candidate["classification"]):
            return _blocked("SOURCE_IDENTITY_MISMATCH")
        if not _bound_record(job.get("accepted_baseline"), job.get("accepted_baseline_sha256"), job["baseline"], "synthetic_accepted_baseline"):
            return _blocked("BASELINE_NOT_ACCEPTED")
        review = job.get("candidate_review")
        if not _bound_record(review, job.get("candidate_review_sha256"), job["candidate"], "synthetic_candidate_review"):
            return _blocked("REVIEW_MISSING_OR_MISMATCH")
        if review.get("license_decision") != "APPROVED" or review.get("security_decision") != "APPROVED":
            return _blocked("REVIEW_REJECTED")
        pair_dir = evidence_dir / "pair"
        pair_dir.mkdir(mode=0o700)
        observed = u2_pair_runner.run_pair(baseline, candidate, case, synthetic_backend, output_dir=pair_dir,
                                          trusted_plan_sha256=u2_pair_runner._plan_digest(case))
        if observed.get("status") != "OBSERVATIONS_RECORDED":
            return _blocked("PAIR_NOT_RECORDED")
        baseline_report, baseline_grades = _report(baseline, case, checks, pair_dir / "baseline.output", evidence_dir)
        candidate_report, candidate_grades = _report(candidate, case, checks, pair_dir / "candidate.output", evidence_dir)
        _write(evidence_dir, "baseline.report.json", baseline_report)
        _write(evidence_dir, "candidate.report.json", candidate_report)
        regression = any(old and not new for old, new in zip(baseline_grades, candidate_grades))
        failed_required = not all(baseline_grades) or not all(candidate_grades)
        result = {"status": "BLOCKED" if regression or failed_required else "COMPARED_SYNTHETIC",
                  "reasons": ["REGRESSION"] if regression else (["REQUIRED_ASSERTION_FAILED"] if failed_required else []),
                  "delta": None, "delta_reason": "Synthetic provisional evaluation is not a comparable production score.",
                  "authorization_state": "NOT_AUTHORIZED", "runtime_attestation": "UNKNOWN", "model_attestation": "UNKNOWN",
                  "evaluator_independence": "UNKNOWN", "evidence_class": "SYNTHETIC_TEST_ONLY",
                  "authority": "CALLER_ATTESTED_ONLY", "baseline_snapshot_sha256": baseline_lineage["snapshot_inventory_sha256"],
                  "candidate_snapshot_sha256": candidate_lineage["snapshot_inventory_sha256"],
                  "plan_sha256": job["plan_sha256"], "baseline_assertions": baseline_grades,
                  "candidate_assertions": candidate_grades}
        _write(evidence_dir, "report.json", result)
        return result
    except _LineageBlocked as exc:
        return _blocked(str(exc))
    except (OSError, ValueError, TypeError, KeyError, UnicodeError, binascii.Error, StopIteration, RecursionError):
        return _blocked("INPUT_EVIDENCE_OR_REPORT_INVALID")


def run_job(job: Any, *, evidence_dir: Path) -> dict[str, Any]:
    try:
        writable = (isinstance(evidence_dir, Path) and evidence_dir.is_dir() and not evidence_dir.is_symlink()
                    and not any(evidence_dir.iterdir()))
    except OSError:
        writable = False
    result = _run_job(job, evidence_dir=evidence_dir)
    if result["status"] == "BLOCKED" and writable:
        try:
            if evidence_dir.is_dir() and not evidence_dir.is_symlink() and not (evidence_dir / "report.json").exists():
                _write(evidence_dir, "report.json", result)
        except (OSError, ValueError):
            # The returned blocked result still describes the failure; never
            # claim persistence when a safe exclusive write cannot be made.
            pass
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run")
    run.add_argument("--job", type=Path, required=True)
    run.add_argument("--evidence-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        job = json.loads(args.job.read_text(encoding="utf-8"))
        result = run_job(job, evidence_dir=args.evidence_dir)
    except (OSError, ValueError, UnicodeError):
        result = _blocked("JOB_INVALID")
        try:
            if (args.evidence_dir.is_dir() and not args.evidence_dir.is_symlink()
                    and not any(args.evidence_dir.iterdir())):
                _write(args.evidence_dir, "report.json", result)
        except (OSError, ValueError):
            pass
    print(json.dumps(result, sort_keys=True))
    return 0 if result["status"] == "COMPARED_SYNTHETIC" else 1


if __name__ == "__main__":
    sys.exit(main())
