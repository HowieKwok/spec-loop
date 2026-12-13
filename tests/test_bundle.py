"""P2b1 审查包：内容、上限、review pending。"""

import hashlib
import json
import os
import pathlib
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugin" / "scripts"))

from spec_loop import bundle, contract, state  # noqa: E402


def draft():
    return {
        "goal": "bundle goal",
        "acceptance": [
            {"id": "A1", "type": "positive", "given": "g", "expect": "e"},
            {"id": "A2", "type": "negative", "given": "g", "expect": "e"},
        ],
        "must_not_break": [],
        "allowed_paths": ["plugin/**"],
        "forbidden_paths": [],
        "test_commands": ["pytest"],
        "test_files": [],
        "test_files_may_change": False,
        "red_required": False,
        "verification_mode": "test",
        "review_required": True,
    }


def setup(root):
    (root / ".git").mkdir()
    (root / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    mode = state.new_mode(root, "change", "s", "abc")
    state.write_mode(root, mode)
    value = contract.validate(draft())
    value.update(
        {
            "schema_version": 1,
            "task_id": mode["task_id"],
            "phase": "red",
            "confirmed_at": time.time(),
            "baseline_head": "abc",
        }
    )
    value["confirmed_hash"] = state.contract_hash(value)
    state.write_contract(root, value)
    state.write_requirement(root, "bundle requirement\n")
    state.store(root).append(
        state.EVIDENCE,
        {
            "id": "e1",
            "kind": "test",
            "test_id": "T",
            "command": "pytest",
            "outcome": "pass",
            "output_summary": "ok",
        },
    )
    (root / "a.py").write_text("hello\n", encoding="utf-8")
    (root / "note.txt").write_text("note\n", encoding="utf-8")
    return mode


class BundleTest(unittest.TestCase):
    def fake_git(self, status=" M a.py\0?? note.txt\0"):
        def run(args, _root):
            if args and args[0] == "diff":
                return "diff --git a/a.py b/a.py\n+hello\n"
            if args and args[0] == "status":
                return status
            raise AssertionError(args)

        return mock.patch.object(bundle.gitread, "run_readonly", run), mock.patch.object(
            bundle.gitread, "head", lambda _root: "abc"
        )

    def test_build_bundle_and_pending_review(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup(root)
            state.store(root).append(
                state.EVIDENCE,
                {
                    "id": "e2",
                    "kind": "edit",
                    "command": "Edit",
                    "outcome": "pass",
                    "diff_sha256": "abc123def4567890",
                    "output_summary": "Edit a.py",
                },
            )
            p1, p2 = self.fake_git()
            with p1, p2:
                result = bundle.build(root)
            text = pathlib.Path(result["bundle"]).read_text(encoding="utf-8")
            self.assertIn("bundle requirement", text)
            self.assertIn("bundle goal", text)
            self.assertIn("diff --git", text)
            self.assertIn("note.txt", text)
            self.assertIn("pytest", text)
            self.assertIn("current_diff_sha256: %s" % result["diff_sha256"], text)
            self.assertIn("fp=abc123def456", text)
            self.assertIn("- `a.py` 修改", text)
            self.assertIn("- `note.txt` 新增", text)
            self.assertNotIn("## 任务树", text)
            review = json.loads((state.state_dir(root) / "review.json").read_text(encoding="utf-8"))
            self.assertEqual(review["status"], "pending")
            self.assertEqual(review["round"], 1)
            self.assertEqual(review["context_round"], 0)
            self.assertEqual(review["bundle_sha256"], result["bundle_sha256"])

    def test_status_label_unknown_keeps_code(self):
        self.assertEqual(bundle.status_label(""), "未知")
        self.assertEqual(bundle.status_label("XY"), "XY")

    def test_status_label_mapping(self):
        cases = {
            " M": "修改",
            "??": "新增",
            "A ": "新增",
            "D ": "删除",
            "R ": "重命名",
            "C ": "复制",
            "T ": "类型变更",
            "UU": "冲突",
            "AA": "冲突",
            "DD": "冲突",
            "AU": "冲突",
            "UA": "冲突",
            "DU": "冲突",
            "UD": "冲突",
        }
        for raw, expected in cases.items():
            with self.subTest(status=raw):
                self.assertEqual(bundle.status_label(raw), expected)

    def test_bundle_rename_label_keeps_old_path(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup(root)
            (root / "new.py").write_text("x\n", encoding="utf-8")
            p1, p2 = self.fake_git(status="R  new.py\0old.py\0")
            with p1, p2:
                result = bundle.build(root)
            text = pathlib.Path(result["bundle"]).read_text(encoding="utf-8")
            self.assertIn("- `new.py` 重命名 <- old.py", text)

    def test_tree_bundle_includes_node_summary(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            mode = setup(root)
            mode["kind"] = "tree"
            state.write_mode(root, mode)
            tree = {
                "schema_version": 1,
                "task_id": mode["task_id"],
                "nodes": [
                    {
                        "id": "n1",
                        "parent": None,
                        "covers": ["A1"],
                        "allowed_paths": ["a.py"],
                        "status": "done",
                        "attempts": 1,
                        "evidence_ids": ["e1"],
                    }
                ],
                "edges": [],
                "dispatch_queue": [
                    {
                        "node_id": "n1",
                        "status": "done",
                        "agent_id": "w1",
                        "claimed_at": 1.0,
                        "finished_at": 2.0,
                    }
                ],
                "batch_baseline": {},
                "revision": 1,
                "updated_at": 1.0,
            }
            state.store(root).write(state.TREE, tree)
            state.store(root).write(
                state.AUDIT,
                {
                    "result": "pass",
                    "tree_sha256": "x",
                    "semantic": {"result": "PASS"},
                },
            )
            p1, p2 = self.fake_git()
            with p1, p2:
                result = bundle.build(root)
            text = pathlib.Path(result["bundle"]).read_text(encoding="utf-8")
            self.assertIn("## 任务树", text)
            self.assertIn("n1", text)
            self.assertIn("A1", text)
            self.assertIn("a.py", text)
            self.assertIn("done", text)
            self.assertIn("semantic=PASS", text)

    def test_tree_summary_escapes_cells_and_marks_stale(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            mode = setup(root)
            mode["kind"] = "tree"
            state.write_mode(root, mode)
            tree = {
                "schema_version": 1,
                "task_id": mode["task_id"],
                "nodes": [
                    {
                        "id": "n|1\nb\\c",
                        "parent": None,
                        "covers": ["A1"],
                        "allowed_paths": ["a.py"],
                        "status": "done",
                        "attempts": 2,
                        "evidence_ids": ["e1"],
                    }
                ],
                "edges": [],
                "dispatch_queue": [],
                "batch_baseline": {},
                "revision": 1,
                "updated_at": 1.0,
            }
            state.store(root).write(state.TREE, tree)
            state.store(root).write(
                state.AUDIT,
                {
                    "result": "pass",
                    "tree_sha256": "semantic-old",
                    "checks_tree_sha256": "checks-old",
                    "semantic": {
                        "result": "PASS",
                        "tree_sha256": "semantic-old",
                        "stale": True,
                    },
                },
            )
            p1, p2 = self.fake_git()
            with p1, p2:
                result = bundle.build(root)
            text = pathlib.Path(result["bundle"]).read_text(encoding="utf-8")
            self.assertIn("n\\|1 b\\\\c", text)
            current = hashlib.sha256(
                state.canonical(tree).encode("utf-8")
            ).hexdigest()
            self.assertIn("checks_tree_sha256=checks-old", text)
            self.assertIn("semantic_tree_sha256=semantic-old", text)
            self.assertIn("current_sha256=%s" % current, text)
            self.assertIn(" stale=True semantic=", text)
            self.assertIn("| 2 | e1 |", text)

    def test_tree_summary_marks_stale_without_hashes(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            mode = setup(root)
            mode["kind"] = "tree"
            state.write_mode(root, mode)
            state.store(root).write(
                state.TREE,
                {
                    "schema_version": 1,
                    "task_id": mode["task_id"],
                    "nodes": [],
                    "edges": [],
                    "dispatch_queue": [],
                    "batch_baseline": {},
                },
            )
            state.store(root).write(state.AUDIT, {"result": "pass"})
            p1, p2 = self.fake_git()
            with p1, p2:
                result = bundle.build(root)
            text = pathlib.Path(result["bundle"]).read_text(encoding="utf-8")
            self.assertIn("stale=True", text)

    def test_tree_summary_stale_when_only_semantic_old(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            mode = setup(root)
            mode["kind"] = "tree"
            state.write_mode(root, mode)
            tree = {
                "schema_version": 1,
                "task_id": mode["task_id"],
                "nodes": [],
                "edges": [],
                "dispatch_queue": [],
                "batch_baseline": {},
            }
            state.store(root).write(state.TREE, tree)
            current = hashlib.sha256(
                state.canonical(tree).encode("utf-8")
            ).hexdigest()
            state.store(root).write(
                state.AUDIT,
                {
                    "result": "pass",
                    "tree_sha256": current,
                    "checks_tree_sha256": current,
                    "semantic": {
                        "result": "PASS",
                        "tree_sha256": "old",
                        "stale": True,
                    },
                },
            )
            p1, p2 = self.fake_git()
            with p1, p2:
                result = bundle.build(root)
            text = pathlib.Path(result["bundle"]).read_text(encoding="utf-8")
            self.assertIn("stale=True", text)

    def test_tree_summary_stale_when_only_checks_old(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            mode = setup(root)
            mode["kind"] = "tree"
            state.write_mode(root, mode)
            tree = {
                "schema_version": 1,
                "task_id": mode["task_id"],
                "nodes": [],
                "edges": [],
                "dispatch_queue": [],
                "batch_baseline": {},
            }
            state.store(root).write(state.TREE, tree)
            current = hashlib.sha256(
                state.canonical(tree).encode("utf-8")
            ).hexdigest()
            state.store(root).write(
                state.AUDIT,
                {
                    "result": "pass",
                    "tree_sha256": current,
                    "checks_tree_sha256": "old",
                    "semantic": {
                        "result": "PASS",
                        "tree_sha256": current,
                        "stale": False,
                    },
                },
            )
            p1, p2 = self.fake_git()
            with p1, p2:
                result = bundle.build(root)
            text = pathlib.Path(result["bundle"]).read_text(encoding="utf-8")
            self.assertIn("stale=True", text)

    def test_tree_without_tree_json_has_no_section(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            mode = setup(root)
            mode["kind"] = "tree"
            state.write_mode(root, mode)
            p1, p2 = self.fake_git()
            with p1, p2:
                result = bundle.build(root)
            text = pathlib.Path(result["bundle"]).read_text(encoding="utf-8")
            self.assertNotIn("## 任务树", text)

    def test_tree_summary_bad_lists_degrade(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            mode = setup(root)
            mode["kind"] = "tree"
            state.write_mode(root, mode)
            state.store(root).write(
                state.TREE,
                {
                    "schema_version": 1,
                    "task_id": mode["task_id"],
                    "nodes": [
                        {
                            "id": "n1",
                            "covers": "A1",
                            "allowed_paths": "a.py",
                            "status": "done",
                            "evidence_ids": "e1",
                        }
                    ],
                    "edges": [],
                    "dispatch_queue": "bad",
                    "batch_baseline": {},
                },
            )
            p1, p2 = self.fake_git()
            with p1, p2:
                result = bundle.build(root)
            text = pathlib.Path(result["bundle"]).read_text(encoding="utf-8")
            self.assertIn("## 任务树", text)
            self.assertIn("n1", text)

    def test_diff_limit_rejects(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup(root)
            p1, p2 = self.fake_git()
            with p1, p2:
                with self.assertRaises(bundle.BundleError):
                    bundle.build(root, max_diff=1)
            self.assertFalse((state.state_dir(root) / "review-bundle.md").exists())

    def test_context_limit_and_content(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup(root)
            (root / "ctx.py").write_text("context\n", encoding="utf-8")
            p1, p2 = self.fake_git()
            with p1, p2:
                result = bundle.build(root, context_paths=["ctx.py"], max_context=1024)
            text = pathlib.Path(result["bundle"]).read_text(encoding="utf-8")
            self.assertIn("context", text)
            with p1, p2:
                with self.assertRaises(bundle.BundleError):
                    bundle.build(root, context_paths=["ctx.py"], max_context=1)

    def test_confirmed_contract_required(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup(root)
            value = state.read_contract(root)
            value["confirmed_at"] = None
            state.write_contract(root, value)
            p1, p2 = self.fake_git()
            with p1, p2:
                with self.assertRaises(bundle.BundleError):
                    bundle.build(root)

    def test_failure_output_over_limit_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup(root)
            state.store(root).append(
                state.EVIDENCE,
                {
                    "id": "fail1",
                    "kind": "test",
                    "test_id": "T",
                    "command": "pytest",
                    "outcome": "fail",
                    "output_summary": "x" * (8 * 1024 + 1),
                },
            )
            p1, p2 = self.fake_git()
            with p1, p2:
                with self.assertRaises(ValueError):
                    bundle.build(root)
            self.assertFalse((state.state_dir(root) / "review-bundle.md").exists())
            self.assertFalse((state.state_dir(root) / "review.json").exists())

    def test_confirmed_hash_is_recomputed(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup(root)
            value = state.read_contract(root)
            value["allowed_paths"] = ["other/**"]
            state.store(root).write(state.CONTRACT, value)
            p1, p2 = self.fake_git()
            with p1, p2:
                with self.assertRaises(bundle.BundleError):
                    bundle.build(root)

    def test_confirmed_hash_mismatch_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup(root)
            value = state.read_contract(root)
            value["allowed_paths"] = ["other/**"]
            state.write_contract(root, value)
            p1, p2 = self.fake_git()
            with p1, p2:
                with self.assertRaises(bundle.BundleError):
                    bundle.build(root)

    def test_review_write_failure_restores_old_bundle(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup(root)
            p1, p2 = self.fake_git()
            with p1, p2:
                bundle.build(root)
            target = state.state_dir(root) / "review-bundle.md"
            old = target.read_bytes()
            review_path = state.state_dir(root) / "review.json"
            old_review = review_path.read_bytes()
            with p1, p2, mock.patch.object(
                state.Store, "write", side_effect=RuntimeError("disk")
            ):
                with self.assertRaises(RuntimeError):
                    bundle.build(root)
            self.assertEqual(target.read_bytes(), old)
            self.assertEqual(review_path.read_bytes(), old_review)

    def test_untracked_limit_is_rejected_before_read(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup(root)
            (root / "big.txt").write_text("x" * (70 * 1024), encoding="utf-8")
            p1, p2 = self.fake_git(status="?? big.txt\0")
            with p1, p2, mock.patch.object(
                bundle, "_read_text", side_effect=AssertionError("must not read")
            ):
                with self.assertRaises(bundle.BundleError):
                    bundle.build(root, max_untracked=1024)
            self.assertFalse((state.state_dir(root) / "review-bundle.md").exists())

    def test_label_escapes_backtick_and_newline(self):
        label = bundle._label("a`b\nc\rd")
        self.assertNotIn("`", label)
        self.assertIn("\\n", label)
        self.assertIn("\\r", label)

    @unittest.skipUnless(hasattr(os, "mkfifo"), "mkfifo not available")
    def test_non_regular_untracked_is_placeholder(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup(root)
            os.mkfifo(root / "pipe")
            p1, p2 = self.fake_git(status="?? pipe\0")
            with p1, p2:
                result = bundle.build(root)
            text = pathlib.Path(result["bundle"]).read_text(encoding="utf-8")
            self.assertIn("<non-regular file>", text)

    def test_changed_entries_called_once(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup(root)
            p1, p2 = self.fake_git()
            original = bundle.fingerprint.changed_entries
            calls = []

            def counted(_root):
                calls.append(1)
                return original(_root)

            with p1, p2, mock.patch.object(bundle.fingerprint, "changed_entries", counted):
                bundle.build(root)
            self.assertEqual(len(calls), 1)

    def test_context_git_symlink_is_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup(root)
            (root / ".git" / "config").write_text("[core]\n", encoding="utf-8")
            try:
                (root / "ctx-git").symlink_to(root / ".git" / "config")
            except OSError:
                self.skipTest("symlink not available")
            p1, p2 = self.fake_git()
            with p1, p2:
                with self.assertRaises(bundle.BundleError):
                    bundle.build(root, context_paths=["ctx-git"])

    def test_fence_injection_is_contained(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup(root)
            (root / "note.txt").write_text("```\n## forged\n", encoding="utf-8")
            p1, p2 = self.fake_git()
            with p1, p2:
                result = bundle.build(root)
            text = pathlib.Path(result["bundle"]).read_text(encoding="utf-8")
            self.assertIn("```` text", text)

    def test_context_state_and_changed_are_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup(root)
            p1, p2 = self.fake_git()
            with p1, p2:
                with self.assertRaises(bundle.BundleError):
                    bundle.build(root, context_paths=[".claude/state/spec-loop/mode.json"])
                with self.assertRaises(bundle.BundleError):
                    bundle.build(root, context_paths=["a.py"])
            outside = root.parent / "spec-loop-context-secret.txt"
            outside.write_text("secret\n", encoding="utf-8")
            try:
                (root / "ctx-link.py").symlink_to(outside)
            except OSError:
                outside.unlink()
                self.skipTest("symlink not available")
            with p1, p2:
                with self.assertRaises(bundle.BundleError):
                    bundle.build(root, context_paths=["ctx-link.py"])
            outside.unlink()

    def test_untracked_symlink_is_not_followed(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup(root)
            outside = root.parent / "spec-loop-secret.txt"
            outside.write_text("TOP-SECRET\n", encoding="utf-8")
            try:
                (root / "link.txt").symlink_to(outside)
            except OSError:
                self.skipTest("symlink not available")
            p1, p2 = self.fake_git(status="?? link.txt\0")
            with p1, p2:
                result = bundle.build(root)
            text = pathlib.Path(result["bundle"]).read_text(encoding="utf-8")
            self.assertNotIn("TOP-SECRET", text)
            self.assertIn("symlink ->", text)
            outside.unlink()

    def test_need_context_sequence_escalates(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup(root)
            from spec_loop import review

            p1, p2 = self.fake_git()
            with p1, p2:
                bundle.build(root)
            pending = state.read_json(root, state.REVIEW)
            first = review.record(
                root,
                "REVIEWED_BUNDLE_SHA256: %s\nNEED_CONTEXT: a.py\nVERDICT: BLOCK\n"
                % pending["bundle_sha256"],
                session_id="s",
            )
            self.assertEqual(first["status"], "need_context")
            self.assertEqual(first["context_round"], 1)
            with p1, p2:
                bundle.build(root)
            pending = state.read_json(root, state.REVIEW)
            second = review.record(
                root,
                "REVIEWED_BUNDLE_SHA256: %s\nNEED_CONTEXT: a.py\nVERDICT: BLOCK\n"
                % pending["bundle_sha256"],
                session_id="s",
            )
            self.assertEqual(second["status"], "escalated")
            self.assertEqual(second["context_round"], 2)

    def test_review_write_failure_rolls_back_bundle(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup(root)
            p1, p2 = self.fake_git()
            with p1, p2, mock.patch.object(
                state.Store, "write", side_effect=RuntimeError("disk")
            ):
                with self.assertRaises(RuntimeError):
                    bundle.build(root)
            self.assertFalse((state.state_dir(root) / "review-bundle.md").exists())
            self.assertFalse((state.state_dir(root) / "review.json").exists())

    def test_round_limit_escalates(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup(root)
            state.store(root).write(
                state.REVIEW,
                {
                    "schema_version": 1,
                    "round": 2,
                    "context_round": 0,
                    "status": "block",
                    "bundle_sha256": "x",
                    "diff_sha256": "y",
                },
            )
            p1, p2 = self.fake_git()
            with p1, p2:
                with self.assertRaises(bundle.BundleError):
                    bundle.build(root)
            review = state.read_json(root, state.REVIEW)
            self.assertEqual(review["status"], "escalated")


if __name__ == "__main__":
    unittest.main()
