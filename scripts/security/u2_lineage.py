"""Verify one source-snapshot lineage for U2; this does not authorize release.

The coordinator must independently authenticate the registry and evidence pins,
own the snapshot and prevent concurrent modification. Hash equality alone proves
neither reviewer identity nor isolation. This module never executes skill code.
"""
from __future__ import annotations

import hashlib
import os
from datetime import datetime
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
from typing import Any
from urllib.parse import urlsplit

from scripts.provenance import catalog
from scripts.security import external_skill_intake as intake
from scripts.security import external_skill_update as update
from scripts.security import propose_skill_adaptation as adaptation

ROOT = Path(__file__).resolve().parents[2]
HEX40 = re.compile(r"[0-9a-f]{40}\Z")
HEX64 = re.compile(r"[0-9a-f]{64}\Z")
MAX_SOURCE_BYTES = 16 * 1024 * 1024
MAX_GIT_OUTPUT_BYTES = 32 * 1024 * 1024


class _Blocked(ValueError):
    pass


def _git(root: Path, *args: str) -> bytes:
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update({"GIT_NO_REPLACE_OBJECTS": "1", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_OPTIONAL_LOCKS": "0", "HOME": "/nonexistent"})
    try:
        result = subprocess.run(["git", "-c", "core.fsmonitor=false", "-C", str(root), *args], env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise _Blocked("SOURCE_GIT_UNAVAILABLE") from exc
    if result.returncode or len(result.stdout) > MAX_GIT_OUTPUT_BYTES:
        raise _Blocked("SOURCE_GIT_UNAVAILABLE")
    return result.stdout


def _hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _safe_path(value: str) -> str:
    if not isinstance(value, str):
        raise _Blocked("SOURCE_PATH_INVALID")
    try:
        normalized = intake.normalize_relative_path(value)
    except intake.IntakeError as exc:
        raise _Blocked("SOURCE_PATH_INVALID") from exc
    if normalized != value or ".git" in PurePosixPath(value).parts:
        raise _Blocked("SOURCE_PATH_INVALID")
    return value


def _snapshot(root: Path, revision: str) -> dict[str, tuple[bytes, int]]:
    """Check actual files and modes against Git, including untracked files.

    Caller-controlled root must be private and quiescent; this check does not
    prevent a concurrent process from changing files between operations.
    """
    if not isinstance(root, Path) or root.is_symlink() or not root.is_dir():
        raise _Blocked("SOURCE_ROOT_INVALID")
    if not isinstance(revision, str) or not HEX40.fullmatch(revision):
        raise _Blocked("SOURCE_REVISION_INVALID")
    root = root.resolve(strict=True)
    if _git(root, "rev-parse", "--show-toplevel").decode("utf-8").strip() != str(root):
        raise _Blocked("SOURCE_ROOT_INVALID")
    if _git(root, "rev-parse", "HEAD").decode("ascii").strip() != revision:
        raise _Blocked("SOURCE_REVISION_MISMATCH")
    raw = _git(root, "ls-tree", "-r", "-z", "--full-tree", revision, "--", "skills", "workflows",
               "provenance/registry.yaml", str(catalog.SCHEMA_PATH))
    if raw and not raw.endswith(b"\0"):
        raise _Blocked("SOURCE_TREE_INVALID")
    expected: dict[str, tuple[bytes, int]] = {}
    for entry in raw.split(b"\0"):
        if not entry:
            continue
        metadata, sep, path_data = entry.partition(b"\t")
        fields = metadata.split()
        if not sep or len(fields) != 3 or fields[0] not in {b"100644", b"100755"} or fields[1] != b"blob":
            raise _Blocked("SOURCE_TREE_INVALID")
        path = _safe_path(path_data.decode("utf-8"))
        if path in expected:
            raise _Blocked("SOURCE_TREE_INVALID")
        blob = _git(root, "cat-file", "blob", fields[2].decode("ascii"))
        if len(blob) > MAX_SOURCE_BYTES:
            raise _Blocked("SOURCE_TREE_INVALID")
        expected[path] = (blob, int(fields[0], 8) & 0o777)
    for required in (str(catalog.REGISTRY_PATH), str(catalog.SCHEMA_PATH), "workflows/runtime-registry.yaml"):
        if required not in expected:
            raise _Blocked("SOURCE_TREE_INCOMPLETE")
    if expected[str(catalog.SCHEMA_PATH)][0] != (ROOT / catalog.SCHEMA_PATH).read_bytes():
        raise _Blocked("REGISTRY_SCHEMA_MISMATCH")

    # Check every path before catalog opens any source/registry file. These
    # roots contain the actual capability inventory and cannot gain extra files.
    seen: set[str] = set()
    for area in ("skills", "workflows"):
        base = root / area
        if base.is_symlink() or not base.is_dir():
            raise _Blocked("SOURCE_TREE_INVALID")
        dirs_expected = {str(PurePosixPath(name).parent) for name in expected if name.startswith(area + "/")}
        dirs_expected |= {str(parent) for name in expected if name.startswith(area + "/")
                          for parent in PurePosixPath(name).parents if str(parent).startswith(area + "/")}
        for directory, dirs, names in os.walk(base, followlinks=False):
            for name in dirs:
                child = Path(directory) / name
                if child.is_symlink() or child.relative_to(root).as_posix() not in dirs_expected:
                    raise _Blocked("SOURCE_TREE_MISMATCH")
            for name in names:
                child = Path(directory) / name
                rel = child.relative_to(root).as_posix()
                if rel not in expected:
                    raise _Blocked("SOURCE_TREE_MISMATCH")
                seen.add(rel)
    for name in (str(catalog.REGISTRY_PATH), str(catalog.SCHEMA_PATH)):
        seen.add(name)
    if seen != set(expected):
        raise _Blocked("SOURCE_TREE_MISMATCH")
    for name, (blob, mode) in expected.items():
        path = root / name
        # Reject symlinks in every parent as well as at the leaf.
        if any((root / parent).is_symlink() for parent in PurePosixPath(name).parents if str(parent) != "."):
            raise _Blocked("SOURCE_TREE_INVALID")
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_SOURCE_BYTES:
            raise _Blocked("SOURCE_TREE_INVALID")
        if bool(info.st_mode & 0o111) != bool(mode & 0o111) or path.read_bytes() != blob:
            raise _Blocked("SOURCE_TREE_MISMATCH")
    return expected


def _trusted(value: Any, pin: Any) -> None:
    if not isinstance(pin, str) or not HEX64.fullmatch(pin) or intake.canonical_digest(value) != pin:
        raise _Blocked("EVIDENCE_PIN_MISMATCH")


def _external(record: dict, evidence: Any, pins: Any, local: dict[str, tuple[bytes, int]]) -> None:
    if not isinstance(evidence, dict) or not isinstance(pins, dict):
        raise _Blocked("EXTERNAL_EVIDENCE_MISSING")
    receipt, review, archive = evidence.get("receipt"), evidence.get("review"), evidence.get("archive")
    if not isinstance(receipt, dict) or not isinstance(review, dict) or not isinstance(archive, bytes):
        raise _Blocked("EXTERNAL_EVIDENCE_MISSING")
    _trusted(receipt, pins.get("receipt_sha256"))
    _trusted(review, pins.get("review_sha256"))
    source = receipt.get("source")
    if not isinstance(source, dict) or source.get("source_digest") != _hash(archive):
        raise _Blocked("UPSTREAM_ARCHIVE_MISMATCH")
    # GitHub's zipball wraps repository paths in one generated root directory.
    # Use the same parser and root normalization as the existing fetcher.
    files, modes = intake.inventory_zip_with_modes(archive, subdir=source.get("subdir"), strip_github_root=True)
    update._validate_snapshot(receipt, source, files)
    if not modes or set(modes) != set(files) or any(mode is None for mode in modes.values()):
        raise _Blocked("UPSTREAM_MODE_UNKNOWN")
    if receipt.get("license_decision") not in {"APPROVED", "REVIEW_REQUIRED"} or not receipt.get("license_evidence"):
        raise _Blocked("LICENSE_EVIDENCE_MISSING")
    if receipt.get("license_evidence") != intake._license_paths(files):
        raise _Blocked("LICENSE_EVIDENCE_MISMATCH")
    if (receipt.get("security_review") or {}).get("status") != "REVIEW_REQUIRED":
        raise _Blocked("SECURITY_REVIEW_BLOCKED")
    if intake.scan_quarantined_files(files).get("status") != "REVIEW_REQUIRED":
        raise _Blocked("SECURITY_SCAN_BLOCKED")
    if not intake.validate_review_authorization(receipt, review)[0]:
        raise _Blocked("INTAKE_REVIEW_NOT_APPROVED")
    ref = record.get("upstream") or {}
    parsed = urlsplit(str(ref.get("url") or ""))
    repository = str(source.get("repository") or "")
    if (ref.get("provider") != "github" or parsed.scheme != "https" or parsed.hostname != "github.com"
            or parsed.username is not None or parsed.password is not None or parsed.port is not None
            or parsed.path.strip("/").casefold() != repository.casefold() or parsed.query or parsed.fragment
            or ref.get("commit") != source.get("commit")
            or str(ref.get("path") or "").strip("/") not in ({"", "."} if source.get("subdir") is None else {source["subdir"]})
            or ref.get("content_sha256") != receipt.get("inventory_sha256")):
        raise _Blocked("UPSTREAM_LINEAGE_MISMATCH")
    skill_paths = receipt.get("skill_paths")
    if not isinstance(skill_paths, list) or len(skill_paths) != 1:
        raise _Blocked("UPSTREAM_SKILL_AMBIGUOUS")
    skill = _safe_path(skill_paths[0])
    prefix = PurePosixPath(skill).parent.as_posix()
    prefix = "" if prefix == "." else prefix + "/"
    package_files = {name[len(prefix):]: data for name, data in files.items() if name.startswith(prefix)}
    package_modes = {name[len(prefix):]: modes[name] for name in files if name.startswith(prefix)}
    if record["classification"] == "IMPORTED" and record["local_modifications"]["status"] == "NONE":
        if set(local) != set(package_files) or any(local[name] != (package_files[name], package_modes[name]) for name in local):
            raise _Blocked("IMPORTED_CONTENT_MISMATCH")
        return
    _adapted(record, evidence, pins, receipt, source, skill, package_files, package_modes, local)


def _adapted(record: dict, evidence: dict, pins: dict, receipt: dict, source: dict, skill: str,
             upstream: dict[str, bytes], modes: dict[str, int | None], local: dict[str, tuple[bytes, int]]) -> None:
    proposal, change = evidence.get("proposal"), evidence.get("change_record")
    if not isinstance(proposal, dict) or not isinstance(change, dict):
        raise _Blocked("ADAPTATION_EVIDENCE_MISSING")
    _trusted(proposal, pins.get("proposal_sha256"))
    _trusted(change, pins.get("change_record_sha256"))
    original_rows = [{"path": name, "sha256": _hash(data)} for name, data in sorted(upstream.items())]
    local_rows = [{"path": name, "sha256": _hash(data)} for name, (data, _) in sorted(local.items())]
    if (proposal.get("status") != "FINALIZED_SCOPED_PR_PROPOSAL" or proposal.get("release_eligible") is not False
            or proposal.get("package_name") != record.get("name")
            or proposal.get("automatic_merge_or_publish") is not False or proposal.get("decision") not in adaptation.ALLOWED_DECISIONS
            or proposal.get("source") != source or proposal.get("source_skill_path") != skill
            or proposal.get("intake_receipt_sha256") != intake.receipt_digest(receipt)
            or proposal.get("intake_inventory_sha256") != receipt.get("inventory_sha256")
            or proposal.get("source_package_files") != original_rows
            or proposal.get("source_package_sha256") != adaptation._package_digest(original_rows)
            or proposal.get("package_files") != local_rows or proposal.get("package_sha256") != adaptation._package_digest(local_rows)
            or proposal.get("change_record_sha256") != intake.canonical_digest(change)):
        raise _Blocked("ADAPTATION_IDENTITY_MISMATCH")
    if (change.get("schema_version") != 1 or change.get("intake_receipt_sha256") != intake.receipt_digest(receipt)
            or change.get("source_package_sha256") != proposal.get("source_package_sha256")
            or change.get("matcher_report_sha256") != proposal.get("matcher_report_sha256")):
        raise _Blocked("ADAPTATION_IDENTITY_MISMATCH")
    details = proposal.get("local_modifications") or {}
    if (details.get("status") != "HUMAN_REVIEWED" or details.get("reviewer") != change.get("reviewer")
            or details.get("reviewed_at") != change.get("reviewed_at") or details.get("rationale") != change.get("rationale")
            or not isinstance(change.get("reviewer"), str) or not change["reviewer"].strip()
            or not isinstance(change.get("rationale"), str) or not change["rationale"].strip()):
        raise _Blocked("ADAPTATION_REVIEW_MISSING")
    try:
        reviewed_at = datetime.fromisoformat(str(change.get("reviewed_at", "")).replace("Z", "+00:00"))
        if reviewed_at.tzinfo is None:
            raise ValueError
    except ValueError as exc:
        raise _Blocked("ADAPTATION_REVIEW_MISSING") from exc
    changes = change.get("changes")
    if not isinstance(changes, list):
        raise _Blocked("ADAPTATION_REVIEW_MISSING")
    described = {}
    for item in changes:
        if not isinstance(item, dict) or not isinstance(item.get("rationale"), str) or not item["rationale"].strip():
            raise _Blocked("ADAPTATION_REVIEW_MISSING")
        name = _safe_path(item.get("path"))
        if name in described:
            raise _Blocked("ADAPTATION_REVIEW_MISSING")
        kind = "ADDED" if name not in upstream else ("REMOVED" if name not in local else "MODIFIED")
        described[name] = {"path": name, "rationale": item["rationale"], "change": kind}
    changed = {name for name in set(upstream) | set(local)
               if name not in upstream or name not in local or upstream[name] != local[name][0]}
    if not changed or set(described) != changed or details.get("items") != [described[name] for name in sorted(changed)]:
        raise _Blocked("ADAPTATION_CHANGE_MISMATCH")
    # The finalized v1 proposal records hashes but no executable mode changes.
    # Do not silently bless any mode change or new executable resource.
    for name, (_, mode) in local.items():
        if name in modes and bool(mode & 0o111) != bool(modes[name] & 0o111):
            raise _Blocked("ADAPTATION_MODE_UNREVIEWED")
        if name not in modes and mode & 0o111:
            raise _Blocked("ADAPTATION_MODE_UNREVIEWED")


def verify_lineage(snapshot_root: Path, revision: str, root_source: str, external_evidence: Any,
                   *, trusted_registry_sha256: Any, trusted_evidence_pins: Any) -> dict[str, Any]:
    """Verify a selected lineage in one caller-attested, quiescent Git snapshot.

    READY means only the selected source graph matched the supplied trusted pins.
    The caller must separately authenticate those pins, perform complete impact,
    runtime/behavioral, license/security decision and release gates.

    ``snapshot_inventory_sha256`` covers all files checked by ``_snapshot``:
    a path-sorted list of ``{path, mode, sha256}``, with mode as the Git file
    permission integer and sha256 of the Git blob bytes, encoded with the
    existing intake ``canonical_digest`` convention. It is not a package digest
    or a claim that the snapshot was executed.
    """
    result: dict[str, Any] = {"status": "BLOCKED", "reasons": [], "sources": [],
                              "authority": "CALLER_ATTESTED", "authorization_state": "NOT_AUTHORIZED",
                              "consumer_impact": "UNKNOWN", "runtime": "NOT_RUN", "lineage": [],
                              "source_revision": None, "root_source": None, "snapshot_inventory_sha256": None}
    try:
        root_source = _safe_path(root_source)
        if not isinstance(external_evidence, dict) or not isinstance(trusted_evidence_pins, dict):
            raise _Blocked("EXTERNAL_EVIDENCE_INVALID")
        snapshot = _snapshot(snapshot_root, revision)
        registry = catalog.load_registry(snapshot_root)
        if not isinstance(trusted_registry_sha256, str) or not HEX64.fullmatch(trusted_registry_sha256) or catalog.registry_digest(registry) != trusted_registry_sha256:
            raise _Blocked("REGISTRY_PIN_MISMATCH")
        by_source = catalog.records_by_source(registry)
        discovered = {row["source"]: row for row in catalog.discover_sources(snapshot_root)}
        for path, row in by_source.items():
            actual = discovered.get(path)
            if not isinstance(actual, dict) or any(row.get(key) != actual.get(key) for key in ("kind", "name", "source_sha256")):
                raise _Blocked("REGISTRY_IDENTITY_MISMATCH")
        if root_source not in by_source:
            raise _Blocked("LINEAGE_SOURCE_MISSING")
        visiting: set[str] = set()
        visited: set[str] = set()

        def visit(source_path: str) -> None:
            if source_path in visiting:
                raise _Blocked("LINEAGE_CYCLE")
            if source_path in visited:
                return
            row = by_source.get(source_path)
            if not isinstance(row, dict):
                raise _Blocked("LINEAGE_SOURCE_MISSING")
            if row.get("classification") not in {"OWN", "IMPORTED", "EXTENDED", "COMPOSED"} or (row.get("verification") or {}).get("state") != "VERIFIED":
                raise _Blocked("LINEAGE_UNVERIFIED")
            if (row.get("local_modifications") or {}).get("status") == "UNKNOWN":
                raise _Blocked("LINEAGE_UNVERIFIED")
            if (row.get("license") or {}).get("status") not in {"VERIFIED", "NOT_APPLICABLE"}:
                raise _Blocked("LICENSE_UNVERIFIED")
            if not row.get("basis_evidence") or row.get("source_sha256") != _hash(snapshot[source_path][0]):
                raise _Blocked("LINEAGE_SOURCE_MISMATCH")
            visiting.add(source_path)
            for child in sorted(set(row["components"] + row["dependencies"])):
                visit(child)
            if row["classification"] in {"IMPORTED", "EXTENDED"}:
                base = str(PurePosixPath(source_path).parent) + "/"
                local = {name[len(base):]: item for name, item in snapshot.items() if name.startswith(base)}
                _external(row, external_evidence.get(source_path), trusted_evidence_pins.get(source_path), local)
            visiting.remove(source_path)
            visited.add(source_path)

        visit(root_source)
        result["sources"] = sorted(visited)
        result["lineage"] = [{"source": path, "classification": by_source[path]["classification"],
                              "source_sha256": by_source[path]["source_sha256"],
                              "components": list(by_source[path]["components"]),
                              "dependencies": list(by_source[path]["dependencies"])} for path in sorted(visited)]
        result["consumer_impact"] = "UNKNOWN" if any(
            row.get("classification") == "UNKNOWN" or row.get("verification", {}).get("state") != "VERIFIED"
            for row in registry["records"]
        ) else "NOT_EVALUATED"
        result["source_revision"] = revision
        result["root_source"] = root_source
        result["snapshot_inventory_sha256"] = intake.canonical_digest([
            {"path": path, "mode": mode, "sha256": _hash(data)}
            for path, (data, mode) in sorted(snapshot.items())
        ])
        result["status"] = "READY"
    except _Blocked as exc:
        result["reasons"].append(str(exc))
    except (ValueError, TypeError, KeyError, AttributeError, OSError, UnicodeError, RecursionError):
        result["reasons"].append("LINEAGE_EVIDENCE_INVALID")
    return result
