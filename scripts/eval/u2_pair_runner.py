"""Bounded observation transport for a *trusted* in-process executor.

This module does not isolate a callable, run model evaluations, authenticate
evidence or authorize releases.  The caller must independently verify inputs,
executor identity and output directory, and must not supply untrusted code as
the callable.  In particular a hash supplied alongside bytes proves consistency,
not approval, origin, execution by a backend, or isolation.  It deliberately
provides no command-line or subprocess interface. A synchronous executor can
hang indefinitely: the host must enforce a deadline and termination outside this
process. Without host execution control, actual runtime integration is blocked.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from pathlib import Path
from typing import Any, Callable

_HEX40 = re.compile(r"[0-9a-f]{40}\Z")
_HEX64 = re.compile(r"[0-9a-f]{64}\Z")
_MAX_ARTIFACT = 5 * 1024 * 1024
_MAX_PROMPT = 256_000
_MAX_OUTPUT = 512_000
_FILES = ("baseline.output", "candidate.output")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _blocked(reason: str, *, status: str = "BLOCKED") -> dict[str, Any]:
    return {"status": status, "evaluation_state": "NOT_EVALUATED",
            "authorization_state": "NOT_AUTHORIZED", "grade": None,
            "verdict": None, "reason": reason,
            "authority": "CALLER_SUPPLIED_MATCH_ONLY", "runtime_attestation": "UNKNOWN"}


def _known(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip()) and value.strip().upper() not in {"UNKNOWN", "NOT_RUN", "N/A"}


def _validate_artifact(artifact: Any, label: str) -> bool:
    if not isinstance(artifact, dict) or artifact.get("label") != label:
        return False
    revision, digest, data = artifact.get("source_revision"), artifact.get("artifact_sha256"), artifact.get("artifact_bytes")
    return (isinstance(revision, str) and bool(_HEX40.fullmatch(revision))
            and isinstance(digest, str) and bool(_HEX64.fullmatch(digest))
            and isinstance(data, bytes) and 0 < len(data) <= _MAX_ARTIFACT and _sha(data) == digest
            and isinstance(artifact.get("classification"), str) and artifact.get("classification") in {"OWN", "IMPORTED", "EXTENDED", "COMPOSED"})


def _validate_case(case: Any) -> bool:
    if not isinstance(case, dict) or case.get("mode") != "manual-paired-test" or not _known(case.get("case_id")):
        return False
    prompt, rubric = case.get("prompt"), case.get("rubric")
    assertions, runtime = case.get("expected_assertions"), case.get("runtime")
    if not (isinstance(prompt, bytes) and 0 < len(prompt) <= _MAX_PROMPT
            and isinstance(rubric, bytes) and 0 < len(rubric) <= _MAX_PROMPT
            and _sha(prompt) == case.get("prompt_sha256") and _sha(rubric) == case.get("rubric_sha256")
            and isinstance(assertions, list) and assertions and all(_known(x) for x in assertions)
            and _known(case.get("grader_identity")) and isinstance(case.get("grader_sha256"), str)
            and _HEX64.fullmatch(case["grader_sha256"]) and isinstance(runtime, dict)):
        return False
    if set(runtime) != {"provider", "model", "reasoning", "tools_sha256", "channel"}:
        return False
    if not all(_known(runtime.get(key)) for key in ("provider", "model", "reasoning")):
        return False
    if runtime.get("channel") != "TEST" or not isinstance(runtime.get("tools_sha256"), str) or not _HEX64.fullmatch(runtime["tools_sha256"]):
        return False
    try:
        runtime_bytes = json.dumps(runtime, sort_keys=True, separators=(",", ":")).encode()
    except (TypeError, ValueError):
        return False
    return _sha(runtime_bytes) == case.get("runtime_sha256")


def _write_once(directory: Path, name: str, data: bytes) -> None:
    if not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_DIRECTORY") or os.open not in os.supports_dir_fd:
        raise ValueError("safe directory-relative writes unavailable")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    directory_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fd = os.open(name, flags, 0o600, dir_fd=directory_fd)
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
    finally:
        os.close(directory_fd)


def _plan_digest(case: dict[str, Any]) -> str:
    """Digest the caller-pinned plan; this does not authenticate the plan."""
    plan = {"schema_version": 1, **{key: case[key] for key in (
        "case_id", "mode", "prompt_sha256", "rubric_sha256", "expected_assertions",
        "grader_identity", "grader_sha256", "runtime_sha256")}}
    return _sha(json.dumps(plan, sort_keys=True, ensure_ascii=False,
                           separators=(",", ":")).encode("utf-8"))


def run_pair(baseline: Any, candidate: Any, case: Any, trusted_executor: Callable, *,
             output_dir: Path, trusted_plan_sha256: str | None = None) -> dict[str, Any]:
    """Record observations only. The caller must pin the plan independently.

    This callable has no timeout or cancellation. Actual integration requires
    host-enforced termination; an executor claim is not runtime attestation.
    Inputs and the output directory must be trusted and quiescent during setup.
    """
    try:
        if (not callable(trusted_executor) or not _validate_artifact(baseline, "baseline")
                or not _validate_artifact(candidate, "candidate") or not _validate_case(case)):
            return _blocked("INVALID_INPUT_OR_EXECUTOR")
        if not isinstance(trusted_plan_sha256, str) or not _HEX64.fullmatch(trusted_plan_sha256):
            return _blocked("TRUSTED_PLAN_PIN_REQUIRED")
        # Freeze independent validated copies before either callback may run.
        sides = tuple({key: item[key] for key in ("label", "source_revision", "artifact_sha256",
                                                   "artifact_bytes", "classification")}
                      for item in (baseline, candidate))
        frozen = {key: case[key] for key in ("case_id", "mode", "prompt", "prompt_sha256",
                  "rubric", "rubric_sha256", "grader_identity", "grader_sha256", "runtime_sha256")}
        frozen["expected_assertions"] = list(case["expected_assertions"])
        frozen["runtime"] = dict(case["runtime"])
        if (not _validate_case(frozen) or not all(_validate_artifact(item, item["label"]) for item in sides)
                or _plan_digest(frozen) != trusted_plan_sha256):
            return _blocked("PLAN_OR_FROZEN_INPUT_MISMATCH")
    except (TypeError, ValueError, KeyError, RecursionError):
        return _blocked("INVALID_INPUT_OR_EXECUTOR")
    if not isinstance(output_dir, Path):
        return _blocked("INVALID_OUTPUT_DIRECTORY")
    try:
        if output_dir.is_symlink() or not output_dir.is_dir() or any(output_dir.iterdir()):
            return _blocked("OUTPUT_DIRECTORY_NOT_EMPTY_OR_UNSAFE")
        _write_once(output_dir, "reservation.json", b'{"state":"RESERVED"}\n')
        hashes: dict[str, str] = {}
        delivered: dict[str, str] = {}
        for item, name in zip(sides, _FILES):
            # Never forward private evaluator data. Keep a second copy to detect
            # callback mutation; it cannot establish what a backend consumed.
            expected = {"candidate": dict(item), "case_id": frozen["case_id"],
                        "prompt": frozen["prompt"], "prompt_sha256": frozen["prompt_sha256"],
                        "runtime": dict(frozen["runtime"])}
            request = {**expected, "candidate": dict(item), "runtime": dict(frozen["runtime"])}
            delivered[item["label"]] = _sha(request["prompt"])
            try:
                response = trusted_executor(request)
                if request != expected:
                    return _blocked("EXECUTOR_MUTATED_REQUEST", status="PARTIAL")
                if (not isinstance(response, dict) or response.get("execution_state") != "executed"
                        or not isinstance(response.get("output"), bytes) or len(response["output"]) > _MAX_OUTPUT):
                    return _blocked("EXECUTOR_OBSERVATION_INVALID", status="PARTIAL")
            except Exception:
                return _blocked("EXECUTOR_UNAVAILABLE", status="PARTIAL")
            data = response["output"]
            _write_once(output_dir, name, data)
            hashes[name] = _sha(data)
        manifest = {"schema_version": 1, "files": hashes, "evaluation_state": "NOT_EVALUATED",
                    "authorization_state": "NOT_AUTHORIZED", "runtime_attestation": "UNKNOWN",
                    "case_id": frozen["case_id"], "prompt_sha256": frozen["prompt_sha256"],
                    "runtime_sha256": frozen["runtime_sha256"], "evaluation_plan_sha256": trusted_plan_sha256,
                    "delivered_prompt_sha256": delivered,
                    "artifacts": {item["label"]: {"source_revision": item["source_revision"],
                                  "artifact_sha256": item["artifact_sha256"]} for item in sides}}
        _write_once(output_dir, "manifest.json", (json.dumps(manifest, sort_keys=True, separators=(",", ":")) + "\n").encode())
        return {**_blocked("INDEPENDENT_EVALUATION_REQUIRED"), "status": "OBSERVATIONS_RECORDED"}
    except (OSError, ValueError, TypeError):
        return _blocked("EVIDENCE_WRITE_FAILED")


def verify_pair_evidence(output_dir: Path, *, trusted_evidence_verifier: Callable[[Path, str], bool],
                         trusted_plan_sha256: str | None = None) -> dict[str, str]:
    """Check local file consistency with an explicit caller-supplied verifier.

    The manifest and verifier are not authenticated by this helper.  Callers
    requiring provenance must independently pin and authenticate them.
    """
    if (not isinstance(trusted_plan_sha256, str) or not _HEX64.fullmatch(trusted_plan_sha256)):
        raise ValueError("trusted plan pin required")
    if not callable(trusted_evidence_verifier) or not isinstance(output_dir, Path) or output_dir.is_symlink() or not output_dir.is_dir():
        raise ValueError("trusted verifier and private evidence directory required")
    try:
        def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
            result: dict[str, Any] = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError("duplicate key")
                result[key] = value
            return result

        reservation = output_dir / "reservation.json"
        info = reservation.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 64
                or reservation.read_bytes() != b'{"state":"RESERVED"}\n'):
            raise ValueError("invalid reservation")
        manifest_path = output_dir / "manifest.json"
        info = manifest_path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 8192:
            raise ValueError("invalid manifest")
        manifest = json.loads(manifest_path.read_bytes(), object_pairs_hook=unique)
        if (not isinstance(manifest, dict) or manifest.get("schema_version") != 1
                or set(manifest) != {"schema_version", "files", "evaluation_state", "authorization_state",
                                     "runtime_attestation", "case_id", "prompt_sha256", "runtime_sha256", "artifacts",
                                     "evaluation_plan_sha256", "delivered_prompt_sha256"}
                or manifest.get("evaluation_state") != "NOT_EVALUATED"
                or manifest.get("authorization_state") != "NOT_AUTHORIZED"
                or manifest.get("runtime_attestation") != "UNKNOWN"
                or manifest.get("evaluation_plan_sha256") != trusted_plan_sha256):
            raise ValueError("invalid manifest")
        delivered = manifest.get("delivered_prompt_sha256")
        if (not isinstance(delivered, dict) or set(delivered) != {"baseline", "candidate"}
                or any(digest != manifest.get("prompt_sha256") for digest in delivered.values())):
            raise ValueError("invalid delivered prompts")
        artifacts = manifest.get("artifacts")
        if (not _known(manifest.get("case_id")) or not isinstance(manifest.get("prompt_sha256"), str)
                or not _HEX64.fullmatch(manifest["prompt_sha256"])
                or not isinstance(manifest.get("runtime_sha256"), str) or not _HEX64.fullmatch(manifest["runtime_sha256"])
                or not isinstance(artifacts, dict) or set(artifacts) != {"baseline", "candidate"}):
            raise ValueError("invalid observation identity")
        for item in artifacts.values():
            if (not isinstance(item, dict) or not isinstance(item.get("source_revision"), str)
                    or not _HEX40.fullmatch(item["source_revision"])
                    or not isinstance(item.get("artifact_sha256"), str) or not _HEX64.fullmatch(item["artifact_sha256"])):
                raise ValueError("invalid observation identity")
        files = manifest.get("files")
        if not isinstance(files, dict) or set(files) != set(_FILES):
            raise ValueError("invalid evidence inventory")
        for name in _FILES:
            digest = files[name]
            path = output_dir / name
            info = path.lstat()
            if (not isinstance(digest, str) or not _HEX64.fullmatch(digest) or not stat.S_ISREG(info.st_mode)
                    or info.st_nlink != 1 or info.st_size > _MAX_OUTPUT or _sha(path.read_bytes()) != digest
                    or trusted_evidence_verifier(path, digest) is not True):
                raise ValueError("evidence mismatch")
    except (OSError, TypeError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ValueError("invalid evidence") from exc
    return {"status": "CONSISTENT_NOT_AUTHENTICATED", "evaluation_state": "NOT_EVALUATED",
            "authorization_state": "NOT_AUTHORIZED"}
