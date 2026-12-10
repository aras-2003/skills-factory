"""U3 local TEST Lab restore: explicit identities, recovery and channel checks.

No production publisher or external skills are exercised. Fixtures are synthetic.
"""
from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import subprocess
import stat
import sys
import tempfile
import unittest
from unittest import mock
import zipfile


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def payload_digest(files: dict[str, bytes]) -> str:
    digest = hashlib.sha256()
    for path, content in sorted(files.items()):
        name = path.encode()
        digest.update(len(name).to_bytes(4, "big"))
        digest.update(name)
        digest.update(len(content).to_bytes(8, "big"))
        digest.update(content)
    return digest.hexdigest()


def lab_fixture(root: Path, label: str, revision: str, *, stable_reference: str | None = None,
                executable_script: bool = False) -> dict:
    files = {
        "skills/meta/sample/SKILL.md": (
            "---\nname: sample\nmetadata:\n  version: 1.0.0\n  maturity: candidate\n---\n"
            f"Synthetic {label} instructions.\n"
        ).encode(),
        "skills/meta/stable/SKILL.md": (
            "---\nname: stable\nmetadata:\n  version: 1.0.0\n  maturity: candidate\n---\n"
            "Stable fixture instructions.\n"
        ).encode(),
    }
    if stable_reference is not None:
        files["skills/meta/stable/references/guide.md"] = stable_reference.encode()
    if executable_script:
        files["skills/meta/sample/scripts/check.sh"] = b"#!/bin/sh\nexit 0\n"
    manifest = {"channel": "lab", "version": "1.0.0", "release_id": f"fixture-{label}",
                "source_revision": revision, "payload_content_sha256": payload_digest(files)}
    manifest_bytes = (json.dumps(manifest, sort_keys=True) + "\n").encode()
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, content in {**files, "release-manifest.json": manifest_bytes}.items():
            if executable_script and path.endswith("/scripts/check.sh"):
                info = zipfile.ZipInfo(path)
                info.create_system = 3
                info.external_attr = (stat.S_IFREG | 0o755) << 16
                archive.writestr(info, content)
            else:
                archive.writestr(path, content)
    archive_path, manifest_path = root / f"{label}.zip", root / f"{label}.json"
    archive_path.write_bytes(output.getvalue())
    manifest_path.write_bytes(manifest_bytes)
    return {"archive": archive_path, "manifest": manifest_path,
            "accepted": {"source_revision": revision, "release_id": manifest["release_id"],
                         "channel": "lab", "payload_sha256": manifest["payload_content_sha256"],
                         "archive_sha256": sha(output.getvalue()), "manifest_sha256": sha(manifest_bytes),
                         "acceptance_reference": "synthetic-fixture-review"}}


class TestLocalLabRollback(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.channel = self.root / "test-channel"
        self.old = lab_fixture(self.root, "accepted", "a" * 40)
        self.new = lab_fixture(self.root, "candidate", "b" * 40)

    def api(self):
        from scripts.release import u3_test_rollback
        return u3_test_rollback

    def initialize(self):
        return self.api().initialize_test_channel(self.channel, archive=self.new["archive"],
                                                  manifest=self.new["manifest"],
                                                  accepted=self.new["accepted"])

    def restore(self, **kwargs):
        return self.api().restore_test_channel(self.channel, archive=self.old["archive"],
                                               manifest=self.old["manifest"],
                                               accepted=self.old["accepted"],
                                               expected_current=self.new["accepted"]["archive_sha256"],
                                               **kwargs)

    def test_rb01_actual_restore_and_mcp_source_pin_before_after(self):
        api = self.api()
        self.initialize()
        before = api.observe_test_channel(self.channel, skill_name="sample", stale_revision="a" * 40)
        self.assertEqual("VERIFIED", before["status"])
        self.assertEqual("b" * 40, before["source_revision"])
        result = self.restore()
        self.assertEqual("ACTIVATED_UNVERIFIED", result["status"])
        self.assertEqual("CALLER_ATTESTED_ONLY", result["acceptance_authority"])
        self.assertFalse(result["release_authorized"])
        after = api.observe_test_channel(self.channel, skill_name="sample", stale_revision="b" * 40)
        self.assertEqual("VERIFIED", after["status"])
        self.assertEqual("TEST_LOCAL_LAB", after["channel"])
        self.assertEqual("AD_HOC_REPOSITORY_MCP_HARNESS", after["observation_scope"])
        self.assertFalse(after["existing_deployment_restored"])
        self.assertEqual("VERIFIED", after["previous_channel_status"])
        self.assertEqual("a" * 40, after["source_revision"])
        self.assertTrue(after["stale_pin_rejected"])
        self.assertEqual(before["stable_skill_sha256"], after["stable_skill_sha256"])
        self.assertTrue(after["stable_skill_unchanged"])
        self.assertEqual(self.old["accepted"]["archive_sha256"], after["archive_sha256"])
        self.assertEqual(self.old["accepted"]["manifest_sha256"], after["manifest_sha256"])
        self.assertEqual("UNVERIFIED", after["other_channels"]["cloud_next"])

    def test_reference_file_change_is_reported_as_stable_skill_regression(self):
        api = self.api()
        self.old = lab_fixture(self.root, "reference-old", "a" * 40, stable_reference="old reference")
        self.new = lab_fixture(self.root, "reference-new", "b" * 40, stable_reference="new reference")
        self.initialize()
        before = api.observe_test_channel(self.channel, skill_name="sample", stale_revision="a" * 40)
        self.assertEqual("VERIFIED", before["status"])
        self.assertEqual("ACTIVATED_UNVERIFIED", self.restore()["status"])
        after = api.observe_test_channel(self.channel, skill_name="sample", stale_revision="b" * 40)
        self.assertEqual("VERIFIED", after["status"])
        self.assertFalse(after["stable_skill_unchanged"])
        self.assertNotEqual(before["stable_skill_sha256"], after["stable_skill_sha256"])

    def test_executable_mode_is_restored_and_tampering_is_rejected(self):
        api = self.api()
        self.old = lab_fixture(self.root, "executable-old", "a" * 40, executable_script=True)
        self.initialize()
        result = self.restore()
        self.assertEqual("ACTIVATED_UNVERIFIED", result["status"])
        target = self.channel / "objects" / self.old["accepted"]["archive_sha256"] / "package" / "skills/meta/sample/scripts/check.sh"
        self.assertEqual(0o111, stat.S_IMODE(target.stat().st_mode) & 0o111)
        target.chmod(0o600)
        self.assertEqual("BLOCKED", api.read_test_channel(self.channel)["status"])

    def test_rb02_missing_tampered_or_unaccepted_artifact_is_rejected_without_state_change(self):
        api = self.api()
        self.initialize()
        before = api.read_test_channel(self.channel)
        for mutation in ("archive", "manifest", "acceptance", "revision"):
            with self.subTest(mutation=mutation):
                fixture = lab_fixture(self.root, f"bad-{mutation}", "a" * 40)
                if mutation == "archive":
                    fixture["archive"].write_bytes(fixture["archive"].read_bytes() + b"tamper")
                elif mutation == "manifest":
                    fixture["manifest"].unlink()
                elif mutation == "acceptance":
                    fixture["accepted"]["acceptance_reference"] = ""
                else:
                    fixture["accepted"]["source_revision"] = "c" * 40
                result = api.restore_test_channel(self.channel, archive=fixture["archive"],
                                                  manifest=fixture["manifest"], accepted=fixture["accepted"],
                                                  expected_current=self.new["accepted"]["archive_sha256"])
                self.assertEqual("BLOCKED", result["status"])
                self.assertEqual(before, api.read_test_channel(self.channel))

    def test_rb03_interrupted_after_activation_never_claims_verified_and_is_observable(self):
        api = self.api()
        self.initialize()
        result = self.restore(simulate_interrupt_after_activation=True)
        self.assertEqual("ACTIVATED_UNVERIFIED", result["status"])
        self.assertEqual("ACTIVATED_UNVERIFIED", api.read_test_channel(self.channel)["status"])
        after = api.observe_test_channel(self.channel, skill_name="sample", stale_revision="b" * 40)
        self.assertEqual("VERIFIED", after["status"])
        self.assertEqual("a" * 40, after["source_revision"])
        self.assertIsNone(after["stable_skill_unchanged"])

    def test_rb04_unsafe_channel_and_stale_expected_revision_are_blocked(self):
        api = self.api()
        self.initialize()
        before = api.read_test_channel(self.channel)
        result = api.restore_test_channel(self.channel, archive=self.old["archive"], manifest=self.old["manifest"],
                                          accepted=self.old["accepted"], expected_current="0" * 64)
        self.assertEqual("BLOCKED", result["status"])
        self.assertEqual(before, api.read_test_channel(self.channel))
        alias = self.root / "alias"
        alias.symlink_to(self.channel, target_is_directory=True)
        result = api.restore_test_channel(alias, archive=self.old["archive"], manifest=self.old["manifest"],
                                          accepted=self.old["accepted"], expected_current=self.new["accepted"]["archive_sha256"])
        self.assertEqual("BLOCKED", result["status"])
        self.assertEqual(before, api.read_test_channel(self.channel))

    def test_project_payload_digest_and_embedded_manifest(self):
        from scripts.package.build_utils import sha256_tree
        api = self.api()
        files, _, _, manifest_bytes, _ = api._verify_artifact(self.old["archive"], self.old["manifest"], self.old["accepted"])
        directory = self.root / "sha-tree"
        directory.mkdir()
        for path, data in files.items():
            if path == "release-manifest.json":
                continue
            target = directory / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        self.assertEqual(self.old["accepted"]["payload_sha256"], sha256_tree(directory))
        self.assertEqual(self.old["accepted"]["manifest_sha256"], sha(manifest_bytes))

    def test_interruption_before_atomic_activation_preserves_previous_state(self):
        api = self.api()
        self.initialize()
        before = api.read_test_channel(self.channel)
        with mock.patch.object(api, "_save_state", side_effect=OSError("synthetic failure")):
            result = self.restore()
        self.assertEqual("BLOCKED", result["status"])
        self.assertEqual(before, api.read_test_channel(self.channel))

    def test_concurrent_restore_is_refused_without_changing_active_state(self):
        api = self.api()
        self.initialize()
        before = api.read_test_channel(self.channel)
        with api._lock(self.channel):
            result = self.restore()
        self.assertEqual("BLOCKED", result["status"])
        self.assertEqual(before, api.read_test_channel(self.channel))

    def test_write_error_after_atomic_switch_reports_unverified_active_state(self):
        api = self.api()
        self.initialize()
        save = api._save_state
        def persist_then_fail(channel, state):
            save(channel, state)
            raise OSError("synthetic post-switch failure")
        with mock.patch.object(api, "_save_state", side_effect=persist_then_fail):
            result = self.restore()
        self.assertEqual("ACTIVATED_UNVERIFIED", result["status"])
        self.assertEqual("PERSISTENCE_UNCERTAIN", result["reason"])
        state = api.read_test_channel(self.channel)
        self.assertEqual(self.old["accepted"]["archive_sha256"], state["accepted"]["archive_sha256"])
        self.assertEqual("ACTIVATED_UNVERIFIED", state["status"])

    def test_corrupted_previously_staged_package_never_activates(self):
        api = self.api()
        self.initialize()
        self.restore()
        result = api.restore_test_channel(self.channel, archive=self.new["archive"], manifest=self.new["manifest"],
                                          accepted=self.new["accepted"], expected_current=self.old["accepted"]["archive_sha256"])
        self.assertEqual("ACTIVATED_UNVERIFIED", result["status"])
        before = api.read_test_channel(self.channel)
        (self.channel / "objects" / self.old["accepted"]["archive_sha256"] / "package" / "skills/meta/sample/SKILL.md").write_text("tampered")
        result = self.restore()
        self.assertEqual("BLOCKED", result["status"])
        self.assertEqual(before, api.read_test_channel(self.channel))

    def test_archive_path_traversal_is_rejected(self):
        api = self.api()
        self.initialize()
        before = api.read_test_channel(self.channel)
        fixture = lab_fixture(self.root, "traversal", "a" * 40)
        with zipfile.ZipFile(fixture["archive"], "a") as archive:
            archive.writestr("../outside", "not allowed")
        fixture["accepted"]["archive_sha256"] = sha(fixture["archive"].read_bytes())
        result = api.restore_test_channel(self.channel, archive=fixture["archive"], manifest=fixture["manifest"],
                                         accepted=fixture["accepted"], expected_current=self.new["accepted"]["archive_sha256"])
        self.assertEqual("BLOCKED", result["status"])
        self.assertEqual(before, api.read_test_channel(self.channel))
        self.assertFalse((self.root / "outside").exists())

    def test_cli_initialization_restore_and_status(self):
        def run(*arguments):
            return subprocess.run([sys.executable, "-m", "scripts.release.u3_test_rollback", *arguments],
                                  text=True, capture_output=True, check=False)
        new_record, old_record = self.root / "new-record.json", self.root / "old-record.json"
        new_record.write_text(json.dumps(self.new["accepted"]))
        old_record.write_text(json.dumps(self.old["accepted"]))
        common = ["--channel", str(self.channel)]
        initial = run("init", *common, "--archive", str(self.new["archive"]), "--manifest", str(self.new["manifest"]),
                      "--accepted", str(new_record))
        self.assertEqual(0, initial.returncode, initial.stderr)
        restored = run("restore", *common, "--archive", str(self.old["archive"]), "--manifest", str(self.old["manifest"]),
                       "--accepted", str(old_record), "--expected-current", self.new["accepted"]["archive_sha256"])
        self.assertEqual(0, restored.returncode, restored.stderr)
        self.assertEqual("ACTIVATED_UNVERIFIED", json.loads(restored.stdout)["status"])
        result = run("status", *common)
        self.assertEqual(0, result.returncode, result.stderr)
        state = json.loads(result.stdout)
        self.assertEqual(self.old["accepted"]["archive_sha256"], state["accepted"]["archive_sha256"])
        self.assertEqual("ACTIVATED_UNVERIFIED", state["previous_channel_status"])


if __name__ == "__main__":
    unittest.main()
