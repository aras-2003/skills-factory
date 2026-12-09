"""U3 local TEST Lab restore: explicit identities, recovery and channel checks.

No production publisher or external skills are exercised. Fixtures are synthetic.
"""
from __future__ import annotations

import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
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


def lab_fixture(root: Path, label: str, revision: str) -> dict:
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
    manifest = {"channel": "lab", "version": "1.0.0", "release_id": f"fixture-{label}",
                "source_revision": revision, "payload_content_sha256": payload_digest(files)}
    manifest_bytes = (json.dumps(manifest, sort_keys=True) + "\n").encode()
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, content in {**files, "release-manifest.json": manifest_bytes}.items():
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
        after = api.observe_test_channel(self.channel, skill_name="sample", stale_revision="b" * 40)
        self.assertEqual("VERIFIED", after["status"])
        self.assertEqual("a" * 40, after["source_revision"])
        self.assertTrue(after["stale_pin_rejected"])
        self.assertEqual(before["stable_skill_sha256"], after["stable_skill_sha256"])
        self.assertEqual(self.old["accepted"]["archive_sha256"], after["archive_sha256"])
        self.assertEqual(self.old["accepted"]["manifest_sha256"], after["manifest_sha256"])
        self.assertEqual("UNVERIFIED", after["other_channels"]["cloud_next"])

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


if __name__ == "__main__":
    unittest.main()
