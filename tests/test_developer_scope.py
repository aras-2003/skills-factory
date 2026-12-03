"""Read-only Git scope checks for issue #767 developer handoffs."""

import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from scripts.engineering.delegation_handoff import validate_developer_result


ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "scripts" / "engineering" / "developer_scope.py"
SPEC = importlib.util.spec_from_file_location("developer_scope", MODULE_PATH)
developer_scope = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(developer_scope)


class DeveloperScopeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.repo = Path(self.temp.name) / "repo"
        self.repo.mkdir()
        self.git("init", "-q")
        self.git("config", "user.name", "Skills Factory Test")
        self.git("config", "user.email", "skills-factory-test@example.invalid")
        (self.repo / "seed.txt").write_text("seed\n", encoding="utf-8")
        self.git("add", "seed.txt")
        self.git("commit", "-q", "-m", "base")
        self.base = self.git("rev-parse", "HEAD").strip()

    def tearDown(self):
        self.temp.cleanup()

    def git(self, *args, check=True):
        result = subprocess.run(
            ["git", "-C", str(self.repo), *args],
            check=False,
            capture_output=True,
        )
        if check and result.returncode:
            self.fail(result.stderr.decode("utf-8", "replace"))
        return result.stdout.decode("utf-8", "surrogateescape")

    def commit_candidate(self, message="candidate"):
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message)
        return self.git("rev-parse", "HEAD").strip()

    def verify(self, candidate, writable, reported):
        return developer_scope.verify_candidate_scope(
            self.repo,
            base_sha=self.base,
            candidate_sha=candidate,
            writable_paths=writable,
            reported_changed_paths=reported,
        )

    def replace_commit_tree(self, target, tree_revision, *parents):
        tree = self.git("rev-parse", tree_revision + "^{tree}").strip()
        parent_args = [item for parent in parents for item in ("-p", parent)]
        replacement = self.git("commit-tree", tree, *parent_args, "-m", "replacement").strip()
        self.git("replace", target, replacement)
        return replacement

    def test_replace_01_hidden_unauthorized_candidate_change_is_not_accepted(self):
        (self.repo / "outside.txt").write_text("unauthorized\n", encoding="utf-8")
        candidate = self.commit_candidate()
        self.replace_commit_tree(candidate, self.base, self.base)
        self.git("reset", "--mixed", "-q", "HEAD")
        (self.repo / "outside.txt").unlink()
        self.assertEqual("", self.git("status", "--porcelain"))
        self.assertNotEqual("PASS", self.verify(candidate, [], [])["scope_status"])

    def test_replace_02_authorized_diff_uses_original_candidate(self):
        (self.repo / "allowed.txt").write_text("authorized\n", encoding="utf-8")
        candidate = self.commit_candidate()
        self.replace_commit_tree(candidate, self.base, self.base)
        result = self.verify(candidate, ["allowed.txt"], ["allowed.txt"])
        self.assertEqual("PASS", result["scope_status"])
        self.assertEqual(["allowed.txt"], result["actual_changed_paths"])

    def test_replace_03_replaced_base_cannot_hide_diff(self):
        (self.repo / "outside.txt").write_text("unauthorized\n", encoding="utf-8")
        candidate = self.commit_candidate()
        self.replace_commit_tree(self.base, candidate)
        result = self.verify(candidate, [], [])
        self.assertEqual("FAIL", result["scope_status"])
        self.assertIn("outside.txt", result["violations"])

    def test_replace_04_replaced_candidate_cannot_hide_symlink(self):
        os.symlink("seed.txt", self.repo / "link")
        candidate = self.commit_candidate()
        self.replace_commit_tree(candidate, self.base, self.base)
        result = self.verify(candidate, ["link"], ["link"])
        self.assertEqual("FAIL", result["scope_status"])
        self.assertIn("link", result["violations"])

    def test_replace_05_public_validator_rejects_replaced_candidate_pass(self):
        (self.repo / "outside.txt").write_text("unauthorized\n", encoding="utf-8")
        candidate = self.commit_candidate()
        self.replace_commit_tree(candidate, self.base, self.base)
        self.git("reset", "--mixed", "-q", "HEAD")
        (self.repo / "outside.txt").unlink()
        payload = {
            "task_id": "replace-05", "role": "sf-developer-high", "status": "PASS",
            "candidate_sha": candidate, "changed_paths": [],
            "test_case_outcomes": [{"case_id": "REPLACE-05", "status": "PASS"}],
            "command_exit_codes": [{"command": "test", "exit_code": 0}],
            "evidence_refs": ["receipt://replace-05"], "material_findings": [],
            "residual_risks": [], "next_action": "review",
        }
        with self.assertRaisesRegex(ValueError, "without a PASS scope verification"):
            validate_developer_result(
                payload, repo=self.repo, expected_task_id="replace-05",
                expected_role="sf-developer-high", expected_test_case_ids=["REPLACE-05"],
                expected_base_sha=self.base, writable_paths=[], expected_candidate_sha=candidate,
                fixture_policy_by_case={"REPLACE-05": None},
            )

    def test_replace_06_leaves_replace_refs_and_index_unchanged(self):
        candidate = self.commit_candidate("empty")
        self.replace_commit_tree(candidate, self.base, self.base)
        before_refs = self.git("for-each-ref", "--format=%(refname) %(objectname)", "refs/replace")
        before_index = (self.repo / ".git" / "index").read_bytes()
        self.verify(candidate, [], [])
        self.assertEqual(before_refs, self.git("for-each-ref", "--format=%(refname) %(objectname)", "refs/replace"))
        self.assertEqual(before_index, (self.repo / ".git" / "index").read_bytes())

    def test_graft_01_blocks_graft_file_and_override_environment(self):
        graft = self.repo / ".git" / "info" / "grafts"
        graft.write_text("", encoding="utf-8")
        self.assertEqual("BLOCKED", self.verify(self.base, [], [])["scope_status"])

    def test_graft_01_blocks_override_environment(self):
        for name in ("GIT_GRAFT_FILE", "GIT_SHALLOW_FILE", "GIT_REPLACE_REF_BASE"):
            with self.subTest(name=name), patch.dict(os.environ, {name: str(self.repo / "override")}):
                self.assertEqual("BLOCKED", self.verify(self.base, [], [])["scope_status"])

    def test_shallow_history_is_blocked_without_modifying_metadata(self):
        shallow = self.repo / ".git" / "shallow"
        data = (self.base + "\n").encode()
        shallow.write_bytes(data)
        self.assertEqual("BLOCKED", self.verify(self.base, [], [])['scope_status'])
        self.assertEqual(data, shallow.read_bytes())

    def test_fsmonitor_cannot_hide_changes_or_run_hook_during_verification(self):
        marker = Path(self.temp.name) / "hook-ran"
        hook = Path(self.temp.name) / "fsmonitor-hook"
        hook.write_text("#!/bin/sh\nprintf 'ran' > \"" + str(marker) + "\"\nprintf 'token\\0'\n", encoding="utf-8")
        hook.chmod(0o755)
        self.git("config", "core.fsmonitor", str(hook))
        self.git("status", "--porcelain")  # prime the fsmonitor index cache
        self.assertTrue(marker.exists())
        marker.unlink()
        clean = self.verify(self.base, [], [])
        self.assertEqual("PASS", clean["scope_status"])
        self.assertFalse(marker.exists(), "verification must not execute a repository hook")
        (self.repo / "seed.txt").write_text("hidden changed bytes\n", encoding="utf-8")
        result = self.verify(self.base, [], [])
        self.assertEqual("BLOCKED", result["scope_status"])
        self.assertIn("working_tree_dirty", result["violations"])
        self.assertFalse(marker.exists(), "verification must not execute a repository hook")

    def test_linked_worktree_blocks_shared_graft_file(self):
        linked = Path(self.temp.name) / "linked"
        self.git("worktree", "add", "-q", "--detach", str(linked), self.base)
        graft = self.repo / ".git" / "info" / "grafts"
        graft.write_text("", encoding="utf-8")
        result = developer_scope.verify_candidate_scope(
            linked, base_sha=self.base, candidate_sha=self.base,
            writable_paths=[], reported_changed_paths=[])
        self.assertEqual("BLOCKED", result['scope_status'])
        self.assertTrue(graft.exists())

    def test_index_01_and_02_block_flags_that_hide_changed_bytes(self):
        for flag in ("--assume-unchanged", "--skip-worktree"):
            with self.subTest(flag=flag):
                self.git("reset", "--hard", "-q", self.base)
                self.git("update-index", "--no-assume-unchanged", "--no-skip-worktree", "seed.txt")
                self.git("update-index", flag, "seed.txt")
                (self.repo / "seed.txt").write_text("hidden edit\n", encoding="utf-8")
                self.assertEqual("", self.git("status", "--porcelain"))
                before = self.git("ls-files", "-v", "-z", "--cached", "--full-name")
                result = self.verify(self.base, [], [])
                after = self.git("ls-files", "-v", "-z", "--cached", "--full-name")
                self.assertEqual("BLOCKED", result["scope_status"])
                self.assertEqual(before, after)

    def test_index_03_clean_checkout_and_flags_without_edits(self):
        self.assertEqual("PASS", self.verify(self.base, [], [])["scope_status"])
        for flag in ("--assume-unchanged", "--skip-worktree"):
            with self.subTest(flag=flag):
                self.git("update-index", "--no-assume-unchanged", "--no-skip-worktree", "seed.txt")
                self.git("update-index", flag, "seed.txt")
                self.assertEqual("BLOCKED", self.verify(self.base, [], [])["scope_status"])

    def test_index_03_sparse_checkout_blocks_even_without_local_edits(self):
        (self.repo / "excluded").mkdir()
        (self.repo / "excluded" / "file.txt").write_text("data\n", encoding="utf-8")
        candidate = self.commit_candidate("add sparse path")
        self.git("sparse-checkout", "init", "--cone")
        self.git("sparse-checkout", "set", "included")
        self.assertFalse((self.repo / "excluded" / "file.txt").exists())
        self.assertEqual("BLOCKED", self.verify(candidate, ["excluded/"], ["excluded/file.txt"])["scope_status"])

    def test_index_04_special_paths_and_malformed_or_failed_inspection(self):
        odd = "line\nbreak\tfile.txt"
        (self.repo / odd).write_text("odd\n", encoding="utf-8")
        candidate = self.commit_candidate("special name")
        self.assertEqual("PASS", self.verify(candidate, [odd], [odd])["scope_status"])
        self.git("update-index", "--assume-unchanged", "--", odd)
        self.assertEqual("BLOCKED", self.verify(candidate, [odd], [odd])["scope_status"])

    def test_index_04_malformed_or_failed_index_inspection_blocks(self):
        candidate = self.base
        original = developer_scope._git
        for bad in (b"H unterminated", b"? invalid\0", b"H \0"):
            with self.subTest(output=bad):
                def malformed(repo, *args):
                    if "ls-files" in args:
                        return bad
                    return original(repo, *args)
                with patch.object(developer_scope, "_git", side_effect=malformed):
                    self.assertEqual("BLOCKED", self.verify(candidate, [], [])["scope_status"])
        def failed(repo, *args):
            if "ls-files" in args:
                raise developer_scope._GitError("git_command_failed")
            return original(repo, *args)
        with patch.object(developer_scope, "_git", side_effect=failed):
            self.assertEqual("BLOCKED", self.verify(candidate, [], [])["scope_status"])

    def test_index_04_linked_worktree_inspects_its_own_index(self):
        linked = Path(self.temp.name) / "linked"
        self.git("worktree", "add", "-q", "--detach", str(linked), self.base)
        subprocess.run(["git", "-C", str(linked), "update-index", "--skip-worktree", "seed.txt"], check=True)
        (linked / "seed.txt").write_text("hidden linked edit\n", encoding="utf-8")
        result = developer_scope.verify_candidate_scope(
            linked, base_sha=self.base, candidate_sha=self.base,
            writable_paths=[], reported_changed_paths=[],
        )
        self.assertEqual("BLOCKED", result["scope_status"])
        self.assertEqual("PASS", self.verify(self.base, [], [])["scope_status"])

    def test_index_04_git_environment_redirect_blocks_verification(self):
        for name in developer_scope._REDIRECT_ENV:
            with self.subTest(name=name), patch.dict(os.environ, {name: "redirect"}):
                result = self.verify(self.base, [], [])
                self.assertEqual("BLOCKED", result["scope_status"])
                self.assertIn("git_environment_redirect", result["violations"])

    def test_index_05_public_validator_rejects_pass_with_hidden_edit(self):
        self.git("update-index", "--assume-unchanged", "seed.txt")
        (self.repo / "seed.txt").write_text("hidden\n", encoding="utf-8")
        payload = {
            "task_id": "index-05", "role": "sf-developer-high", "status": "PASS",
            "candidate_sha": self.base, "changed_paths": [],
            "test_case_outcomes": [{"case_id": "INDEX-05", "status": "PASS"}],
            "command_exit_codes": [{"command": "test", "exit_code": 0}],
            "evidence_refs": ["receipt://index-05"], "material_findings": [],
            "residual_risks": [], "next_action": "review",
        }
        with self.assertRaisesRegex(ValueError, "without a PASS scope verification"):
            validate_developer_result(
                payload, repo=self.repo, expected_task_id="index-05",
                expected_role="sf-developer-high", expected_test_case_ids=["INDEX-05"],
                expected_base_sha=self.base, writable_paths=[], expected_candidate_sha=self.base,
                fixture_policy_by_case={"INDEX-05": None},
            )

    def test_dev_scope_01_accepts_exact_committed_diff_inside_directory_grant(self):
        (self.repo / "allowed").mkdir()
        (self.repo / "allowed" / "change.txt").write_text("change\n", encoding="utf-8")
        candidate = self.commit_candidate()

        result = self.verify(candidate, ["allowed/"], ["allowed/change.txt"])

        self.assertEqual("PASS", result["scope_status"])
        self.assertEqual(self.base, result["base_sha"])
        self.assertEqual(candidate, result["candidate_sha"])
        self.assertEqual(["allowed/change.txt"], result["actual_changed_paths"])
        self.assertEqual([], result["violations"])

    def test_dev_scope_02_rejects_ungranted_and_prefix_confusable_paths(self):
        (self.repo / "allowed").mkdir()
        (self.repo / "allowed" / "ok.txt").write_text("ok\n", encoding="utf-8")
        (self.repo / "allowed2").mkdir()
        (self.repo / "allowed2" / "outside.txt").write_text("outside\n", encoding="utf-8")
        candidate = self.commit_candidate()

        result = self.verify(candidate, ["allowed/"], ["allowed/ok.txt", "allowed2/outside.txt"])

        self.assertEqual("FAIL", result["scope_status"])
        self.assertEqual(["allowed/ok.txt", "allowed2/outside.txt"], result["actual_changed_paths"])
        self.assertEqual(["allowed2/outside.txt"], result["violations"])

    def test_dev_scope_03_deletions_and_renames_require_both_paths_in_scope(self):
        (self.repo / "private").mkdir()
        (self.repo / "private" / "old.txt").write_text("old\n", encoding="utf-8")
        base = self.commit_candidate("add private source")
        self.base = base
        (self.repo / "allowed").mkdir()
        (self.repo / "private" / "old.txt").rename(self.repo / "allowed" / "moved.txt")
        candidate = self.commit_candidate("move to allowed")

        result = self.verify(candidate, ["allowed/"], ["allowed/moved.txt", "private/old.txt"])

        self.assertEqual("FAIL", result["scope_status"])
        self.assertEqual(["allowed/moved.txt", "private/old.txt"], result["actual_changed_paths"])
        self.assertEqual(["private/old.txt"], result["violations"])

    def test_dev_scope_04_requires_candidate_checkout_to_be_clean_and_exact(self):
        candidate = self.commit_candidate("empty candidate")
        (self.repo / "untracked.txt").write_text("dirty\n", encoding="utf-8")

        result = self.verify(candidate, [], [])

        self.assertEqual("BLOCKED", result["scope_status"])
        self.assertIn("untracked.txt", result["working_tree_paths"])

        (self.repo / "untracked.txt").unlink()
        (self.repo / "staged.txt").write_text("staged\n", encoding="utf-8")
        self.git("add", "staged.txt")
        result = self.verify(candidate, [], [])
        self.assertEqual("BLOCKED", result["scope_status"])
        self.assertIn("staged.txt", result["working_tree_paths"])

        self.git("reset", "--hard", "-q", candidate)
        (self.repo / "seed.txt").write_text("unstaged edit\n", encoding="utf-8")
        result = self.verify(candidate, [], [])
        self.assertEqual("BLOCKED", result["scope_status"])
        self.assertIn("seed.txt", result["working_tree_paths"])

        self.git("reset", "--hard", "-q", candidate)
        self.git("checkout", "-q", "--detach", self.base)
        result = self.verify(candidate, [], [])
        self.assertEqual("BLOCKED", result["scope_status"])
        self.assertIn("HEAD", result["violations"])

    def test_dev_scope_05_rejects_path_traversal_and_ambiguous_grants(self):
        candidate = self.commit_candidate("empty candidate")
        for grant in ("../outside", "/absolute", "allowed/../private", "", "allowed//"):
            with self.subTest(grant=grant):
                with self.assertRaises(ValueError):
                    self.verify(candidate, [grant], [])

    def test_gitmeta_01_rejects_git_metadata_components_lexically(self):
        invalid = (
            ".git", ".git/", ".git/config", "src/.git", "src/.git/",
            "src/.git/config", ".Git/", "src/.GIT/config",
        )
        for path in invalid:
            with self.subTest(path=path):
                with self.assertRaises(ValueError):
                    developer_scope.validate_repo_relative_path(path, directory_allowed=True)

    def test_gitmeta_02_preserves_git_named_source_siblings(self):
        valid = (
            ".github/", ".github/workflows/ci.yml", ".gitignore", ".gitmodules",
            ".gitconfig", ".gitkeep", "src/.gitkeep", "src/.gitfoo/config",
            "src/git/.gitignore",
        )
        for path in valid:
            with self.subTest(path=path):
                self.assertEqual(
                    path,
                    developer_scope.validate_repo_relative_path(path, directory_allowed=True),
                )

    def test_gitmeta_05_rejects_git_metadata_grants_and_reported_paths_before_git_access(self):
        invalid_grants = (".git", ".git/", ".git/config", "nested/.Git/")
        candidate = self.base
        for path in invalid_grants:
            with self.subTest(grant=path):
                with patch.object(developer_scope, "_git") as git:
                    with self.assertRaises(ValueError):
                        self.verify(candidate, [path], [])
                    git.assert_not_called()

        with patch.object(developer_scope, "_git") as git:
            with self.assertRaises(ValueError):
                self.verify(candidate, [], [".git/config"])
            git.assert_not_called()

    def test_gitmeta_06_accepts_git_named_source_paths_in_scope(self):
        (self.repo / ".github" / "workflows").mkdir(parents=True)
        (self.repo / ".github" / "workflows" / "ci.yml").write_text("name: ci\n", encoding="utf-8")
        (self.repo / ".gitignore").write_text("*.tmp\n", encoding="utf-8")
        candidate = self.commit_candidate("add Git-named source paths")

        result = self.verify(candidate, [".github/", ".gitignore"], [".github/workflows/ci.yml", ".gitignore"])

        self.assertEqual("PASS", result["scope_status"])
        self.assertEqual([".github/workflows/ci.yml", ".gitignore"], result["actual_changed_paths"])
        self.assertEqual([], result["violations"])

    def test_dev_scope_06_fails_closed_for_changed_symlink(self):
        outside = Path(self.temp.name) / "outside.txt"
        outside.write_text("outside\n", encoding="utf-8")
        os.symlink(outside, self.repo / "allowed-link")
        candidate = self.commit_candidate("add symlink")

        result = self.verify(candidate, ["allowed-link"], ["allowed-link"])

        self.assertEqual("FAIL", result["scope_status"])
        self.assertIn("allowed-link", result["violations"])

    def test_dev_scope_07_uses_nul_delimited_paths_and_checks_reported_list(self):
        odd_name = "allowed/line\nbreak.txt"
        (self.repo / "allowed").mkdir()
        (self.repo / odd_name).write_text("data\n", encoding="utf-8")
        candidate = self.commit_candidate()

        result = self.verify(candidate, ["allowed/"], [odd_name])

        self.assertEqual("PASS", result["scope_status"])
        self.assertEqual([odd_name], result["actual_changed_paths"])
        mismatch = self.verify(candidate, ["allowed/"], ["allowed/another.txt"])
        self.assertEqual("FAIL", mismatch["scope_status"])
        self.assertIn("reported_changed_paths_mismatch", mismatch["violations"])

    def test_dev_scope_08_rejects_non_descendant_candidate(self):
        root_commit = self.base
        self.git("checkout", "-q", "-b", "expected-base")
        (self.repo / "base-only.txt").write_text("base\n", encoding="utf-8")
        expected_base = self.commit_candidate("expected base child")
        self.base = expected_base
        self.git("checkout", "-q", "-b", "other", root_commit)
        (self.repo / "other.txt").write_text("other\n", encoding="utf-8")
        candidate = self.commit_candidate("unrelated candidate")

        result = self.verify(candidate, [], ["other.txt"])

        self.assertEqual("BLOCKED", result["scope_status"])
        self.assertIn("candidate_not_descendant", result["violations"])

    def test_dev_scope_09_developer_pass_requires_repository_bound_scope(self):
        (self.repo / "allowed").mkdir()
        (self.repo / "allowed" / "change.txt").write_text("change\n", encoding="utf-8")
        candidate = self.commit_candidate()
        payload = {
            "task_id": "dev-1", "role": "sf-developer-high", "status": "PASS",
            "candidate_sha": candidate, "changed_paths": ["allowed/change.txt"],
            "test_case_outcomes": [{"case_id": "DEV-01", "status": "PASS"}],
            "command_exit_codes": [{"command": "python -m unittest", "exit_code": 0}],
            "evidence_refs": ["https://github.com/example/evidence"],
            "material_findings": [], "residual_risks": [], "next_action": "review",
        }

        result = validate_developer_result(
            payload, repo=self.repo, expected_task_id="dev-1",
            expected_role="sf-developer-high", expected_test_case_ids=["DEV-01"],
            expected_base_sha=self.base, writable_paths=["allowed/"],
            expected_candidate_sha=candidate, fixture_policy_by_case={"DEV-01": None},
        )

        self.assertEqual("PASS", result["result"]["status"])
        self.assertEqual("PASS", result["scope_verification"]["scope_status"])

    def test_dev_scope_10_rejects_developer_pass_outside_scope(self):
        (self.repo / "secret.txt").write_text("outside\n", encoding="utf-8")
        candidate = self.commit_candidate()
        payload = {
            "task_id": "dev-1", "role": "sf-developer-high", "status": "PASS",
            "candidate_sha": candidate, "changed_paths": ["secret.txt"],
            "test_case_outcomes": [{"case_id": "DEV-01", "status": "PASS"}],
            "command_exit_codes": [{"command": "python -m unittest", "exit_code": 0}],
            "evidence_refs": ["https://github.com/example/evidence"],
            "material_findings": [], "residual_risks": [], "next_action": "review",
        }

        with self.assertRaisesRegex(ValueError, "without a PASS scope verification"):
            validate_developer_result(
                payload, repo=self.repo, expected_task_id="dev-1",
                expected_role="sf-developer-high", expected_test_case_ids=["DEV-01"],
                expected_base_sha=self.base, writable_paths=["allowed/"],
                expected_candidate_sha=candidate, fixture_policy_by_case={"DEV-01": None},
            )

    def test_dev_scope_11_rejects_developer_pass_when_checkout_is_dirty(self):
        candidate = self.commit_candidate("empty candidate")
        (self.repo / "untracked.txt").write_text("uncommitted\n", encoding="utf-8")
        payload = {
            "task_id": "dev-1", "role": "sf-developer-high", "status": "PASS",
            "candidate_sha": candidate, "changed_paths": [],
            "test_case_outcomes": [{"case_id": "DEV-01", "status": "PASS"}],
            "command_exit_codes": [{"command": "python -m unittest", "exit_code": 0}],
            "evidence_refs": ["https://github.com/example/evidence"],
            "material_findings": [], "residual_risks": [], "next_action": "review",
        }

        with self.assertRaisesRegex(ValueError, "without a PASS scope verification"):
            validate_developer_result(
                payload, repo=self.repo, expected_task_id="dev-1",
                expected_role="sf-developer-high", expected_test_case_ids=["DEV-01"],
                expected_base_sha=self.base, writable_paths=[],
                expected_candidate_sha=candidate, fixture_policy_by_case={"DEV-01": None},
            )


    def test_dev_scope_12_forwards_trusted_fixture_binding_to_handoff_validation(self):
        candidate = self.commit_candidate("empty fixture-bound candidate")
        payload = {
            "task_id": "dev-12", "role": "sf-developer-high", "status": "PASS",
            "candidate_sha": candidate, "changed_paths": [],
            "test_case_outcomes": [{
                "case_id": "DEV-12", "status": "PASS", "fixture_sha256": "d" * 64,
            }],
            "command_exit_codes": [{"command": "python -m unittest DEV-12", "exit_code": 0}],
            "evidence_refs": ["receipt://dev-12"],
            "material_findings": [], "residual_risks": [], "next_action": "review",
        }

        with self.assertRaisesRegex(ValueError, "fixture SHA-256 mismatch"):
            validate_developer_result(
                payload, repo=self.repo, expected_task_id="dev-12",
                expected_role="sf-developer-high", expected_test_case_ids=["DEV-12"],
                expected_base_sha=self.base, writable_paths=[],
                expected_candidate_sha=candidate,
                fixture_policy_by_case={"DEV-12": "c" * 64},
            )

    def test_dev_scope_14_requires_and_forwards_complete_fixture_policy(self):
        candidate = self.commit_candidate("fixture policy")
        payload = {
            "task_id": "dev-14", "role": "sf-developer-high", "status": "PASS",
            "candidate_sha": candidate, "changed_paths": [],
            "test_case_outcomes": [{"case_id": "DEV-14", "status": "PASS", "fixture_sha256": "c" * 64}],
            "command_exit_codes": [{"command": "run DEV-14", "exit_code": 0}],
            "evidence_refs": ["receipt://dev-14"], "material_findings": [],
            "residual_risks": [], "next_action": "review",
        }
        kwargs = dict(repo=self.repo, expected_task_id="dev-14", expected_role="sf-developer-high",
                      expected_test_case_ids=["DEV-14"], expected_base_sha=self.base,
                      writable_paths=[], expected_candidate_sha=candidate)
        with self.assertRaises(TypeError):
            validate_developer_result(payload, **kwargs)
        with self.assertRaises(ValueError):
            validate_developer_result(payload, **kwargs, fixture_policy_by_case={"DEV-14": "d" * 64})
        checked = validate_developer_result(payload, **kwargs, fixture_policy_by_case={"DEV-14": "c" * 64})
        self.assertEqual("PASS", checked["scope_verification"]["scope_status"])

    def test_dev_scope_13_pass_requires_zero_exit_command_evidence(self):
        candidate = self.commit_candidate("empty command-evidence candidate")
        for role in ("sf-developer-high", "sf-developer-medium"):
            with self.subTest(role=role):
                payload = {
                    "task_id": "dev-13", "role": role, "status": "PASS",
                    "candidate_sha": candidate, "changed_paths": [],
                    "test_case_outcomes": [{"case_id": "DEV-13", "status": "PASS"}],
                    "command_exit_codes": [],
                    "evidence_refs": ["receipt://dev-13"],
                    "material_findings": [], "residual_risks": [], "next_action": "review",
                }
                kwargs = dict(
                    repo=self.repo, expected_task_id="dev-13", expected_role=role,
                    expected_test_case_ids=["DEV-13"], expected_base_sha=self.base,
                    writable_paths=[], expected_candidate_sha=candidate,
                    fixture_policy_by_case={"DEV-13": None},
                )

                with self.assertRaisesRegex(ValueError, "Developer PASS requires at least one command exit record"):
                    validate_developer_result(payload, **kwargs)

                payload["command_exit_codes"] = [
                    {"command": "python -m unittest", "exit_code": 0},
                ]
                result = validate_developer_result(payload, **kwargs)
                self.assertEqual("PASS", result["result"]["status"])

                payload["command_exit_codes"][0]["exit_code"] = 1
                with self.assertRaisesRegex(ValueError, "PASS cannot contain a nonzero command exit code"):
                    validate_developer_result(payload, **kwargs)

                payload["status"] = "FAIL"
                payload["test_case_outcomes"][0]["status"] = "FAIL"
                result = validate_developer_result(payload, **kwargs)
                self.assertEqual("FAIL", result["result"]["status"])


if __name__ == "__main__":
    unittest.main()
