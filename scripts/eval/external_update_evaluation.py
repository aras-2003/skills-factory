"""Offline consistency preflight, not U2 evaluation or release authorization.

Caller-supplied pins are trust inputs, not evidence that the author or grader is
independent. No receipt, provenance, execution, or acceptance is validated here.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
from typing import Any

import yaml
import receipt as eval_receipt
import evaluation_report
try:
    from scripts.security import external_skill_intake as intake
    from scripts.security import external_skill_update as update
except ModuleNotFoundError as exc:
    if exc.name not in {"scripts", "scripts.security"}:
        raise
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "security"))
    import external_skill_intake as intake
    import external_skill_update as update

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


def _git(repo: Path, *args: str) -> bytes:
    # This source-offline path assumes a trusted, private, quiescent checkout.
    # Environment-provided Git redirects and replacement refs must not change
    # the commit whose contents are compared.
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update({"GIT_NO_REPLACE_OBJECTS": "1", "GIT_OPTIONAL_LOCKS": "0"})
    try:
        result = subprocess.run(["git", "-c", "core.fsmonitor=false", "-C", str(repo), *args],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
                                timeout=30, env=env)
    except (OSError, subprocess.TimeoutExpired):
        raise _Blocked("SOURCE_GIT_UNAVAILABLE") from None
    if result.returncode or len(result.stdout) > intake.MAX_TOTAL_BYTES:
        raise _Blocked("SOURCE_GIT_UNAVAILABLE")
    return result.stdout


def _relative(value: Any) -> str:
    if not isinstance(value, str) or not value or value.startswith("/") or "\\" in value or "\0" in value:
        raise _Blocked("SOURCE_PATH_INVALID")
    if any(part in {"", ".", "..", ".git"} for part in value.split("/")):
        raise _Blocked("SOURCE_PATH_INVALID")
    return value


def _approved_root(value: Any, roots: Any) -> Path:
    if not isinstance(value, (str, os.PathLike)) or not isinstance(roots, (list, tuple)):
        raise _Blocked("SOURCE_ROOT_OUTSIDE_APPROVED")
    root = Path(value)
    if not root.is_absolute() or ".." in root.parts or root.is_symlink():
        raise _Blocked("SOURCE_ROOT_OUTSIDE_APPROVED")
    try:
        resolved = root.resolve(strict=True)
        if not resolved.is_dir() or not any(
            resolved == Path(parent).resolve(strict=True) or resolved.is_relative_to(Path(parent).resolve(strict=True))
            for parent in roots if isinstance(parent, (str, os.PathLike))
        ):
            raise _Blocked("SOURCE_ROOT_OUTSIDE_APPROVED")
    except OSError:
        raise _Blocked("SOURCE_ROOT_OUTSIDE_APPROVED") from None
    return root


def _source_tree(root: Path, revision: str, prefix: str, files: dict[str, bytes], modes: dict[str, int | None], roots: Any) -> None:
    prefix = _relative(prefix)
    if not _HEX40.fullmatch(revision) or _git(root, "rev-parse", "HEAD").decode("ascii").strip() != revision:
        raise _Blocked("LOCAL_SOURCE_REVISION_MISMATCH")
    raw = _git(root, "ls-tree", "-r", "-z", "--full-tree", revision, "--", prefix)
    if raw and not raw.endswith(b"\0"):
        raise _Blocked("LOCAL_SOURCE_INVALID")
    actual: dict[str, tuple[bytes, int]] = {}
    for row in raw.split(b"\0"):
        if not row:
            continue
        metadata, separator, name_bytes = row.partition(b"\t")
        fields = metadata.split()
        if not separator or len(fields) != 3 or fields[0] not in {b"100644", b"100755"} or fields[1] != b"blob":
            raise _Blocked("LOCAL_SOURCE_INVALID")
        name = name_bytes.decode("utf-8")
        if not name.startswith(prefix + "/"):
            raise _Blocked("LOCAL_SOURCE_INVALID")
        relative = _relative(name[len(prefix) + 1:])
        blob = _git(root, "cat-file", "blob", fields[2].decode("ascii"))
        if _read(root / name, roots) != blob:
            raise _Blocked("LOCAL_SOURCE_CONTENT_MISMATCH")
        actual[relative] = (blob, int(fields[0], 8) & 0o777)
    expected = {name: (value, modes.get(name)) for name, value in files.items()}
    if actual != expected:
        raise _Blocked("LOCAL_SOURCE_CONTENT_MISMATCH")
    # Git's tree excludes untracked/ignored files and records the committed
    # mode, not the current filesystem mode. Check the actual component too.
    component = root / prefix
    expected_dirs = {str(Path(name).parent) for name in actual}
    expected_dirs |= {str(parent) for name in actual for parent in Path(name).parents}
    disk_files = set()
    for directory, dirs, names in os.walk(component, followlinks=False):
        for dirname in dirs:
            path = Path(directory) / dirname
            relative = path.relative_to(component).as_posix()
            if path.is_symlink() or relative not in expected_dirs:
                raise _Blocked("LOCAL_SOURCE_CONTENT_MISMATCH")
        for name in names:
            path = Path(directory) / name
            relative = path.relative_to(component).as_posix()
            info = path.lstat()
            if relative not in actual or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise _Blocked("LOCAL_SOURCE_CONTENT_MISMATCH")
            if bool(info.st_mode & 0o111) != bool(actual[relative][1] & 0o111):
                raise _Blocked("LOCAL_SOURCE_CONTENT_MISMATCH")
            disk_files.add(relative)
    if disk_files != set(actual):
        raise _Blocked("LOCAL_SOURCE_CONTENT_MISMATCH")


def _intake_side(side: dict, roots: Any) -> tuple[dict[str, bytes], dict[str, int | None]]:
    source, record, review = side["source"], side["intake_receipt"], side["intake_review"]
    if not all(isinstance(value, dict) for value in (source, record, review)):
        raise _Blocked("INTAKE_EVIDENCE_INVALID")
    archive = _read(side.get("archive_path"), roots)
    if _hash(archive) != source.get("source_digest"):
        raise _Blocked("UPSTREAM_ARCHIVE_MISMATCH")
    try:
        files, modes = intake.inventory_zip_with_modes(archive, subdir=source.get("subdir"))
        update._validate_snapshot(record, source, files)
        if record.get("security_review", {}).get("status") != "REVIEW_REQUIRED" or record.get("license_decision") not in {"APPROVED", "REVIEW_REQUIRED"}:
            raise _Blocked("INTAKE_REQUIRED_EVIDENCE_BLOCKED")
        if not intake.validate_review_authorization(record, review)[0]:
            raise _Blocked("INTAKE_REVIEW_NOT_APPROVED")
    except (intake.IntakeError, update.UpdateError, KeyError, TypeError, ValueError):
        raise _Blocked("INTAKE_EVIDENCE_INVALID") from None
    manifest_data = _read(side.get("intake_manifest_path"), roots)
    manifest = _json(manifest_data)
    expected = {"schema_version": record["schema_version"], "source": source,
                "inventory_sha256": record["inventory_sha256"], "files": record["files"],
                "pinned": True, "upstream_commit_pinned": True,
                "license_decision": record["license_decision"], "authorization_state": "NOT_AUTHORIZED"}
    if manifest != expected:
        raise _Blocked("INTAKE_MANIFEST_MISMATCH")
    return files, modes


def _validated_report(side: dict, plan: dict, plan_sha: str, grade_pins: list[str], roots: Any) -> tuple[dict, dict, dict]:
    root = Path(side["root"])
    record = _json(_read(side["receipt_path"], roots))
    case = record["case"]
    revision = record["source_revision"]
    if not isinstance(revision, str) or not _HEX40.fullmatch(revision):
        raise _Blocked("LOCAL_SOURCE_REVISION_MISMATCH")
    registry_bytes = _read(root / "evals/runtime-fixtures.yaml", roots)
    registry = yaml.safe_load(registry_bytes)
    targets = registry.get("targets") if isinstance(registry, dict) else None
    if not isinstance(targets, dict):
        raise _Blocked("EVAL_CASE_UNAVAILABLE")
    matches = [(target, entry) for target, cases in targets.items() if isinstance(cases, list)
               for entry in cases if isinstance(entry, dict) and entry.get("id") == case.get("id")]
    if len(matches) != 1:
        raise _Blocked("EVAL_CASE_UNAVAILABLE")
    target, definition = matches[0]
    input_rel, rubric_rel = _relative(definition["input"]), _relative(definition["rubric"])
    input_bytes, rubric_bytes = _read(root / input_rel, roots), _read(root / rubric_rel, roots)
    # This bounded mode supports only verbatim prompts. A receipt claiming a
    # different prompt cannot be compared merely because the input file matches.
    if not isinstance(record.get("execution", {}).get("prompt"), str) or record["execution"]["prompt"].encode("utf-8") != input_bytes:
        raise _Blocked("EVAL_PROMPT_MISMATCH")
    if _git(root, "show", f"{revision}:{input_rel}") != input_bytes or _git(root, "show", f"{revision}:{rubric_rel}") != rubric_bytes:
        raise _Blocked("EVAL_CASE_SOURCE_MISMATCH")
    if _git(root, "show", f"{revision}:evals/runtime-fixtures.yaml") != registry_bytes:
        raise _Blocked("EVAL_CASE_SOURCE_MISMATCH")
    if Path(side["input_path"]) != root / input_rel or Path(side["rubric_path"]) != root / rubric_rel:
        raise _Blocked("EVAL_CASE_SOURCE_MISMATCH")
    output_bytes = _read(side["output_path"], roots)
    if Path(side["output_path"]) != root / _relative(record["execution"]["actual_output_path"]):
        raise _Blocked("EVAL_OUTPUT_MISMATCH")
    trace_path = record["execution"].get("tool_trace_path")
    trace = {"state": "ABSENT", "sha256": None}
    if trace_path:
        trace = {"state": "VERIFIED", "sha256": _hash(_read(root / _relative(trace_path), roots))}
    schema = _json(_read(root / "scripts/eval/schemas/evidence-record.schema.json", roots))
    try:
        version, digest = eval_receipt.component_identity_at_revision(root, record["component"]["name"], revision)
    except (ValueError, KeyError):
        raise _Blocked("EVAL_COMPONENT_UNAVAILABLE") from None
    resolved_case = {"id": definition["id"], "target": target, "mode": definition["mode"],
                     "input_path": input_rel, "rubric_path": rubric_rel,
                     "input_sha256": _hash(input_bytes), "rubric_sha256": _hash(rubric_bytes)}
    identity = {"name": record["component"]["name"], "version": version,
                "content_sha256": digest, "source_revision": revision}
    if eval_receipt.validate_u2_resolved_receipt(record, schema=schema, resolved_case=resolved_case,
                                                output={"state": "VERIFIED", "sha256": _hash(output_bytes)},
                                                trace=trace, identity=identity):
        raise _Blocked("EVAL_RECEIPT_INVALID")
    if eval_receipt.validate_receipt_data(record, root=root, current_revision=revision):
        raise _Blocked("EVAL_RECEIPT_INVALID")
    runtime = record["runtime"]
    if side["runtime"] != {key: runtime.get(key) for key in ("provider", "model_id", "reasoning", "tools", "catalog")}:
        raise _Blocked("RUNTIME_IDENTITY_MISMATCH")
    report = copy.deepcopy(side["report"])
    report_runtime = {"provider": runtime["provider"], "model_id": runtime["model_id"], "tool_identity": runtime["tools"]}
    if (report["source_sha"] != revision or report["skill_id"] != identity["name"]
            or report["candidate_version"] != version or report["runtime"] != report_runtime
            or report["evaluation_profile"] != plan.get("evaluation_profile") or report["evalset"] != plan.get("evalset")
            or len(report["cases"]) != 1 or report["cases"][0]["case_id"] != case["id"]
            or report["cases"][0]["evaluation_status"] != "PASS" or report["comparator"]["id"] is not None):
        raise _Blocked("EVAL_REPORT_IDENTITY_MISMATCH")
    receipt_hash = _hash(_read(side["receipt_path"], roots))
    ref = Path(side["receipt_path"]).relative_to(root).as_posix()
    if report["evidence_receipts"] != [{"ref": ref, "sha256": receipt_hash}]:
        raise _Blocked("EVAL_REPORT_EVIDENCE_MISMATCH")
    definitions = [{k: v for k, v in row.items() if k not in {"grade", "execution_state", "evidence_refs"}}
                   for row in report["assertions"]]
    if definitions != plan.get("assertion_definitions"):
        raise _Blocked("EVAL_ASSERTION_MISMATCH")
    grades = {}
    for path, pin in zip(side["grade_paths"], grade_pins):
        content = _read(path, roots)
        grade = _json(content)
        if _hash(content) != pin or grade.get("plan_sha256") != plan_sha:
            raise _Blocked("GRADE_BINDING_INVALID")
        grades[grade["assertion_id"]] = grade["grade"]
    if any(grades.get(item["id"]) != item["grade"] for item in report["assertions"]):
        raise _Blocked("GRADE_BINDING_INVALID")
    if evaluation_report.validate_report(report, root=root):
        raise _Blocked("EVAL_REPORT_INVALID")
    # Ignore any supplied score: use the existing calculator independently.
    report.update(evaluation_report.calculate_report(report))
    if report["score"]["status"] != "FINAL" or report["decision"]["status"] != "PASS":
        raise _Blocked("EVAL_REPORT_NOT_PASS")
    return report, identity, {"target": target, "definition": definition}


def evaluate_imported_update(*, baseline: Any, candidate: Any, registry: Any, accepted_baseline: Any,
                             trusted_plan_sha256: Any, trusted_grade_sha256s: Any,
                             approved_roots: Any, trusted_registry_sha256: Any = None,
                             trusted_review_sha256s: Any = None) -> dict:
    """Compare a source-offline imported update using trusted, quiescent local inputs.

    This is not a sandbox or a packaged-channel/runtime validation. The caller
    authenticates the independent baseline decision and grade pins, owns the
    private workspaces and prevents concurrent mutation. Matching hashes do not
    establish that authentication, independent grading or runtime execution.
    """
    result = {"status": "BLOCKED", "comparison_delta": None, "authorization_state": "NOT_AUTHORIZED",
              "runtime_status": "UNKNOWN", "grader_independence": "UNKNOWN", "package_status": "BLOCKED",
              "authority": "CALLER_SUPPLIED_MATCH_ONLY", "reasons": []}
    try:
        if (not isinstance(trusted_registry_sha256, str) or not _HEX256.fullmatch(trusted_registry_sha256)
                or _hash(intake.canonical_json(registry)) != trusted_registry_sha256):
            raise _Blocked("REGISTRY_PIN_MISMATCH")
        if not isinstance(trusted_review_sha256s, dict):
            raise _Blocked("INTAKE_REVIEW_PIN_MISSING")
        for name, side in (("baseline", baseline), ("candidate", candidate)):
            pin = trusted_review_sha256s.get(name)
            if not isinstance(pin, str) or not _HEX256.fullmatch(pin) or _hash(intake.canonical_json(side["intake_review"])) != pin:
                raise _Blocked("INTAKE_REVIEW_PIN_MISMATCH")
        preliminary = preflight_imported_update(baseline=baseline, candidate=candidate,
            accepted_baseline=accepted_baseline, trusted_plan_sha256=trusted_plan_sha256,
            trusted_grade_sha256s=trusted_grade_sha256s, approved_roots=approved_roots)
        if preliminary["status"] != "PREFLIGHT_PASSED":
            raise _Blocked(preliminary["reasons"][0])
        if accepted_baseline["channel"] != "source-offline":
            raise _Blocked("PACKAGE_CHANNEL_NOT_VERIFIED")
        base_files, base_modes = _intake_side(baseline, approved_roots)
        candidate_files, candidate_modes = _intake_side(candidate, approved_roots)
        if baseline["source"]["repository"] != candidate["source"]["repository"]:
            raise _Blocked("UPSTREAM_REPOSITORY_MISMATCH")
        report = update.build_update_report(
            baseline_receipt=baseline["intake_receipt"], baseline_review=baseline["intake_review"],
            baseline_source=baseline["source"], baseline_files=base_files, baseline_modes=base_modes,
            candidate_source=candidate["source"], candidate_files=candidate_files,
            candidate_modes=candidate_modes, registry=registry,
        )
        if report["blockers"] or not report["consumer_impact"]["complete"]:
            raise _Blocked("U1_IMPACT_BLOCKED")
        anchors = [row for row in registry["records"] if row.get("source") in report["consumer_impact"]["anchor_sources"]]
        if len(anchors) != 1 or anchors[0].get("classification") != "IMPORTED" or anchors[0].get("verification", {}).get("state") != "VERIFIED":
            raise _Blocked("PROVENANCE_NOT_VERIFIED")
        anchor = anchors[0]
        source_path = _relative(anchor["source"])
        if not source_path.endswith("/SKILL.md") or anchor.get("source_sha256") != _hash(base_files["SKILL.md"]):
            raise _Blocked("PROVENANCE_SOURCE_MISMATCH")
        prefix = source_path.rsplit("/", 1)[0]
        plan = _json(_read(baseline["plan_path"], approved_roots))
        reports = []
        identities = []
        case_definitions = []
        for name, side, files, modes in (("baseline", baseline, base_files, base_modes),
                                         ("candidate", candidate, candidate_files, candidate_modes)):
            root = _approved_root(side["root"], approved_roots)
            record = _json(_read(side["receipt_path"], approved_roots))
            revision = record["source_revision"]
            _source_tree(root, revision, prefix, files, modes, approved_roots)
            current, identity, case_definition = _validated_report(side, plan, trusted_plan_sha256,
                                                   trusted_grade_sha256s[name], approved_roots)
            if identity["name"] != anchor["name"]:
                raise _Blocked("PROVENANCE_SOURCE_MISMATCH")
            reports.append(current)
            identities.append(identity)
            case_definitions.append(case_definition)
        if case_definitions[0] != case_definitions[1]:
            raise _Blocked("EVAL_CASE_DEFINITION_MISMATCH")
        base_report, candidate_report = reports
        base_identity = identities[0]
        expected = {"skill_id": base_identity["name"], "local_source_sha": base_identity["source_revision"],
                    "component_version": base_identity["version"], "component_sha256": base_identity["content_sha256"],
                    "manifest_sha256": _hash(_read(baseline["intake_manifest_path"], approved_roots)),
                    "intake_receipt_sha256": intake.receipt_digest(baseline["intake_receipt"])}
        if any(accepted_baseline.get(key) != value for key, value in expected.items()):
            raise _Blocked("BASELINE_DECISION_IDENTITY_MISMATCH")
        candidate_report["comparator"] = {
            "id": base_report["skill_id"], "version": base_report["candidate_version"],
            "source_sha": base_report["source_sha"], "score": base_report["score"]["value"],
            "profile_id": base_report["evaluation_profile"]["profile_id"],
            "profile_version": base_report["evaluation_profile"]["version"],
            "evalset_id": base_report["evalset"]["id"], "evalset_version": base_report["evalset"]["version"],
            "case_ids": [item["case_id"] for item in base_report["cases"]],
            "assertion_ids": [item["id"] for item in base_report["assertions"]],
            "runtime_identity": base_report["runtime"], "not_applicable_reason": None,
        }
        candidate_report.update(evaluation_report.calculate_report(candidate_report))
        if evaluation_report.validate_report(candidate_report, root=Path(candidate["root"])):
            raise _Blocked("EVAL_REPORT_INVALID")
        delta = candidate_report["comparison_delta"]["value"]
        if delta is None:
            raise _Blocked("EVAL_COMPARISON_BLOCKED")
        result.update(status="COMPARED_OFFLINE", comparison_delta=delta,
                      baseline_report=base_report, candidate_report=candidate_report)
    except (_Blocked, intake.IntakeError, update.UpdateError, KeyError, TypeError, ValueError, AttributeError,
            UnicodeDecodeError, OSError, yaml.YAMLError, ArithmeticError, RecursionError) as exc:
        result["reasons"].append(exc.reason if isinstance(exc, _Blocked) else "EVIDENCE_INVALID")
    return result
