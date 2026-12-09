"""Synthetic U2 lineage contract; does not establish real approvals or execution."""
from __future__ import annotations

import copy
import hashlib
import importlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import zipfile

import yaml
from scripts.provenance import catalog
from scripts.security import external_skill_intake as intake
from scripts.security import propose_skill_adaptation as adaptation
from scripts.security.tests import test_propose_skill_adaptation as adaptation_fixtures

REPO = Path(__file__).resolve().parents[3]


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def git(root: Path, *args: str) -> bytes:
    return subprocess.run(["git", "-C", str(root), *args], check=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE).stdout


def record(name, classification, source_bytes, *, upstream=None, components=(), dependencies=()):
    return {"kind": "skill", "name": name, "source": f"skills/demo/{name}/SKILL.md",
            "source_sha256": sha(source_bytes), "classification": classification,
            "upstream": upstream, "components": list(components), "dependencies": list(dependencies),
            "basis_evidence": ["synthetic:owner-review"],
            "local_modifications": {"status": "DOCUMENTED" if classification == "EXTENDED" else "NONE",
                                    "items": ["synthetic local safeguard"] if classification == "EXTENDED" else []},
            "license": {"status": "VERIFIED", "spdx_id": "MIT", "attribution": ["synthetic"]},
            "update_policy": "PINNED_MANUAL", "verification": {"state": "VERIFIED", "reviewed_at": "2026-12-01", "owner": "synthetic"}}


class U2LineageTests(unittest.TestCase):
    """Use actual Git commits, file bytes, ZIP modes and existing intake/adaptation."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.upstream = self.root / "upstream"
        self.upstream.mkdir()
        git(self.upstream, "init", "-q")
        files = {"SKILL.md": adaptation_fixtures.SKILL,
                 "references/guide.md": b"Synthetic reference.", "references/LICENSE": b"MIT License\n"}
        for path, data in files.items():
            target = self.upstream / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        git(self.upstream, "add", ".")
        git(self.upstream, "-c", "user.name=Synthetic", "-c", "user.email=synthetic@example.invalid", "commit", "-qm", "upstream")
        upstream_sha = git(self.upstream, "rev-parse", "HEAD").decode().strip()
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as z:
            for name in sorted(files):
                entry = zipfile.ZipInfo(name)
                entry.create_system = 3
                entry.external_attr = 0o100644 << 16
                entry.filename = "example-org-example-skills-upstream/" + name
                z.writestr(entry, git(self.upstream, "show", f"{upstream_sha}:{name}"))
        archive_bytes = archive.getvalue()
        source = {"type": "github_repository", "repository": "example-org/example-skills", "commit": upstream_sha,
                  "subdir": None, "source_url": f"https://github.com/example-org/example-skills/tree/{upstream_sha}",
                  "source_digest": sha(archive_bytes), "author": {"state": "UNKNOWN", "name": None, "login": None, "commit_sha": None}}
        receipt, _ = intake.build_receipt(source, files, scan_fn=lambda _root, today=None: ([], []))
        review = {"schema_version": 1, "receipt_sha256": intake.receipt_digest(receipt), "inventory_sha256": receipt["inventory_sha256"],
                  "source": {"repository": source["repository"], "commit": upstream_sha}, "reviewer": "synthetic",
                  "reviewed_at": "2026-12-01T10:00:00Z", "rationale": "Synthetic review fixture",
                  "license_decision": "APPROVED", "security_decision": "APPROVED",
                  "license_evidence_reference": "synthetic:license", "security_evidence_reference": "synthetic:security"}
        self.assertEqual((True, []), intake.validate_review_authorization(receipt, review))

        # Generate the EXTENDED proposal with the actual intake receipt and bytes,
        # then finalize through the existing adaptation implementation.
        adaptation_root = self.root / "adaptation"
        adaptation_root.mkdir()
        args = adaptation_fixtures.make_inputs(adaptation_root)
        args[0].write_text(json.dumps(receipt), encoding="utf-8")
        (args[1] / "references/LICENSE").write_bytes(files["references/LICENSE"])
        adaptation_review = json.loads(args[3].read_text())
        adaptation_review.update({"receipt_sha256": intake.receipt_digest(receipt),
                                  "inventory_sha256": receipt["inventory_sha256"], "source": source})
        args[3].write_text(json.dumps(adaptation_review), encoding="utf-8")
        adaptation.create_proposal(*args)
        manifest_path = args[-1] / "proposal.json"
        seed = json.loads(manifest_path.read_text())
        package = args[-1] / "demo-skill"
        (package / "SKILL.md").write_bytes(files["SKILL.md"] + b"\n## Added local safeguard\nRequire a reviewer.\n")
        change = {"schema_version": 1, "intake_receipt_sha256": seed["intake_receipt_sha256"],
                  "source_package_sha256": seed["source_package_sha256"], "matcher_report_sha256": seed["matcher_report_sha256"],
                  "reviewer": "synthetic", "reviewed_at": "2026-12-01T11:00:00Z", "rationale": "Synthetic review",
                  "changes": [{"path": "SKILL.md", "rationale": "Synthetic safeguard"}]}
        change_path = self.root / "changes.json"
        change_path.write_text(json.dumps(change), encoding="utf-8")
        adaptation.finalize_proposal(args[-1], change_path)
        proposal = json.loads(manifest_path.read_text())

        self.snapshot = self.root / "snapshot"
        self.snapshot.mkdir()
        git(self.snapshot, "init", "-q")
        schema = self.snapshot / catalog.SCHEMA_PATH
        schema.parent.mkdir(parents=True)
        schema.write_bytes((REPO / catalog.SCHEMA_PATH).read_bytes())
        workflows = self.snapshot / "workflows/runtime-registry.yaml"
        workflows.parent.mkdir(parents=True)
        workflows.write_text("workflows: []\n", encoding="utf-8")
        imported_dir = self.snapshot / "skills/demo/imported"
        extended_dir = self.snapshot / "skills/demo/demo-skill"
        for name, data in files.items():
            dest = imported_dir / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        # The imported and extended records need unique canonical names. Change
        # only the imported fixture upstream identity via its own bytes/receipt.
        imported_skill = files["SKILL.md"].replace(b"name: demo-skill", b"name: imported")
        (imported_dir / "SKILL.md").write_bytes(imported_skill)
        for path in package.rglob("*"):
            if path.is_file():
                dest = extended_dir / path.relative_to(package)
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(path.read_bytes())
        own_data = b"---\nname: own\ndescription: Synthetic own skill.\n---\n# Own\n"
        composed_data = b"---\nname: composed\ndescription: Synthetic composed skill.\n---\n# Composed\n"
        for name, data in (("own", own_data), ("composed", composed_data)):
            path = self.snapshot / f"skills/demo/{name}/SKILL.md"
            path.parent.mkdir(parents=True)
            path.write_bytes(data)

        # Imported uses its own actual upstream commit and archive, rather than
        # pretending the adapted bytes match its upstream.
        (self.upstream / "SKILL.md").write_bytes(imported_skill)
        git(self.upstream, "add", "SKILL.md")
        git(self.upstream, "-c", "user.name=Synthetic", "-c", "user.email=synthetic@example.invalid", "commit", "-qm", "imported")
        imported_sha = git(self.upstream, "rev-parse", "HEAD").decode().strip()
        imported_archive = io.BytesIO()
        with zipfile.ZipFile(imported_archive, "w") as z:
            for name in sorted(files):
                entry = zipfile.ZipInfo(name); entry.create_system = 3; entry.external_attr = 0o100644 << 16
                entry.filename = "example-org-example-skills-imported/" + name
                z.writestr(entry, git(self.upstream, "show", f"{imported_sha}:{name}"))
        imported_source = dict(source, commit=imported_sha,
                               source_url=f"https://github.com/example-org/example-skills/tree/{imported_sha}",
                               source_digest=sha(imported_archive.getvalue()))
        imported_files = dict(files, **{"SKILL.md": imported_skill})
        imported_receipt, _ = intake.build_receipt(imported_source, imported_files, scan_fn=lambda _root, today=None: ([], []))
        imported_review = dict(review, receipt_sha256=intake.receipt_digest(imported_receipt),
                               inventory_sha256=imported_receipt["inventory_sha256"],
                               source={"repository": source["repository"], "commit": imported_sha})
        def upstream(src, rec):
            return {"provider": "github", "url": "https://github.com/example-org/example-skills", "path": ".",
                    "version": None, "commit": src["commit"], "content_sha256": rec["inventory_sha256"], "attribution": ["synthetic"]}
        rows = [record("own", "OWN", own_data),
                record("imported", "IMPORTED", imported_skill, upstream=upstream(imported_source, imported_receipt)),
                record("demo-skill", "EXTENDED", (package / "SKILL.md").read_bytes(), upstream=upstream(source, receipt)),
                record("composed", "COMPOSED", composed_data,
                       components=("skills/demo/own/SKILL.md", "skills/demo/imported/SKILL.md"),
                       dependencies=("skills/demo/demo-skill/SKILL.md",))]
        registry = {"schema_version": 1, "records": rows}
        registry_path = self.snapshot / catalog.REGISTRY_PATH
        registry_path.parent.mkdir(parents=True)
        registry_path.write_text(yaml.safe_dump(registry, sort_keys=True), encoding="utf-8")
        self.assertEqual([], catalog.registry_errors(registry, self.snapshot))
        git(self.snapshot, "add", ".")
        git(self.snapshot, "-c", "user.name=Synthetic", "-c", "user.email=synthetic@example.invalid", "commit", "-qm", "snapshot")
        self.revision = git(self.snapshot, "rev-parse", "HEAD").decode().strip()
        self.registry_pin = catalog.registry_digest(registry)
        self.evidence = {
            "skills/demo/imported/SKILL.md": {"archive": imported_archive.getvalue(), "receipt": imported_receipt, "review": imported_review},
            "skills/demo/demo-skill/SKILL.md": {"archive": archive_bytes, "receipt": receipt, "review": review,
                                                  "proposal": proposal, "change_record": change},
        }
        self.pins = {key: {name + "_sha256": intake.canonical_digest(value) for name, value in item.items() if name != "archive"}
                     for key, item in self.evidence.items()}

    def verify(self, name, *, evidence=None, pins=None, registry_pin=None):
        lineage = importlib.import_module("scripts.security.u2_lineage")
        return lineage.verify_lineage(self.snapshot, self.revision, f"skills/demo/{name}/SKILL.md",
                                      self.evidence if evidence is None else evidence,
                                      trusted_registry_sha256=self.registry_pin if registry_pin is None else registry_pin,
                                      trusted_evidence_pins=self.pins if pins is None else pins)

    def assert_blocked(self, result, reason):
        self.assertEqual("BLOCKED", result["status"])
        self.assertIn(reason, result["reasons"])
        self.assertEqual("NOT_AUTHORIZED", result["authorization_state"])
        self.assertIsNone(result["source_revision"])
        self.assertIsNone(result["root_source"])
        self.assertIsNone(result["snapshot_inventory_sha256"])

    def test_all_four_classes_accept_fully_bound_synthetic_sources(self):
        for name in ("own", "imported", "demo-skill", "composed"):
            with self.subTest(name=name):
                result = self.verify(name)
                self.assertEqual("READY", result["status"])
                self.assertEqual("NOT_AUTHORIZED", result["authorization_state"])
                self.assertEqual("CALLER_ATTESTED", result["authority"])
        composed = self.verify("composed")
        self.assertEqual({"skills/demo/composed/SKILL.md", "skills/demo/own/SKILL.md", "skills/demo/imported/SKILL.md", "skills/demo/demo-skill/SKILL.md"},
                         set(composed["sources"]))
        root = next(row for row in composed["lineage"] if row["source"] == "skills/demo/composed/SKILL.md")
        self.assertEqual(["skills/demo/own/SKILL.md", "skills/demo/imported/SKILL.md"], root["components"])
        self.assertEqual(["skills/demo/demo-skill/SKILL.md"], root["dependencies"])
        self.assertEqual("NOT_EVALUATED", composed["consumer_impact"])
        self.assertEqual("NOT_RUN", composed["runtime"])

    def test_source_identity_binds_auxiliary_content_and_mode_at_exact_commit(self):
        # Two versions retain identical SKILL.md and lineage but change an
        # auxiliary file; a third changes only that file's executable mode.
        path = self.snapshot / "skills/demo/own/references/guide.md"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"first synthetic guide\n")
        git(self.snapshot, "add", ".")
        git(self.snapshot, "-c", "user.name=Synthetic", "-c", "user.email=synthetic@example.invalid", "commit", "-qm", "guide one")
        first_sha = git(self.snapshot, "rev-parse", "HEAD").decode().strip()
        self.revision = first_sha
        first = self.verify("own")
        self.assertEqual("READY", first["status"])
        self.assertIn("source_revision", first)
        self.assertIn("root_source", first)
        self.assertIn("snapshot_inventory_sha256", first)
        self.assertEqual(first_sha, first["source_revision"])
        self.assertEqual("skills/demo/own/SKILL.md", first["root_source"])
        first_digest = first["snapshot_inventory_sha256"]

        path.write_bytes(b"second synthetic guide\n")
        git(self.snapshot, "add", ".")
        git(self.snapshot, "-c", "user.name=Synthetic", "-c", "user.email=synthetic@example.invalid", "commit", "-qm", "guide two")
        self.revision = git(self.snapshot, "rev-parse", "HEAD").decode().strip()
        second = self.verify("own")
        self.assertEqual("READY", second["status"])
        self.assertEqual(self.revision, second["source_revision"])
        self.assertNotEqual(first_digest, second["snapshot_inventory_sha256"])
        self.assertEqual(first["lineage"], second["lineage"])

        path.chmod(0o755)
        git(self.snapshot, "add", ".")
        git(self.snapshot, "-c", "user.name=Synthetic", "-c", "user.email=synthetic@example.invalid", "commit", "-qm", "guide mode")
        self.revision = git(self.snapshot, "rev-parse", "HEAD").decode().strip()
        third = self.verify("own")
        self.assertEqual("READY", third["status"])
        self.assertEqual(self.revision, third["source_revision"])
        self.assertNotEqual(second["snapshot_inventory_sha256"], third["snapshot_inventory_sha256"])
        self.assertEqual(second["lineage"], third["lineage"])

        # Derive the expected digest directly from the exact committed tree,
        # independently of the implementation's snapshot helper.
        rows = []
        tree = git(self.snapshot, "ls-tree", "-r", "-z", "--full-tree", self.revision,
                   "--", "skills", "workflows", str(catalog.REGISTRY_PATH), str(catalog.SCHEMA_PATH))
        for entry in tree.split(b"\0"):
            if not entry:
                continue
            metadata, path_bytes = entry.split(b"\t", 1)
            mode, kind, object_id = metadata.split()
            self.assertEqual(b"blob", kind)
            rows.append({"path": path_bytes.decode("utf-8"), "mode": int(mode, 8) & 0o777,
                         "sha256": sha(git(self.snapshot, "cat-file", "blob", object_id.decode("ascii")))})
        rows.sort(key=lambda row: row["path"])
        self.assertEqual(intake.canonical_digest(rows), third["snapshot_inventory_sha256"])

    def test_missing_and_substituted_trust_or_external_evidence_block(self):
        self.assert_blocked(self.verify("own", registry_pin="0" * 64), "REGISTRY_PIN_MISMATCH")
        self.assert_blocked(self.verify("imported", evidence={}), "EXTERNAL_EVIDENCE_MISSING")
        changed = copy.deepcopy(self.evidence)
        changed["skills/demo/imported/SKILL.md"]["archive"] += b"tampered"
        self.assert_blocked(self.verify("imported", evidence=changed), "UPSTREAM_ARCHIVE_MISMATCH")
        changed = copy.deepcopy(self.evidence)
        changed["skills/demo/demo-skill/SKILL.md"]["change_record"]["rationale"] = "substituted"
        self.assert_blocked(self.verify("demo-skill", evidence=changed), "EVIDENCE_PIN_MISMATCH")
        changed = copy.deepcopy(self.pins); changed["skills/demo/imported/SKILL.md"]["review_sha256"] = "0" * 64
        self.assert_blocked(self.verify("imported", pins=changed), "EVIDENCE_PIN_MISMATCH")

    def test_imported_accepts_github_zipball_with_single_root_directory(self):
        # GitHub's zipball wraps all entries in one generated root directory.
        # This fixture is wholly synthetic and requires no network access.
        source_path = "skills/demo/imported/SKILL.md"
        evidence = copy.deepcopy(self.evidence)
        pins = copy.deepcopy(self.pins)
        original = evidence[source_path]
        rebuilt = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(original["archive"])) as old, zipfile.ZipFile(rebuilt, "w") as new:
            for entry in old.infolist():
                wrapped = zipfile.ZipInfo("example-org-example-skills-abc123/" + entry.filename.split("/", 1)[1])
                wrapped.create_system = entry.create_system
                wrapped.external_attr = entry.external_attr
                new.writestr(wrapped, old.read(entry))
        archive = rebuilt.getvalue()
        files, modes = intake.inventory_zip_with_modes(archive, strip_github_root=True)
        self.assertTrue(files)
        self.assertEqual(set(files), set(modes))
        source = dict(original["receipt"]["source"], source_digest=sha(archive))
        receipt, _ = intake.build_receipt(source, files, scan_fn=lambda _root, today=None: ([], []))
        review = dict(original["review"], receipt_sha256=intake.receipt_digest(receipt),
                      inventory_sha256=receipt["inventory_sha256"])
        evidence[source_path] = {"archive": archive, "receipt": receipt, "review": review}
        pins[source_path] = {"receipt_sha256": intake.canonical_digest(receipt),
                             "review_sha256": intake.canonical_digest(review)}
        result = self.verify("imported", evidence=evidence, pins=pins)
        self.assertEqual("READY", result["status"], result["reasons"])
        self.assertEqual("NOT_AUTHORIZED", result["authorization_state"])

    def test_imported_zipball_rejects_multiple_roots_and_traversal(self):
        source_path = "skills/demo/imported/SKILL.md"
        for unsafe_path in ("unrelated-root/extra.txt", "example-org-example-skills-imported/../escape.txt"):
            with self.subTest(path=unsafe_path):
                evidence = copy.deepcopy(self.evidence)
                pins = copy.deepcopy(self.pins)
                entry = evidence[source_path]
                rebuilt = io.BytesIO()
                with zipfile.ZipFile(io.BytesIO(entry["archive"])) as old, zipfile.ZipFile(rebuilt, "w") as new:
                    for item in old.infolist():
                        new.writestr(item, old.read(item))
                    new.writestr(unsafe_path, b"synthetic unsafe path")
                entry["archive"] = rebuilt.getvalue()
                entry["receipt"]["source"]["source_digest"] = sha(entry["archive"])
                entry["review"]["receipt_sha256"] = intake.receipt_digest(entry["receipt"])
                pins[source_path]["receipt_sha256"] = intake.canonical_digest(entry["receipt"])
                pins[source_path]["review_sha256"] = intake.canonical_digest(entry["review"])
                self.assert_blocked(self.verify("imported", evidence=evidence, pins=pins), "LINEAGE_EVIDENCE_INVALID")

    def test_explicit_rejection_and_rebound_false_adaptation_block(self):
        evidence = copy.deepcopy(self.evidence); pins = copy.deepcopy(self.pins)
        source = "skills/demo/imported/SKILL.md"
        evidence[source]["review"]["security_decision"] = "REJECTED"
        pins[source]["review_sha256"] = intake.canonical_digest(evidence[source]["review"])
        self.assert_blocked(self.verify("imported", evidence=evidence, pins=pins), "INTAKE_REVIEW_NOT_APPROVED")
        evidence = copy.deepcopy(self.evidence); pins = copy.deepcopy(self.pins)
        source = "skills/demo/demo-skill/SKILL.md"
        evidence[source]["change_record"]["changes"] = []
        pins[source]["change_record_sha256"] = intake.canonical_digest(evidence[source]["change_record"])
        self.assert_blocked(self.verify("demo-skill", evidence=evidence, pins=pins), "ADAPTATION_IDENTITY_MISMATCH")
        evidence = copy.deepcopy(self.evidence); pins = copy.deepcopy(self.pins)
        evidence[source]["proposal"]["package_name"] = "foreign-skill"
        pins[source]["proposal_sha256"] = intake.canonical_digest(evidence[source]["proposal"])
        self.assert_blocked(self.verify("demo-skill", evidence=evidence, pins=pins), "ADAPTATION_IDENTITY_MISMATCH")

    def test_untracked_file_or_executable_bit_drift_blocks_snapshot(self):
        path = self.snapshot / "skills/demo/own/extra.py"
        path.write_text("synthetic\n")
        self.assert_blocked(self.verify("own"), "SOURCE_TREE_MISMATCH")
        path.unlink()
        target = self.snapshot / "skills/demo/own/SKILL.md"
        target.chmod(0o755)
        self.assert_blocked(self.verify("own"), "SOURCE_TREE_MISMATCH")

    def test_mismatched_or_unavailable_revision_blocks(self):
        lineage = importlib.import_module("scripts.security.u2_lineage")
        result = lineage.verify_lineage(self.snapshot, "0" * 40, "skills/demo/own/SKILL.md", {},
                                        trusted_registry_sha256=self.registry_pin, trusted_evidence_pins={})
        self.assert_blocked(result, "SOURCE_REVISION_MISMATCH")

    def test_cycle_across_component_and_dependency_edges_blocks(self):
        registry_path = self.snapshot / catalog.REGISTRY_PATH
        registry = yaml.safe_load(registry_path.read_text())
        own = next(row for row in registry["records"] if row["name"] == "own")
        own["dependencies"] = ["skills/demo/composed/SKILL.md"]
        registry_path.write_text(yaml.safe_dump(registry, sort_keys=True), encoding="utf-8")
        # Existing catalog validates components-only cycles; this mixed-edge
        # cycle requires the U2 resolver's own graph traversal.
        self.assertEqual([], catalog.registry_errors(registry, self.snapshot))
        git(self.snapshot, "add", ".")
        git(self.snapshot, "-c", "user.name=Synthetic", "-c", "user.email=synthetic@example.invalid", "commit", "-qm", "cycle")
        self.revision = git(self.snapshot, "rev-parse", "HEAD").decode().strip()
        self.registry_pin = catalog.registry_digest(registry)
        self.assert_blocked(self.verify("composed"), "LINEAGE_CYCLE")

    def test_pinned_registry_cannot_misstate_source_name(self):
        registry_path = self.snapshot / catalog.REGISTRY_PATH
        registry = yaml.safe_load(registry_path.read_text())
        own = next(row for row in registry["records"] if row["name"] == "own")
        own["name"] = "wrong-name"
        registry_path.write_text(yaml.safe_dump(registry, sort_keys=True), encoding="utf-8")
        self.assertEqual([], catalog.registry_errors(registry, self.snapshot))
        git(self.snapshot, "add", ".")
        git(self.snapshot, "-c", "user.name=Synthetic", "-c", "user.email=synthetic@example.invalid", "commit", "-qm", "name mismatch")
        self.revision = git(self.snapshot, "rev-parse", "HEAD").decode().strip()
        self.registry_pin = catalog.registry_digest(registry)
        self.assert_blocked(self.verify("own"), "REGISTRY_IDENTITY_MISMATCH")


if __name__ == "__main__":
    unittest.main()
