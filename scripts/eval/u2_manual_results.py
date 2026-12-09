"""Compare caller-submitted observations for pinned skill revisions.

This command never executes a skill or verifies the identity of a submitter,
grader, reviewer or runtime.  Hashes and decisions are caller-attested; raw
evidence copies and input files are private and must not be published blindly.
It does not authorize an update or production release.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
from datetime import datetime, timezone
from typing import Any

from scripts.eval import evaluation_report, u2_manual_compare, u2_pair_runner
from scripts.security.external_skill_intake import canonical_digest

_HEX = re.compile(r"[0-9a-f]{64}\Z")
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z")
_MAX_EVIDENCE = 5 * 1024 * 1024
_COMPARATOR_KEYS = ("id", "version", "source_sha", "score", "profile_id", "profile_version",
                    "evalset_id", "evalset_version", "case_ids", "assertion_ids", "runtime_identity")


class _CannotAssess(ValueError):
    def __init__(self, reason: str, *, blocked: bool = False):
        super().__init__(reason)
        self.reason = reason
        self.blocked = blocked


def _failure(reason: str, *, blocked: bool = False) -> dict[str, Any]:
    return {"status": "BLOCKED" if blocked else "CANNOT_ASSESS", "reasons": [reason], "delta": None,
            "authorization_state": "NOT_AUTHORIZED", "evidence_class": "MANUAL_SUBMISSION",
            "authority": "CALLER_ATTESTED_ONLY", "runtime_attestation": "UNKNOWN",
            "model_attestation": "UNKNOWN", "evaluator_independence": "UNKNOWN"}


def _known(value: Any) -> bool:
    return (isinstance(value, str) and bool(value.strip()) and len(value) <= 256
            and value.strip().upper() not in {"UNKNOWN", "NOT_RUN", "N/A", "NONE"})


def _runtime(value: Any) -> bool:
    return (isinstance(value, dict) and set(value) == {"provider", "model_id", "tool_identity"}
            and _known(value["provider"]) and _known(value["model_id"])
            and isinstance(value["tool_identity"], list) and bool(value["tool_identity"])
            and len(value["tool_identity"]) <= 64 and all(_known(x) for x in value["tool_identity"]))


def _plan(job: dict[str, Any]) -> dict[str, Any]:
    plan = job.get("plan")
    if not isinstance(plan, dict) or canonical_digest(plan) != job.get("plan_sha256"):
        raise _CannotAssess("PLAN_MISMATCH")
    try:
        if (set(plan) != {"evalset", "profile", "grader_identity", "grader_sha256", "runtime", "cases", "assertions"}
                or not _known(plan["grader_identity"]) or not isinstance(plan["grader_sha256"], str)
                or not _HEX.fullmatch(plan["grader_sha256"])):
            raise ValueError
        if not _runtime(plan["runtime"]):
            raise _CannotAssess("RUNTIME_NOT_COMPARABLE")
        cases, assertions = plan["cases"], plan["assertions"]
        if not isinstance(cases, list) or not 1 <= len(cases) <= 256 or not isinstance(assertions, list) or not 1 <= len(assertions) <= 2048:
            raise ValueError
        case_ids = set()
        for case in cases:
            if (not isinstance(case, dict) or set(case) != {"case_id", "input_sha256", "fixture_sha256", "rubric_sha256"}
                    or not isinstance(case["case_id"], str) or not _ID.fullmatch(case["case_id"])
                    or case["case_id"] in case_ids
                    or any(not isinstance(case[k], str) or not _HEX.fullmatch(case[k])
                           for k in ("input_sha256", "fixture_sha256", "rubric_sha256"))):
                raise ValueError
            case_ids.add(case["case_id"])
        ids = set()
        for row in assertions:
            if (not isinstance(row, dict) or set(row) != {"id", "case_id", "dimension", "required", "importance", "blocking_gate"}
                    or not isinstance(row["id"], str) or not _ID.fullmatch(row["id"]) or row["id"] in ids
                    or row["case_id"] not in case_ids or not _known(row["dimension"])
                    or type(row["required"]) is not bool or type(row["blocking_gate"]) is not bool
                    or type(row["importance"]) is not int or row["importance"] not in {1, 2, 4}):
                raise ValueError
            ids.add(row["id"])
        # A case without a required assertion cannot substantiate a PASS: an
        # empty `all(...)` would otherwise evaluate to True.
        if not all(any(row["case_id"] == case_id and row["required"] for row in assertions)
                   for case_id in case_ids):
            raise ValueError
        evaluation_report._profile_contract(plan["profile"])
        if (not isinstance(plan["evalset"], dict) or set(plan["evalset"]) != {"id", "version"}
                or not all(_known(x) for x in plan["evalset"].values())):
            raise ValueError
    except _CannotAssess:
        raise
    except (ValueError, KeyError, TypeError):
        raise _CannotAssess("INVALID_CONTRACT_OR_RESULTS") from None
    return plan


def _record(record: Any, pin: Any, side: dict[str, Any], kind: str) -> bool:
    return (isinstance(record, dict) and isinstance(pin, str) and canonical_digest(record) == pin
            and record.get("kind") == kind and _known(record.get("reviewer"))
            and all(record.get(k) == side.get(k) for k in ("source_revision", "root_source", "registry_sha256")))


def _read_receipt(root: Path, ref: Any) -> tuple[str, bytes]:
    if (not isinstance(ref, dict) or set(ref) != {"path", "sha256"} or not isinstance(ref["path"], str)
            or not _ID.fullmatch(ref["path"]) or not isinstance(ref["sha256"], str)
            or not _HEX.fullmatch(ref["sha256"])):
        raise _CannotAssess("EVIDENCE_INVALID")
    try:
        if root.is_symlink() or not root.is_dir() or not hasattr(os, "O_NOFOLLOW"):
            raise ValueError
        root_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fd = os.open(ref["path"], os.O_RDONLY | os.O_NOFOLLOW, dir_fd=root_fd)
            with os.fdopen(fd, "rb") as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not 0 < info.st_size <= _MAX_EVIDENCE:
                    raise ValueError
                data = stream.read(_MAX_EVIDENCE + 1)
        finally:
            os.close(root_fd)
        if not 0 < len(data) <= _MAX_EVIDENCE or hashlib.sha256(data).hexdigest() != ref["sha256"]:
            raise ValueError
        return ref["sha256"], data
    except (OSError, ValueError, TypeError):
        raise _CannotAssess("EVIDENCE_INVALID") from None


def _submission(job: dict[str, Any], plan: dict[str, Any], label: str) -> tuple[dict[str, Any], dict[str, int | float], dict[str, bytes]]:
    try:
        sub = job["submissions"][label]
        if not isinstance(sub, dict) or set(sub) != {"source_revision", "plan_sha256", "runtime", "case_results"}:
            raise _CannotAssess("INVALID_CONTRACT_OR_RESULTS")
        if sub["source_revision"] != job[label]["source_revision"] or sub["plan_sha256"] != job["plan_sha256"]:
            raise _CannotAssess("PLAN_MISMATCH")
        if not _runtime(sub["runtime"]) or sub["runtime"] != plan["runtime"]:
            raise _CannotAssess("RUNTIME_NOT_COMPARABLE")
        rows = sub["case_results"]
        if not isinstance(rows, list) or len(rows) != len(plan["cases"]):
            raise _CannotAssess("MISSING_RESULTS_OR_EVIDENCE")
        by_case = {row["case_id"]: row for row in rows if isinstance(row, dict) and "case_id" in row}
        if len(by_case) != len(rows):
            raise _CannotAssess("INVALID_CONTRACT_OR_RESULTS")
        expected = {c["case_id"]: c for c in plan["cases"]}
        if set(by_case) != set(expected):
            raise _CannotAssess("PLAN_MISMATCH")
        grades: dict[str, int | float] = {}
        evidence: dict[str, bytes] = {}
        for cid, expected_case in expected.items():
            row = by_case[cid]
            if set(row) != {"case_id", "input_sha256", "fixture_sha256", "rubric_sha256", "execution_state", "grades", "evidence"}:
                raise _CannotAssess("INVALID_CONTRACT_OR_RESULTS")
            if any(row[k] != expected_case[k] for k in ("input_sha256", "fixture_sha256", "rubric_sha256")):
                raise _CannotAssess("PLAN_MISMATCH")
            if row["execution_state"] != "executed" or not isinstance(row["evidence"], list) or not row["evidence"]:
                raise _CannotAssess("MISSING_RESULTS_OR_EVIDENCE")
            evidence_by_case = []
            for ref in row["evidence"]:
                digest, data = _read_receipt(Path(job["evidence_root"]), ref)
                evidence[digest] = data
                evidence_by_case.append(digest)
            expected_ids = {a["id"] for a in plan["assertions"] if a["case_id"] == cid}
            if not isinstance(row["grades"], list) or len(row["grades"]) < len(expected_ids):
                raise _CannotAssess("MISSING_RESULTS_OR_EVIDENCE")
            if len(row["grades"]) > len(expected_ids):
                raise _CannotAssess("INVALID_CONTRACT_OR_RESULTS")
            local = set()
            for grade in row["grades"]:
                if (not isinstance(grade, dict) or set(grade) != {"id", "grade"} or grade["id"] not in expected_ids
                        or grade["id"] in local or isinstance(grade["grade"], bool) or grade["grade"] not in (0, 0.5, 1)):
                    raise _CannotAssess("INVALID_CONTRACT_OR_RESULTS")
                local.add(grade["id"])
                grades[grade["id"]] = grade["grade"]
            row["_evidence_hashes"] = sorted(set(evidence_by_case))
        return by_case, grades, evidence
    except _CannotAssess:
        raise
    except (KeyError, TypeError, ValueError):
        raise _CannotAssess("INVALID_CONTRACT_OR_RESULTS") from None


def _report(label: str, side: dict[str, Any], plan: dict[str, Any], cases: dict[str, Any], grades: dict[str, Any],
            evidence_refs: list[dict[str, str]], root: Path, comparator: dict[str, Any],
            extra_gates: list[str] | None = None) -> dict[str, Any]:
    assertion_rows = [{**item, "execution_state": "executed", "grade": grades[item["id"]],
                       "evidence_refs": cases[item["case_id"]]["_evidence_hashes"]} for item in plan["assertions"]]
    case_rows = []
    for item in plan["cases"]:
        cid = item["case_id"]
        passed = all(grades[a["id"]] == 1 for a in plan["assertions"]
                     if a["case_id"] == cid and (a["required"] or a["blocking_gate"]))
        case_rows.append({"case_id": cid, "execution_state": "executed", "execution_reason": None,
                          "outcome": "passed" if passed else "failed", "evaluation_status": "PASS" if passed else "FAIL",
                          "compatibility_status": "NOT_APPLICABLE"})
    report = {"schema_version": "1.0", "evaluation_id": f"manual-{label}", "skill_id": "manual-submission",
              "candidate_version": "caller-pinned", "source_sha": side["source_revision"], "runtime": plan["runtime"],
              "evaluation_profile": plan["profile"], "evalset": plan["evalset"], "comparator": comparator,
              "evaluated_at": datetime.now(timezone.utc).isoformat(), "evidence_receipts": evidence_refs,
              "strengths": [], "strengths_empty_reason": "Caller-submitted observations; no independent behavioral claim.",
              "weaknesses": [], "weaknesses_empty_reason": "No independently assessed weaknesses claimed.",
              "reasoning": "Manual caller-submitted observations; identities and approval are not authenticated.",
              "assertions": assertion_rows, "cases": case_rows,
              "decision": {"blocking_gates": [f"required_failure:{item['id']}" for item in plan["assertions"]
                                                if item["required"] and grades[item["id"]] < 1]
                                               + [f"blocking_failure:{item['id']}" for item in plan["assertions"]
                                                  if item["blocking_gate"] and grades[item["id"]] < 1]
                                               + (extra_gates or []),
                           "next_actions": ["Review submitted evidence and authorization independently."]}}
    report.update(evaluation_report.calculate_report(report))
    if evaluation_report.validate_report(report, root=root):
        raise _CannotAssess("INVALID_CONTRACT_OR_RESULTS")
    return report


def run_job(job: Any, *, evidence_dir: Path) -> dict[str, Any]:
    """Return a caller-attested comparison and safely write private local evidence."""
    owned_directory = False
    try:
        if (not isinstance(evidence_dir, Path) or evidence_dir.is_symlink() or not evidence_dir.is_dir()
                or any(evidence_dir.iterdir())):
            raise _CannotAssess("EVIDENCE_DIRECTORY_UNSAFE")
        u2_pair_runner._write_once(evidence_dir, "reservation.json", b'{"state":"RESERVED"}\n')
        owned_directory = True
        if (not isinstance(job, dict) or job.get("schema_version") != 1 or job.get("backend") != "manual-submission-v1"):
            raise _CannotAssess("JOB_INVALID")
        plan = _plan(job)
        sides, lineage = {}, {}
        for label in ("baseline", "candidate"):
            try:
                sides[label], lineage[label] = u2_manual_compare._side(job[label], label)
            except (ValueError, KeyError, TypeError):
                raise _CannotAssess(f"{label.upper()}_LINEAGE_INVALID") from None
        if (job["baseline"]["root_source"] != job["candidate"]["root_source"]
                or sides["baseline"]["classification"] != sides["candidate"]["classification"]):
            raise _CannotAssess("SOURCE_IDENTITY_MISMATCH")
        if not _record(job.get("accepted_baseline"), job.get("accepted_baseline_sha256"), job["baseline"], "accepted_baseline"):
            raise _CannotAssess("BASELINE_NOT_ACCEPTED")
        review = job.get("candidate_review")
        if (not _record(review, job.get("candidate_review_sha256"), job["candidate"], "candidate_review")
                or review.get("license_decision") != "APPROVED" or review.get("security_decision") != "APPROVED"):
            raise _CannotAssess("REVIEW_NOT_APPROVED", blocked=True)
        # Work only on copies: caller data must not be mutated or used as a side channel.
        frozen = json.loads(json.dumps(job))
        rows, grades, blobs = {}, {}, {}
        for label in ("baseline", "candidate"):
            rows[label], grades[label], blobs[label] = _submission(frozen, plan, label)
        for label in ("baseline", "candidate"):
            for digest, data in blobs[label].items():
                u2_pair_runner._write_once(evidence_dir, f"{label}-{digest}.receipt", data)
        refs = {label: [{"ref": f"{label}-{digest}.receipt", "sha256": digest} for digest in sorted(blobs[label])]
                for label in ("baseline", "candidate")}
        null_comp = {key: None for key in _COMPARATOR_KEYS}
        null_comp["not_applicable_reason"] = "Baseline has no comparator in this manual submission."
        base = _report("baseline", sides["baseline"], plan, rows["baseline"], grades["baseline"], refs["baseline"], evidence_dir, null_comp)
        comparator = {"id": base["evaluation_id"], "version": base["candidate_version"], "source_sha": base["source_sha"],
                      "score": base["score"]["value"], "profile_id": plan["profile"]["profile_id"],
                      "profile_version": plan["profile"]["version"], "evalset_id": plan["evalset"]["id"],
                      "evalset_version": plan["evalset"]["version"], "case_ids": [x["case_id"] for x in plan["cases"]],
                      "assertion_ids": [x["id"] for x in plan["assertions"]], "runtime_identity": plan["runtime"],
                      "not_applicable_reason": None}
        if base["score"]["status"] != "FINAL":
            comparator = {**null_comp, "not_applicable_reason": "Baseline score is provisional and not comparable."}
        regressed_ids = [a["id"] for a in plan["assertions"]
                         if grades["candidate"][a["id"]] < grades["baseline"][a["id"]]]
        candidate = _report("candidate", sides["candidate"], plan, rows["candidate"], grades["candidate"],
                            refs["candidate"], evidence_dir, comparator,
                            [f"regression:{assertion_id}" for assertion_id in regressed_ids])
        regression = bool(regressed_ids)
        failure = any(a["required"] and grades["candidate"][a["id"]] < 1 for a in plan["assertions"])
        blocking_failure = any(a["blocking_gate"] and grades["candidate"][a["id"]] < 1 for a in plan["assertions"])
        if regression or failure or blocking_failure:
            reason = "REGRESSION" if regression else "REQUIRED_ASSERTION_FAILED" if failure else "BLOCKING_ASSERTION_FAILED"
            result = _failure(reason, blocked=True)
        elif candidate["comparison_delta"]["value"] is None:
            result = _failure("SCORE_NOT_COMPARABLE")
        else:
            result = {**_failure("", blocked=False), "status": "READY_FOR_HUMAN_REVIEW", "reasons": [],
                      "delta": candidate["comparison_delta"]["value"]}
        result.update({"classification": sides["baseline"]["classification"],
                       "baseline_source_revision": sides["baseline"]["source_revision"],
                       "candidate_source_revision": sides["candidate"]["source_revision"],
                       "baseline_snapshot_sha256": lineage["baseline"]["snapshot_inventory_sha256"],
                       "candidate_snapshot_sha256": lineage["candidate"]["snapshot_inventory_sha256"],
                       "plan_sha256": job["plan_sha256"], "review_evidence_authentication": "NOT_VERIFIED",
                       "assertion_differences": [{"id": a["id"], "case_id": a["case_id"], "required": a["required"],
                                                  "baseline": grades["baseline"][a["id"]],
                                                  "candidate": grades["candidate"][a["id"]]}
                                                 for a in plan["assertions"]]})
        for name, value in (("baseline.report.json", base), ("candidate.report.json", candidate), ("report.json", result)):
            u2_manual_compare._write(evidence_dir, name, value)
        return result
    except _CannotAssess as exc:
        result = _failure(exc.reason, blocked=exc.blocked)
    except (OSError, ValueError, TypeError, KeyError, RecursionError):
        result = _failure("INPUT_EVIDENCE_OR_REPORT_INVALID")
    try:
        if owned_directory:
            u2_manual_compare._write(evidence_dir, "report.json", result)
    except (OSError, ValueError):
        pass
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job", type=Path, required=True)
    parser.add_argument("--evidence-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        result = run_job(json.loads(args.job.read_text(encoding="utf-8")), evidence_dir=args.evidence_dir)
    except (OSError, ValueError, UnicodeError):
        result = run_job(None, evidence_dir=args.evidence_dir)
    print(json.dumps(result, sort_keys=True))
    return 0 if result["status"] == "READY_FOR_HUMAN_REVIEW" else 1


if __name__ == "__main__":
    sys.exit(main())
