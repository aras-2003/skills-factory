"""Restore a pinned Lab artifact into a private, local TEST-only channel.

This utility never publishes a Site or executes code from an artifact.  The
acceptance record and its hashes are caller-attested, not authenticated.  The
channel directory and its parent must be private, owned and quiescent; this is
not a multi-user storage service or production rollback mechanism.
"""
from __future__ import annotations

import argparse
import asyncio
import contextlib
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
from typing import Any

from scripts.security.external_skill_intake import IntakeError, inventory_zip_with_modes

ROOT = Path(__file__).resolve().parents[2]
_HEX40 = re.compile(r"[0-9a-f]{40}\Z")
_HEX64 = re.compile(r"[0-9a-f]{64}\Z")
_MARKER = b"skills-factory-private-test-lab-v1\n"


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _blocked(reason: str) -> dict[str, Any]:
    return {"status": "BLOCKED", "reason": reason, "channel": "TEST_LOCAL_LAB",
            "acceptance_authority": "CALLER_ATTESTED_ONLY", "release_authorized": False}


def _private_directory(path: Path) -> bool:
    try:
        info = path.lstat()
        return (stat.S_ISDIR(info.st_mode) and not path.is_symlink() and info.st_uid == os.getuid()
                and not (stat.S_IMODE(info.st_mode) & 0o077))
    except OSError:
        return False


def _regular_bytes(path: Path, limit: int) -> bytes:
    if not isinstance(path, Path):
        raise ValueError("bad path")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > limit:
            raise ValueError("not a bounded regular file")
        with os.fdopen(fd, "rb", closefd=False) as stream:
            data = stream.read(limit + 1)
        if len(data) != info.st_size:
            raise ValueError("changed file")
        return data
    finally:
        os.close(fd)


def _unique_json(data: bytes) -> Any:
    def unique(items):
        out = {}
        for key, value in items:
            if key in out:
                raise ValueError("duplicate key")
            out[key] = value
        return out
    return json.loads(data, object_pairs_hook=unique)


def _payload_digest(files: dict[str, bytes]) -> str:
    digest = hashlib.sha256()
    for path, data in sorted(files.items()):
        if path == "release-manifest.json" or "__pycache__" in Path(path).parts or Path(path).suffix in {".pyc", ".pyo"}:
            continue
        name = path.encode("utf-8")
        digest.update(len(name).to_bytes(4, "big"))
        digest.update(name)
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(data)
    return digest.hexdigest()


def _verify_artifact(archive: Path, manifest: Path, accepted: Any) -> tuple[dict[str, bytes], dict[str, int | None], bytes, bytes, dict[str, str]]:
    if not isinstance(accepted, dict) or set(accepted) != {"source_revision", "release_id", "channel", "payload_sha256", "archive_sha256", "manifest_sha256", "acceptance_reference"}:
        raise ValueError("invalid accepted record")
    if (not isinstance(accepted["acceptance_reference"], str) or not accepted["acceptance_reference"].strip()
            or accepted["channel"] != "lab" or not isinstance(accepted["source_revision"], str)
            or not _HEX40.fullmatch(accepted["source_revision"])
            or not isinstance(accepted["release_id"], str) or not accepted["release_id"].strip()
            or any(not isinstance(accepted[k], str) or not _HEX64.fullmatch(accepted[k])
                   for k in ("archive_sha256", "manifest_sha256", "payload_sha256"))):
        raise ValueError("invalid accepted record")
    archive_bytes = _regular_bytes(archive, 25 * 1024 * 1024)
    manifest_bytes = _regular_bytes(manifest, 1024 * 1024)
    if _sha(archive_bytes) != accepted["archive_sha256"] or _sha(manifest_bytes) != accepted["manifest_sha256"]:
        raise ValueError("artifact digest mismatch")
    files, modes = inventory_zip_with_modes(archive_bytes)
    if files.get("release-manifest.json") != manifest_bytes:
        raise ValueError("embedded manifest mismatch")
    doc = _unique_json(manifest_bytes)
    if (not isinstance(doc, dict) or any(doc.get(field) != accepted[key] for field, key in (
            ("source_revision", "source_revision"), ("channel", "channel"), ("release_id", "release_id"),
            ("payload_content_sha256", "payload_sha256"))) or _payload_digest(files) != accepted["payload_sha256"]):
        raise ValueError("manifest or payload mismatch")
    if not any(path.startswith("skills/") and path.endswith("/SKILL.md") for path in files):
        raise ValueError("missing skills")
    return files, modes, archive_bytes, manifest_bytes, dict(accepted)


def _safe_channel(channel: Path) -> bool:
    try:
        return (isinstance(channel, Path) and _private_directory(channel.parent) and _private_directory(channel)
                and _regular_bytes(channel / ".test-channel", 128) == _MARKER
                and _private_directory(channel / "objects"))
    except (OSError, ValueError):
        return False


@contextlib.contextmanager
def _lock(channel: Path):
    fd = os.open(channel / ".lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid():
            raise ValueError("unsafe lock")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def _write_once(path: Path, data: bytes, *, mode: int = 0o600) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fchmod(stream.fileno(), mode)
        os.fsync(stream.fileno())


def _stage(channel: Path, files: dict[str, bytes], modes: dict[str, int | None],
           archive: bytes, manifest: bytes, accepted: dict[str, str]) -> None:
    objects = channel / "objects"
    final = objects / accepted["archive_sha256"]
    if final.exists() or final.is_symlink():
        if not _private_directory(final) or not _private_directory(final / "package"):
            raise ValueError("unsafe stored object")
        stored_files, stored_modes, _, _, _ = _verify_artifact(final / "artifact.zip", final / "manifest.json", accepted)
        _check_package(final / "package", stored_files, stored_modes)
        return
    temporary = Path(tempfile.mkdtemp(prefix=".stage-", dir=objects))
    try:
        _write_once(temporary / "artifact.zip", archive)
        _write_once(temporary / "manifest.json", manifest)
        package = temporary / "package"
        package.mkdir(mode=0o700)
        for name, data in files.items():
            target = package / name
            target.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            _write_once(target, data, mode=0o600 | ((modes[name] or 0) & 0o111))
        os.rename(temporary, final)
    finally:
        if temporary.exists():
            shutil.rmtree(temporary)


def _save_state(channel: Path, state: dict[str, Any]) -> None:
    fd, filename = tempfile.mkstemp(prefix=".state-", dir=channel)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write((json.dumps(state, sort_keys=True) + "\n").encode())
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(filename, channel / "state.json")
        dir_fd = os.open(channel, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    finally:
        if os.path.exists(filename):
            os.unlink(filename)


def _check_package(package: Path, expected: dict[str, bytes], modes: dict[str, int | None]) -> None:
    actual = {}
    for path in package.rglob("*"):
        info = path.lstat()
        if stat.S_ISDIR(info.st_mode):
            continue
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("unsafe package member")
        relative = path.relative_to(package).as_posix()
        if relative not in modes or stat.S_IMODE(info.st_mode) != 0o600 | ((modes[relative] or 0) & 0o111):
            raise ValueError("installed file mode mismatch")
        actual[relative] = _regular_bytes(path, 25 * 1024 * 1024)
    if actual != expected:
        raise ValueError("installed package mismatch")


def _read_state(channel: Path) -> dict[str, Any]:
    if not _safe_channel(channel):
        raise ValueError("unsafe channel")
    state = _unique_json(_regular_bytes(channel / "state.json", 16384))
    if (not isinstance(state, dict) or state.get("schema_version") != 1
            or state.get("status") not in {"ACTIVATED_UNVERIFIED", "VERIFIED"}
            or not isinstance(state.get("accepted"), dict)):
        raise ValueError("invalid state")
    accepted = state["accepted"]
    archive_hash = accepted.get("archive_sha256")
    if not isinstance(archive_hash, str) or not _HEX64.fullmatch(archive_hash):
        raise ValueError("invalid state identity")
    obj = channel / "objects" / archive_hash
    if not _private_directory(obj) or not _private_directory(obj / "package"):
        raise ValueError("unsafe stored object")
    files, modes, _, _, _ = _verify_artifact(obj / "artifact.zip", obj / "manifest.json", accepted)
    # Check every installed byte, including the exact file set, before use.
    _check_package(obj / "package", files, modes)
    return state


def read_test_channel(channel: Path) -> dict[str, Any]:
    try:
        return _read_state(channel)
    except (OSError, ValueError, TypeError, IntakeError, json.JSONDecodeError):
        return _blocked("CHANNEL_UNAVAILABLE_OR_INVALID")


def initialize_test_channel(channel: Path, *, archive: Path, manifest: Path, accepted: Any) -> dict[str, Any]:
    try:
        if not isinstance(channel, Path) or not _private_directory(channel.parent) or channel.exists() or channel.is_symlink():
            return _blocked("CHANNEL_NOT_NEW_OR_PRIVATE")
        files, modes, archive_data, manifest_data, accepted = _verify_artifact(archive, manifest, accepted)
        channel.mkdir(mode=0o700)
        _write_once(channel / ".test-channel", _MARKER)
        (channel / "objects").mkdir(mode=0o700)
        with _lock(channel):
            _stage(channel, files, modes, archive_data, manifest_data, accepted)
            state = {"schema_version": 1, "status": "ACTIVATED_UNVERIFIED", "accepted": accepted}
            _save_state(channel, state)
        return {**_blocked("MCP_OBSERVATION_REQUIRED"), "status": "ACTIVATED_UNVERIFIED"}
    except (OSError, ValueError, TypeError, IntakeError, json.JSONDecodeError):
        return _blocked("INITIALIZATION_FAILED")


def restore_test_channel(channel: Path, *, archive: Path, manifest: Path, accepted: Any,
                         expected_current: str, simulate_interrupt_after_activation: bool = False) -> dict[str, Any]:
    try:
        if not _safe_channel(channel):
            return _blocked("UNSAFE_CHANNEL")
        files, modes, archive_data, manifest_data, accepted = _verify_artifact(archive, manifest, accepted)
        with _lock(channel):
            before = _read_state(channel)
            if not isinstance(expected_current, str) or before["accepted"]["archive_sha256"] != expected_current:
                return _blocked("CURRENT_ARTIFACT_MISMATCH")
            if expected_current == accepted["archive_sha256"]:
                return _blocked("ALREADY_CURRENT")
            _stage(channel, files, modes, archive_data, manifest_data, accepted)
            state = {"schema_version": 1, "status": "ACTIVATED_UNVERIFIED", "accepted": accepted,
                     "previous_archive_sha256": before["accepted"]["archive_sha256"],
                     "previous_channel_status": before["status"],
                     "previous_observation": before.get("observation") if before["status"] == "VERIFIED" else None}
            _save_state(channel, state)
        reason = "SIMULATED_INTERRUPTION" if simulate_interrupt_after_activation else "MCP_OBSERVATION_REQUIRED"
        return {**_blocked(reason), "status": "ACTIVATED_UNVERIFIED"}
    except (OSError, ValueError, TypeError, KeyError, IntakeError, json.JSONDecodeError):
        # A write can fail after os.replace. Observe the actual pointer before
        # reporting failure so callers do not assume the previous state remains.
        try:
            current = _read_state(channel)
            if (isinstance(accepted, dict) and current.get("status") == "ACTIVATED_UNVERIFIED"
                    and current.get("accepted") == accepted
                    and current.get("previous_archive_sha256") == expected_current):
                return {**_blocked("PERSISTENCE_UNCERTAIN"), "status": "ACTIVATED_UNVERIFIED"}
        except (OSError, ValueError, TypeError, KeyError, IntakeError):
            pass
        return _blocked("RESTORE_FAILED")


async def _mcp_observe(package: Path, channel: Path, revision: str, stale_revision: str,
                       skill_name: str, stable_skill_name: str) -> dict[str, Any]:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(command=sys.executable, args=[str(ROOT / "runtime/mcp/server.py")], cwd=ROOT,
        env={"PLUGIN_ROOT": str(package), "MPLCONFIGDIR": str(channel / ".mpl-cache"),
             "HOME": str(channel), "PYTHONDONTWRITEBYTECODE": "1"})
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            runtime = await session.call_tool("runtime_info", {})
            target = await session.call_tool("load_skill", {"skill_name": skill_name, "expected_source_revision": revision})
            stable = await session.call_tool("load_skill", {"skill_name": stable_skill_name, "expected_source_revision": revision})
            stale = await session.call_tool("load_skill", {"skill_name": skill_name, "expected_source_revision": stale_revision})
            if runtime.is_error or target.is_error or stable.is_error or not stale.is_error:
                raise ValueError("MCP observation failed")
            def payload(result):
                for block in result.content:
                    if block.type == "text":
                        try:
                            obj = json.loads(block.text)
                        except ValueError:
                            continue
                        if isinstance(obj, dict):
                            return obj
                raise ValueError("missing MCP JSON")
            info, loaded, stable_loaded = payload(runtime), payload(target), payload(stable)
            if (info.get("package_integrity_status") != "verified"
                    or (info.get("lab_release") or {}).get("source_revision") != revision
                    or loaded.get("source_revision") != revision or stable_loaded.get("source_revision") != revision
                    or "SOURCE_REVISION_MISMATCH" not in str(stale.content)):
                raise ValueError("MCP pin check failed")
            stable_text = stable_loaded.get("instructions")
            references = stable_loaded.get("reference_files")
            content_digest = stable_loaded.get("content_sha256")
            if (not isinstance(stable_text, str) or not isinstance(references, list)
                    or not isinstance(content_digest, str) or not _HEX64.fullmatch(content_digest)
                    or any(not isinstance(item, dict) or set(item) != {"path", "content"}
                           or not isinstance(item["path"], str) or not isinstance(item["content"], str)
                           for item in references)
                    or len({item["path"] for item in references}) != len(references)):
                raise ValueError("invalid stable skill observation")
            # Hash the complete returned load surface, including ordered
            # references and the catalog's full skill-content digest. Never
            # persist the instructions or reference contents themselves.
            stable_surface = {"instructions": stable_text, "reference_files": references,
                              "content_sha256": content_digest}
            stable_bytes = json.dumps(stable_surface, sort_keys=True, ensure_ascii=False,
                                      separators=(",", ":")).encode("utf-8")
            return {"stable_skill_sha256": _sha(stable_bytes), "stale_pin_rejected": True,
                    "runtime_attestation": info.get("attestation_status", "unattested")}


def observe_test_channel(channel: Path, *, skill_name: str, stale_revision: str,
                         stable_skill_name: str = "stable") -> dict[str, Any]:
    try:
        if (not _safe_channel(channel) or not isinstance(stale_revision, str) or not _HEX40.fullmatch(stale_revision)
                or not isinstance(skill_name, str) or not isinstance(stable_skill_name, str)
                or not skill_name or not stable_skill_name or skill_name == stable_skill_name):
            return _blocked("OBSERVATION_INPUT_INVALID")
        with _lock(channel):
            state = _read_state(channel)
            accepted = state["accepted"]
            if stale_revision == accepted["source_revision"]:
                return _blocked("STALE_REVISION_EQUALS_CURRENT")
            package = channel / "objects" / accepted["archive_sha256"] / "package"
            observed = asyncio.run(asyncio.wait_for(_mcp_observe(package, channel, accepted["source_revision"], stale_revision, skill_name, stable_skill_name), timeout=45))
            # Confirm bytes and active identity again before publishing observation.
            if _read_state(channel) != state:
                return _blocked("CHANNEL_CHANGED_DURING_OBSERVATION")
            previous = state.get("previous_observation")
            comparable = (isinstance(previous, dict) and previous.get("skill_name") == skill_name
                          and previous.get("stable_skill_name") == stable_skill_name
                          and isinstance(previous.get("stable_skill_sha256"), str)
                          and _HEX64.fullmatch(previous["stable_skill_sha256"]))
            stable_unchanged = (previous["stable_skill_sha256"] == observed["stable_skill_sha256"]) if comparable else None
            observed_at = datetime.now(timezone.utc).isoformat()
            state["status"] = "VERIFIED"
            state["observation"] = {"observed_at": observed_at, "skill_name": skill_name,
                                    "stable_skill_name": stable_skill_name,
                                    "stable_skill_sha256": observed["stable_skill_sha256"]}
            _save_state(channel, state)
            return {"status": "VERIFIED", "channel": "TEST_LOCAL_LAB",
                    "observation_scope": "AD_HOC_REPOSITORY_MCP_HARNESS",
                    "existing_deployment_restored": False,
                    "source_revision": accepted["source_revision"],
                    "archive_sha256": accepted["archive_sha256"], "manifest_sha256": accepted["manifest_sha256"],
                    "acceptance_authority": "CALLER_ATTESTED_ONLY", "release_authorized": False,
                    "observed_at": observed_at, "skill_name": skill_name,
                    "stable_skill_name": stable_skill_name,
                    "stable_skill_unchanged": stable_unchanged,
                    "previous_channel_status": state.get("previous_channel_status", "NOT_APPLICABLE"),
                    "other_channels": {"cloud_next": "UNVERIFIED", "desktop": "UNVERIFIED", "web": "UNVERIFIED", "mobile": "UNVERIFIED"}, **observed}
    except Exception:
        return _blocked("MCP_OBSERVATION_FAILED")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subcommands = parser.add_subparsers(dest="command", required=True)
    for name in ("init", "restore"):
        command = subcommands.add_parser(name)
        command.add_argument("--channel", type=Path, required=True)
        command.add_argument("--archive", type=Path, required=True)
        command.add_argument("--manifest", type=Path, required=True)
        command.add_argument("--accepted", type=Path, required=True,
                             help="Caller-attested JSON: exact source, release, hashes and review reference")
        if name == "restore":
            command.add_argument("--expected-current", required=True, help="Current archive SHA-256")
    observe = subcommands.add_parser("observe")
    observe.add_argument("--channel", type=Path, required=True)
    observe.add_argument("--skill-name", required=True)
    observe.add_argument("--stable-skill-name", required=True)
    observe.add_argument("--stale-revision", required=True)
    status = subcommands.add_parser("status")
    status.add_argument("--channel", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command in {"init", "restore"}:
            record = _unique_json(_regular_bytes(args.accepted, 16384))
            if args.command == "init":
                result = initialize_test_channel(args.channel, archive=args.archive, manifest=args.manifest, accepted=record)
            else:
                result = restore_test_channel(args.channel, archive=args.archive, manifest=args.manifest,
                                              accepted=record, expected_current=args.expected_current)
        elif args.command == "observe":
            result = observe_test_channel(args.channel, skill_name=args.skill_name, stable_skill_name=args.stable_skill_name,
                                          stale_revision=args.stale_revision)
        else:
            result = read_test_channel(args.channel)
    except (OSError, ValueError, TypeError, RecursionError):
        result = _blocked("INPUT_UNAVAILABLE_OR_INVALID")
    print(json.dumps(result, sort_keys=True))
    return 1 if result.get("status") == "BLOCKED" else 0


if __name__ == "__main__":
    sys.exit(main())
