"""Offline consistency preflight, not U2 evaluation or release authorization.

Caller-supplied pins are trust inputs, not evidence that the author or grader is
independent. No receipt, provenance, execution, or acceptance is validated here.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import stat
from typing import Any

_MAX_BYTES = 5 * 1024 * 1024
_HEX256 = re.compile(r"[0-9a-f]{64}\Z")
_HEX40 = re.compile(r"[0-9a-f]{40}\Z")
_BASE_FIELDS = ("skill_id", "local_source_sha", "component_version", "component_sha256",
                "manifest_sha256", "intake_receipt_sha256", "channel", "decision_reference", "decision")


class _Blocked(Exception):
    def __init__(self, reason: str):
        self.reason = reason


def _hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _read(path: Any, roots: Any) -> bytes:
    """Read an anchored regular file without following links in its relative path."""
    if not isinstance(path, (str, os.PathLike)) or not isinstance(roots, (list, tuple)) or not roots:
        raise _Blocked("EVIDENCE_PATH_OUTSIDE_ROOT")
    try:
        path = Path(path)
        if not path.is_absolute() or ".." in path.parts:
            raise _Blocked("EVIDENCE_PATH_OUTSIDE_ROOT")
        for raw_root in roots:
            if not isinstance(raw_root, (str, os.PathLike)):
                raise _Blocked("EVIDENCE_PATH_OUTSIDE_ROOT")
            root = Path(raw_root)
            if not root.is_absolute() or ".." in root.parts:
                raise _Blocked("EVIDENCE_PATH_OUTSIDE_ROOT")
            try:
                parts = path.relative_to(root).parts
            except ValueError:
                continue
            if not parts or any(part in ("", ".", "..") for part in parts):
                raise _Blocked("EVIDENCE_PATH_OUTSIDE_ROOT")
            if not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_DIRECTORY"):
                raise _Blocked("EVIDENCE_PATH_UNSAFE_PLATFORM")
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
            # Resolve the trusted root once, then anchor every directory open at
            # an already-open descriptor. Replacements with symlinks fail closed.
            canonical_root = root.resolve(strict=True)
            fd = os.open(canonical_root.anchor, flags)
            try:
                for part in canonical_root.parts[1:]:
                    next_fd = os.open(part, flags, dir_fd=fd)
                    os.close(fd)
                    fd = next_fd
                for part in parts[:-1]:
                    next_fd = os.open(part, flags, dir_fd=fd)
                    os.close(fd)
                    fd = next_fd
                file_fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
                try:
                    info = os.fstat(file_fd)
                    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > _MAX_BYTES:
                        raise _Blocked("EVIDENCE_INVALID_FILE")
                    chunks = []
                    remaining = _MAX_BYTES + 1
                    while remaining:
                        chunk = os.read(file_fd, min(65536, remaining))
                        if not chunk:
                            break
                        chunks.append(chunk)
                        remaining -= len(chunk)
                    data = b"".join(chunks)
                    if len(data) > _MAX_BYTES:
                        raise _Blocked("EVIDENCE_INVALID_FILE")
                    return data
                finally:
                    os.close(file_fd)
            finally:
                os.close(fd)
        raise _Blocked("EVIDENCE_PATH_OUTSIDE_ROOT")
    except (OSError, ValueError, TypeError):
        # Includes symlinks and missing paths; do not leak local path information.
        raise _Blocked("EVIDENCE_PATH_OUTSIDE_ROOT") from None


def _json(data: bytes) -> dict:
    def unique(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise ValueError("duplicate key")
            obj[key] = value
        return obj
    try:
        result = json.loads(data, object_pairs_hook=unique)
        if not isinstance(result, dict):
            raise ValueError("not an object")
        return result
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError):
        raise _Blocked("EVIDENCE_INVALID_JSON") from None


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip()) and value.strip().upper() not in {"UNKNOWN", "NOT_RUN", "N/A"}


def _validate_baseline(accepted: Any, roots: Any) -> None:
    if not isinstance(accepted, dict):
        raise _Blocked("BASELINE_ACCEPTANCE_MISSING")
    if any(not _text(accepted.get(field)) for field in _BASE_FIELDS if field != "decision"):
        raise _Blocked("BASELINE_ACCEPTANCE_MISSING")
    if accepted.get("decision") != "ACCEPTED":
        raise _Blocked("BASELINE_DECISION_NOT_ACCEPTED")
    if not _HEX40.fullmatch(accepted["local_source_sha"]) or any(
        not _HEX256.fullmatch(accepted[field]) for field in ("component_sha256", "manifest_sha256", "intake_receipt_sha256")
    ):
        raise _Blocked("BASELINE_ACCEPTANCE_MISSING")
    pin = accepted.get("owner_decision_sha256")
    if not isinstance(pin, str) or not _HEX256.fullmatch(pin):
        raise _Blocked("BASELINE_ACCEPTANCE_MISSING")
    data = _read(accepted.get("owner_decision_path"), roots)
    if _hash(data) != pin:
        raise _Blocked("BASELINE_DECISION_DIGEST_MISMATCH")
    decision = _json(data)
    if decision.get("decision") != "ACCEPTED":
        raise _Blocked("BASELINE_DECISION_NOT_ACCEPTED")
    if any(decision.get(field) != accepted[field] for field in _BASE_FIELDS):
        raise _Blocked("BASELINE_DECISION_IDENTITY_MISMATCH")


def _side(side: Any, pins: Any, plan_pin: Any, roots: Any) -> dict:
    if not isinstance(side, dict):
        raise _Blocked("SIDE_INVALID")
    grade_paths = side.get("grade_paths")
    if not isinstance(grade_paths, list) or not grade_paths:
        raise _Blocked("ASSERTION_GRADES_MISSING")
    if not isinstance(pins, list) or len(pins) != len(grade_paths) or any(
        not isinstance(pin, str) or not _HEX256.fullmatch(pin) for pin in pins
    ) or len(set(pins)) != len(pins):
        raise _Blocked("GRADE_PINS_INVALID")
    if not isinstance(plan_pin, str) or not _HEX256.fullmatch(plan_pin):
        raise _Blocked("PLAN_PIN_INVALID")
    plan_data = _read(side.get("plan_path"), roots)
    if _hash(plan_data) != plan_pin:
        raise _Blocked("PLAN_DIGEST_MISMATCH")
    plan = _json(plan_data)
    if not _text(plan.get("case_id")) or not isinstance(plan.get("assertion_ids"), list) or not plan["assertion_ids"] or any(
        not _text(item) for item in plan["assertion_ids"]
    ) or len(set(plan["assertion_ids"])) != len(plan["assertion_ids"]):
        raise _Blocked("PLAN_INVALID")
    for key, reason in (("input", "INPUT_DIGEST_MISMATCH"), ("rubric", "RUBRIC_DIGEST_MISMATCH"), ("grader", "GRADER_DIGEST_MISMATCH")):
        expected = plan.get(key + "_sha256")
        if not isinstance(expected, str) or not _HEX256.fullmatch(expected) or _hash(_read(side.get(key + "_path"), roots)) != expected:
            raise _Blocked(reason)
    receipt_data = _read(side.get("receipt_path"), roots)
    output_data = _read(side.get("output_path"), roots)
    receipt_case = _json(receipt_data).get("case")
    if not isinstance(receipt_case, dict) or receipt_case.get("id") != plan["case_id"]:
        raise _Blocked("RECEIPT_CASE_MISMATCH")
    # Apart from matching the case ID, only content linkage is checked here;
    # receipt schema, source, statuses, and execution must be verified elsewhere.
    seen = set()
    for path, pin in zip(grade_paths, pins):
        data = _read(path, roots)
        if _hash(data) != pin:
            raise _Blocked("GRADE_DIGEST_MISMATCH")
        grade = _json(data)
        assertion = grade.get("assertion_id")
        value = grade.get("grade")
        if (grade.get("plan_sha256") != plan_pin or grade.get("case_id") != plan["case_id"]
                or grade.get("receipt_sha256") != _hash(receipt_data) or grade.get("output_sha256") != _hash(output_data)
                or assertion not in plan["assertion_ids"] or assertion in seen
                or isinstance(value, bool) or not isinstance(value, (int, float)) or value not in (0, 0.5, 1)):
            raise _Blocked("GRADE_BINDING_INVALID")
        seen.add(assertion)
    if seen != set(plan["assertion_ids"]):
        raise _Blocked("ASSERTION_GRADES_MISSING")
    runtime = side.get("runtime")
    if not isinstance(runtime, dict) or any(not _text(runtime.get(key)) for key in ("provider", "model_id", "reasoning")):
        raise _Blocked("RUNTIME_IDENTITY_UNKNOWN")
    tools = runtime.get("tools")
    if not isinstance(tools, list) or not tools or any(not _text(tool) for tool in tools) or len(set(tools)) != len(tools):
        raise _Blocked("RUNTIME_IDENTITY_UNKNOWN")
    return runtime


def preflight_imported_update(*, baseline: Any, candidate: Any, accepted_baseline: Any,
                              trusted_plan_sha256: Any, trusted_grade_sha256s: Any,
                              approved_roots: Any) -> dict:
    """Check only basic pinned-file consistency; success is not evaluation."""
    result = {"status": "BLOCKED", "authorization_state": "NOT_AUTHORIZED", "evaluation_status": "NOT_EVALUATED",
              "comparison_delta": None, "candidate_report": None, "baseline_report": None,
              "authority": "CALLER_SUPPLIED_MATCH_ONLY", "independence": "UNKNOWN", "reasons": []}
    try:
        _validate_baseline(accepted_baseline, approved_roots)
        if not isinstance(trusted_grade_sha256s, dict):
            raise _Blocked("GRADE_PINS_INVALID")
        left = _side(baseline, trusted_grade_sha256s.get("baseline"), trusted_plan_sha256, approved_roots)
        right = _side(candidate, trusted_grade_sha256s.get("candidate"), trusted_plan_sha256, approved_roots)
        if left != right:
            raise _Blocked("RUNTIME_IDENTITY_MISMATCH")
        result["status"] = "PREFLIGHT_PASSED"
    except _Blocked as exc:
        result["reasons"].append(exc.reason)
    except (TypeError, ValueError, OverflowError, RecursionError):
        result["reasons"].append("EVIDENCE_INVALID")
    return result
