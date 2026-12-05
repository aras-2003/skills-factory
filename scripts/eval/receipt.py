from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import yaml
from jsonschema import Draft202012Validator

from common import find_campaign_case, load_registry, repo_root, sha256_file

VALID_STATUSES = {"NOT_RUN", "REVIEW_REQUIRED", "PASS", "FAIL"}
VALID_EVIDENCE_SCOPES = {"current-version", "historical"}
RUNTIME_STATUSES = {"REVIEW_REQUIRED", "PASS", "FAIL"}
VALID_EXECUTION_STATES = {"executed", "blocked", "awaiting_runner", "no_steps", "not_executed"}
STATUS_TO_OUTCOME = {"PASS": "passed", "FAIL": "failed"}
# SHA-256 of canonical JSON for the frozen evidence-record v1 schema. This
# deliberately binds the U2 no-I/O entry point to the existing complete schema.
# An intentional schema change requires an explicit pin update and regression test.
U2_RECEIPT_SCHEMA_CANONICAL_SHA256 = "f9d3e690b86cbdce363d96178afbd42a07e0cb837231966187280b45e0c21103"


def find_case(root: Path, case_id: str) -> tuple[str, dict[str, Any]]:
    for target, cases in load_registry(root).items():
        for case in cases:
            if case.get("id") == case_id:
                return target, case
    campaign_case = find_campaign_case(root, case_id)
    if campaign_case is not None:
        return str(campaign_case["target"]), campaign_case
    raise KeyError(f"unknown case id: {case_id}")


def _split_frontmatter(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        raise ValueError(f"{path}: missing frontmatter")
    end = text.find("\n---\n", 4)
    if end < 0:
        raise ValueError(f"{path}: unterminated frontmatter")
    data = yaml.safe_load(text[4:end]) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{path}: frontmatter must be a mapping")
    return data


def _source_tree_digest(path: Path) -> str:
    h = hashlib.sha256()
    files: list[Path] = []
    for item in path.rglob("*"):
        if not item.is_file():
            continue
        rel = item.relative_to(path)
        if rel.parts and rel.parts[0] in {"tests", "evals", "__pycache__"}:
            continue
        if item.name.endswith((".pyc", ".pyo")):
            continue
        files.append(item)
    for item in sorted(files):
        rel = item.relative_to(path).as_posix().encode()
        h.update(len(rel).to_bytes(4, "big"))
        h.update(rel)
        data = item.read_bytes()
        h.update(len(data).to_bytes(8, "big"))
        h.update(data)
    return h.hexdigest()


def current_component_identity(root: Path, name: str) -> tuple[str, str]:
    for skill_md in sorted((root / "skills").rglob("SKILL.md")):
        fm = _split_frontmatter(skill_md)
        if fm.get("name") != name:
            continue
        metadata = fm.get("metadata") or {}
        version = metadata.get("version")
        if not isinstance(version, str) or not version:
            raise ValueError(f"{skill_md}: missing component version")
        return version, _source_tree_digest(skill_md.parent)

    registry_path = root / "workflows" / "runtime-registry.yaml"
    data = yaml.safe_load(registry_path.read_text(encoding="utf-8")) or {}
    for item in data.get("workflows") or []:
        if not isinstance(item, dict) or item.get("name") != name:
            continue
        metadata = item.get("metadata") or {}
        version = metadata.get("version")
        workflow_rel = item.get("workflow")
        if not isinstance(version, str) or not version:
            raise ValueError(f"{registry_path}: {name} missing version")
        if not isinstance(workflow_rel, str) or not workflow_rel:
            raise ValueError(f"{registry_path}: {name} missing workflow path")
        workflow_path = root / workflow_rel
        if not workflow_path.is_file():
            raise ValueError(f"{registry_path}: {name} workflow path missing: {workflow_rel}")
        h = hashlib.sha256()
        h.update(_source_tree_digest(workflow_path.parent).encode())
        h.update(json.dumps(item, sort_keys=True, default=str, ensure_ascii=False).encode("utf-8"))
        return version, h.hexdigest()
    raise KeyError(f"unknown component: {name}")


def component_identity_at_revision(root: Path, name: str, revision: str) -> tuple[str, str]:
    try:
        git_root = Path(
            subprocess.check_output(
                ["git", "rev-parse", "--show-toplevel"],
                cwd=root,
                text=True,
                stderr=subprocess.DEVNULL,
            ).strip()
        )
    except Exception:
        # A transported checkout may intentionally omit .git. In that case the
        # current tree can still verify evidence whose source content is present.
        return current_component_identity(root, name)

    exists = subprocess.run(
        ["git", "cat-file", "-e", revision + "^{commit}"],
        cwd=git_root,
        check=False,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if exists.returncode:
        try:
            head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=git_root, text=True).strip()
        except Exception:
            head = ""
        if revision == head:
            return current_component_identity(root, name)
        raise ValueError(f"source revision unavailable in checkout: {revision}")

    import tempfile

    with tempfile.TemporaryDirectory() as td:
        snapshot = Path(td) / "snapshot"
        snapshot.mkdir()
        archive = subprocess.Popen(
            ["git", "archive", "--format=tar", revision, "skills", "workflows"],
            cwd=git_root,
            stdout=subprocess.PIPE,
        )
        extract = subprocess.run(
            ["tar", "-xf", "-", "-C", str(snapshot)],
            stdin=archive.stdout,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=False,
        )
        if archive.stdout is not None:
            archive.stdout.close()
        rc = archive.wait()
        if rc != 0 or extract.returncode != 0:
            raise ValueError(f"cannot materialize source revision {revision}")
        return current_component_identity(snapshot, name)


def current_source_revision(root: Path) -> str:
    override = os.environ.get("SOURCE_REVISION")
    if override:
        return override
    try:
        return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    except Exception:
        return "unknown"


def _validate_status_contract(data: dict[str, Any], errors: list[str]) -> None:
    status = data.get("evaluation", {}).get("status")
    runtime = data.get("runtime", {})
    execution = data.get("execution", {})
    component = data.get("component", {})
    runtime_artifact = data.get("runtime_artifact") or {}
    if status not in VALID_STATUSES:
        errors.append(f"invalid status: {status}")
        return

    if status in RUNTIME_STATUSES:
        required = {
            "component.version": component.get("version"),
            "component.content_sha256": component.get("content_sha256"),
            "runtime.provider": runtime.get("provider"),
            "runtime.model_id": runtime.get("model_id"),
            "execution.actual_output_path": execution.get("actual_output_path"),
            "execution.actual_output_sha256": execution.get("actual_output_sha256"),
        }
        if runtime_artifact:
            required.update({
                "runtime_artifact.channel": runtime_artifact.get("channel"),
                "runtime_artifact.package_name": runtime_artifact.get("package_name"),
                "runtime_artifact.package_version": runtime_artifact.get("package_version"),
                "runtime_artifact.release_id": runtime_artifact.get("release_id"),
                "runtime_artifact.source_revision": runtime_artifact.get("source_revision"),
                "runtime_artifact.payload_content_sha256": runtime_artifact.get("payload_content_sha256"),
                "runtime_artifact.component_content_sha256": runtime_artifact.get("component_content_sha256"),
            })
        missing = [name for name, value in required.items() if not value]
        if missing:
            errors.append(f"{status} requires runtime/component/output identity: {', '.join(missing)}")
    if status == "PASS" and execution.get("assisted"):
        errors.append("assisted run cannot be PASS")

    # New receipts separate the test verdict from whether the test actually ran.
    # Keep these fields optional when reading historical 1.0 receipts.
    if "outcome" in data or "execution_state" in data:
        if "outcome" not in data or "execution_state" not in data:
            errors.append("outcome and execution_state must be recorded together")
            return
        outcome = data.get("outcome")
        execution_state = data.get("execution_state")
        if execution_state not in VALID_EXECUTION_STATES:
            errors.append(f"invalid execution_state: {execution_state}")
        expected_outcome = STATUS_TO_OUTCOME.get(status)
        if outcome != expected_outcome:
            errors.append(f"outcome {outcome!r} does not match evaluation.status {status!r}")
        if status in {"PASS", "FAIL", "REVIEW_REQUIRED"} and execution_state != "executed":
            errors.append(f"{status} requires execution_state=executed")
        if status == "NOT_RUN" and execution_state == "executed":
            errors.append("NOT_RUN cannot have execution_state=executed")
        if status == "NOT_RUN" and not data.get("execution_state_reason"):
            errors.append("NOT_RUN requires execution_state_reason")


def _stored_path(root: Path, path: Path | None) -> str | None:
    if path is None:
        return None
    resolved = path.resolve()
    try:
        return resolved.relative_to(root.resolve()).as_posix()
    except ValueError:
        return str(resolved)


def _resolve_stored_path(root: Path, raw: str | None) -> Path | None:
    if not raw:
        return None
    path = Path(raw)
    return path if path.is_absolute() else root / path


def create_receipt(args: argparse.Namespace) -> dict[str, Any]:
    root = repo_root()
    target, case = find_case(root, args.case_id)
    input_path = root / case["input"]
    rubric_path = root / case["rubric"]

    status = args.status
    if status not in VALID_STATUSES:
        raise ValueError(f"invalid status: {status}")
    evidence_scope = getattr(args, "evidence_scope", "current-version")
    if evidence_scope not in VALID_EVIDENCE_SCOPES:
        raise ValueError(f"invalid evidence scope: {evidence_scope}")
    if status in RUNTIME_STATUSES and not args.output:
        raise ValueError(f"{status} requires --output")
    if status in RUNTIME_STATUSES:
        required_runtime = {
            "component_version": args.component_version,
            "component_digest": args.component_digest,
            "provider": args.provider,
            "model_id": args.model_id,
        }
        missing = [name for name, value in required_runtime.items() if not value]
        if missing:
            raise ValueError(f"{status} requires runtime/component identity: {', '.join(missing)}")
    if status == "PASS" and args.assisted:
        raise ValueError("assisted runs cannot be recorded as PASS")
    execution_state = getattr(args, "execution_state", None)
    if execution_state is None:
        execution_state = "executed" if status in RUNTIME_STATUSES else "not_executed"
    if execution_state not in VALID_EXECUTION_STATES:
        raise ValueError(f"invalid execution state: {execution_state}")
    expected_outcome = STATUS_TO_OUTCOME.get(status)
    if status in {"PASS", "FAIL", "REVIEW_REQUIRED"} and execution_state != "executed":
        raise ValueError(f"{status} requires execution_state=executed")
    if status == "NOT_RUN" and execution_state == "executed":
        raise ValueError("NOT_RUN cannot have execution_state=executed")
    execution_state_reason = getattr(args, "execution_state_reason", None) or args.note
    if status == "NOT_RUN" and not execution_state_reason:
        raise ValueError("NOT_RUN requires --execution-state-reason or --note")

    component_name = args.component or target
    if evidence_scope == "current-version" and status in RUNTIME_STATUSES:
        current_version, current_digest = current_component_identity(root, component_name)
        if args.component_version != current_version:
            raise ValueError(
                f"current-version evidence component version mismatch: {args.component_version} != {current_version}"
            )
        if args.component_digest != current_digest:
            raise ValueError("current-version evidence component content digest mismatch")
        current_revision = current_source_revision(root)
        if current_revision != "unknown" and args.source_revision != current_revision:
            raise ValueError(
                f"current-version evidence source revision mismatch: {args.source_revision} != {current_revision}"
            )

    output_path = Path(args.output).resolve() if args.output else None
    trace_path = Path(args.tool_trace).resolve() if args.tool_trace else None
    record = {
        "schema_version": "1.0",
        "outcome": expected_outcome,
        "execution_state": execution_state,
        "execution_state_reason": execution_state_reason,
        "evidence_scope": evidence_scope,
        "case": {
            "id": args.case_id,
            "target": target,
            "mode": case["mode"],
            "input_path": case["input"],
            "input_sha256": sha256_file(input_path),
            "rubric_path": case["rubric"],
            "rubric_sha256": sha256_file(rubric_path),
        },
        "component": {
            "name": component_name,
            "version": args.component_version,
            "content_sha256": args.component_digest,
        },
        "source_revision": args.source_revision,
        "runtime_artifact": getattr(args, "runtime_artifact", None),
        "runtime": {
            "provider": args.provider,
            "model_id": args.model_id,
            "reasoning": args.reasoning,
            "catalog": args.catalog,
            "tools": list(getattr(args, "tools", []) or []),
        },
        "execution": {
            "assisted": bool(args.assisted),
            "prompt": args.prompt,
            "actual_output_path": _stored_path(root, output_path),
            "actual_output_sha256": sha256_file(output_path) if output_path else None,
            "tool_trace_path": _stored_path(root, trace_path),
            "tool_trace_sha256": sha256_file(trace_path) if trace_path else None,
            "selection_findings": list(getattr(args, "selection_findings", []) or []),
            "evidence_origin": str(getattr(args, "evidence_origin", "runtime")),
        },
        "evaluation": {
            "status": status,
            "rubric_version": "1.0",
            "reviewer": args.reviewer,
            "timestamp_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
            "note": args.note,
        },
    }

    errors = validate_receipt_data(record, root=root, current_revision=current_source_revision(root))
    if errors:
        raise ValueError("; ".join(errors))
    return record


def _compare_resolved_case(case: dict[str, Any], resolved: dict[str, Any]) -> list[str]:
    """Compare a receipt case with an independently resolved case; performs no I/O.

    The caller is responsible for authenticating the resolved definitions and
    computing the digests from the exact intended source bytes.
    """
    errors = []
    for actual, expected, message in (
        (case.get("target"), resolved.get("target"), "stale evidence: case target mismatch"),
        (case.get("input_path"), resolved.get("input_path"), "stale evidence: input path mismatch"),
        (case.get("rubric_path"), resolved.get("rubric_path"), "stale evidence: rubric path mismatch"),
        (case.get("input_sha256"), resolved.get("input_sha256"), "stale evidence: input digest mismatch"),
        (case.get("rubric_sha256"), resolved.get("rubric_sha256"), "stale evidence: rubric digest mismatch"),
    ):
        if expected is None or actual != expected:
            errors.append(message)
    return errors


def _compare_resolved_runtime_files(status: str, execution: dict[str, Any],
                                    output: dict[str, Any], trace: dict[str, Any]) -> list[str]:
    """Compare file states and digests supplied by a caller; performs no I/O.

    ``ABSENT`` means no path was specified, ``MISSING`` means a specified file
    is unavailable, and ``VERIFIED`` contains the digest of bytes actually read.
    An unknown state never validates a specified file.
    """
    if status not in RUNTIME_STATUSES:
        return []
    errors = []
    for field, resolved, label in (("actual_output", output, "output"), ("tool_trace", trace, "tool trace")):
        if not execution.get(field + "_path"):
            continue  # Required output presence is enforced by the status contract.
        if resolved.get("state") != "VERIFIED" or not resolved.get("sha256"):
            errors.append(f"runtime evidence {label} is missing")
        elif execution.get(field + "_sha256") != resolved["sha256"]:
            errors.append(f"runtime evidence {label} digest mismatch")
    return errors


def _compare_resolved_component(component: dict[str, Any], identity: dict[str, Any]) -> list[str]:
    """Compare against caller-verified component identity; performs no I/O."""
    errors = []
    if identity.get("version") is None or component.get("version") != identity.get("version"):
        errors.append("stale evidence: component version mismatch")
    if identity.get("content_sha256") is None or component.get("content_sha256") != identity.get("content_sha256"):
        errors.append("stale evidence: component content digest mismatch")
    return errors


def _validate_u2_resolved_receipt(data: dict[str, Any], *, schema: dict[str, Any],
                                  resolved_case: dict[str, Any], output: dict[str, Any],
                                  trace: dict[str, Any], identity: dict[str, Any]) -> list[str]:
    """Validate one U2 receipt against externally verified, resolved facts without I/O.

    The caller must supply the trusted canonical receipt schema and resolve and
    authenticate every fact against the intended immutable source and evidence
    bytes. This does not itself prove provenance, runtime execution, independent
    grading, U1 intake, baseline approval, or release authorization.
    """
    if not all(isinstance(item, dict) for item in (data, schema, resolved_case, output, trace, identity)):
        return ["U2 resolved receipt input invalid"]
    schema_bytes = json.dumps(schema, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                              allow_nan=False).encode("utf-8")
    if hashlib.sha256(schema_bytes).hexdigest() != U2_RECEIPT_SCHEMA_CANONICAL_SHA256:
        return ["U2 receipt schema does not match canonical v1"]
    errors = [f"schema: {error.message}" for error in Draft202012Validator(schema).iter_errors(data)]
    if errors:
        return sorted(errors)
    # Schema errors normally catch these shapes. Fail closed even if a caller
    # accidentally provides an incomplete schema rather than the canonical one.
    if any(not isinstance(data.get(field), dict) for field in ("case", "component", "execution", "evaluation", "runtime")):
        return ["U2 receipt structure invalid"]
    _validate_status_contract(data, errors)
    case = data["case"]
    component = data["component"]
    execution = data["execution"]
    status = data["evaluation"].get("status")
    if status != "PASS":
        errors.append("U2 requires a PASS receipt")
    if data.get("evidence_scope") != "current-version":
        errors.append("U2 requires current-version evidence")

    def known(value: Any) -> bool:
        return isinstance(value, str) and bool(value.strip()) and value.strip().upper() not in {"UNKNOWN", "NOT_RUN", "N/A"}

    if not known(resolved_case.get("id")) or case.get("id") != resolved_case.get("id"):
        errors.append("U2 case ID mismatch")
    if resolved_case.get("mode") not in {"explicit", "natural-routing"} or case.get("mode") != resolved_case.get("mode"):
        errors.append("U2 case mode mismatch")
    for field in ("target", "input_path", "rubric_path"):
        if not known(resolved_case.get(field)):
            errors.append(f"U2 resolved case {field} missing")
    for field in ("input_sha256", "rubric_sha256"):
        if not isinstance(resolved_case.get(field), str) or not re.fullmatch(r"[0-9a-f]{64}", resolved_case[field]):
            errors.append(f"U2 resolved case {field} invalid")
    errors.extend(_compare_resolved_case(case, resolved_case))
    errors.extend(_compare_resolved_runtime_files(status, execution, output, trace))

    if not known(identity.get("name")) or component.get("name") != identity.get("name"):
        errors.append("U2 component name mismatch")
    if not known(identity.get("version")):
        errors.append("U2 component version missing")
    if not isinstance(identity.get("content_sha256"), str) or not re.fullmatch(r"[0-9a-f]{64}", identity["content_sha256"]):
        errors.append("U2 component digest invalid")
    revision = identity.get("source_revision")
    if not isinstance(revision, str) or not re.fullmatch(r"[0-9a-f]{40}", revision) or data.get("source_revision") != revision:
        errors.append("U2 source revision mismatch")
    artifact = data.get("runtime_artifact") or {}
    if not isinstance(artifact, dict):
        errors.append("U2 runtime artifact invalid")
    elif artifact.get("source_revision") and artifact["source_revision"] != revision:
        errors.append("runtime artifact/source evidence revision mismatch")
    for field in ("provider", "model_id", "reasoning"):
        if not known(data["runtime"].get(field)):
            errors.append(f"U2 runtime {field} unknown")
    errors.extend(_compare_resolved_component(component, identity))
    return errors


def validate_u2_resolved_receipt(data: dict[str, Any], *, schema: dict[str, Any],
                                 resolved_case: dict[str, Any], output: dict[str, Any],
                                 trace: dict[str, Any], identity: dict[str, Any]) -> list[str]:
    """Fail closed for malformed U2 input; no I/O or authorization is performed."""
    try:
        return _validate_u2_resolved_receipt(data, schema=schema, resolved_case=resolved_case,
                                             output=output, trace=trace, identity=identity)
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError, RecursionError):
        return ["U2 resolved receipt input invalid"]


def validate_receipt_data(
    data: dict[str, Any],
    *,
    root: Path | None = None,
    current_revision: str | None = None,
) -> list[str]:
    root = root or repo_root()
    schema = json.loads((root / "scripts/eval/schemas/evidence-record.schema.json").read_text(encoding="utf-8"))
    errors = [f"schema: {e.message}" for e in Draft202012Validator(schema).iter_errors(data)]
    _validate_status_contract(data, errors)

    case = data.get("case", {})
    try:
        target, current = find_case(root, case.get("id", ""))
    except KeyError as exc:
        return errors + [str(exc)]
    input_path = root / current["input"]
    rubric_path = root / current["rubric"]
    errors.extend(_compare_resolved_case(case, {
        "target": target, "input_path": current["input"], "rubric_path": current["rubric"],
        "input_sha256": sha256_file(input_path), "rubric_sha256": sha256_file(rubric_path),
    }))

    status = data.get("evaluation", {}).get("status")
    execution = data.get("execution", {})
    if status in RUNTIME_STATUSES:
        def resolve_file(raw: str | None) -> dict[str, str | None]:
            if not raw:
                return {"state": "ABSENT", "sha256": None}
            path = _resolve_stored_path(root, raw)
            if path is None or not path.is_file():
                return {"state": "MISSING", "sha256": None}
            return {"state": "VERIFIED", "sha256": sha256_file(path)}

        errors.extend(_compare_resolved_runtime_files(
            status, execution, resolve_file(execution.get("actual_output_path")),
            resolve_file(execution.get("tool_trace_path")),
        ))

    scope = data.get("evidence_scope")
    if scope == "current-version" and status in RUNTIME_STATUSES:
        component = data.get("component", {})
        component_name = component.get("name") or ""
        identity_revision = str(data.get("source_revision") or "")
        try:
            version, digest = component_identity_at_revision(root, component_name, identity_revision)
        except (KeyError, ValueError) as exc:
            try:
                version, digest = current_component_identity(root, component_name)
            except (KeyError, ValueError) as current_exc:
                errors.append(str(exc))
                errors.append(str(current_exc))
            else:
                identity_errors = _compare_resolved_component(component, {"version": version, "content_sha256": digest})
                revision_matches = current_revision == identity_revision if current_revision is not None else False
                if identity_errors or not revision_matches:
                    errors.append(str(exc))
                errors.extend(identity_errors)
        else:
            errors.extend(_compare_resolved_component(component, {"version": version, "content_sha256": digest}))
        runtime_artifact = data.get("runtime_artifact") or {}
        artifact_revision = runtime_artifact.get("source_revision")
        if artifact_revision and artifact_revision != identity_revision:
            errors.append("runtime artifact/source evidence revision mismatch")
        current_revision = current_revision if current_revision is not None else current_source_revision(root)
        if current_revision != "unknown" and data.get("source_revision") != current_revision:
            errors.append("stale evidence: source revision mismatch")
    return errors


def validate_receipt(path: Path) -> list[str]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return validate_receipt_data(data)


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)

    create = sub.add_parser("create")
    create.add_argument("--case-id", required=True)
    create.add_argument("--status", required=True, choices=sorted(VALID_STATUSES))
    create.add_argument("--execution-state", choices=sorted(VALID_EXECUTION_STATES))
    create.add_argument("--execution-state-reason")
    create.add_argument("--evidence-scope", choices=sorted(VALID_EVIDENCE_SCOPES), default="current-version")
    create.add_argument("--source-revision", required=True)
    create.add_argument("--component")
    create.add_argument("--component-version")
    create.add_argument("--component-digest")
    create.add_argument("--runtime-artifact-json")
    create.add_argument("--provider")
    create.add_argument("--model-id")
    create.add_argument("--reasoning")
    create.add_argument("--catalog", nargs="*", default=[])
    create.add_argument("--tools", nargs="*", default=[])
    create.add_argument("--prompt")
    create.add_argument("--output")
    create.add_argument("--tool-trace")
    create.add_argument("--reviewer")
    create.add_argument("--assisted", action="store_true")
    create.add_argument("--selection-finding", action="append", default=[])
    create.add_argument("--evidence-origin", choices=["runtime", "offline"], default="runtime")
    create.add_argument("--note")
    create.add_argument("--write", required=True)

    validate = sub.add_parser("validate")
    validate.add_argument("paths", nargs="+")

    args = parser.parse_args()
    if args.cmd == "create":
        args.runtime_artifact = (
            json.loads(Path(args.runtime_artifact_json).read_text(encoding="utf-8"))
            if args.runtime_artifact_json else None
        )
        args.selection_findings = args.selection_finding
        record = create_receipt(args)
        dest = Path(args.write)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(dest)
        return 0

    failed = False
    for raw in args.paths:
        path = Path(raw)
        errors = validate_receipt(path)
        if errors:
            failed = True
            for err in errors:
                print(f"[BLOCKER] {path}: {err}")
        else:
            print(f"{path}: OK")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
