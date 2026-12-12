"""P2b1 审查包：内容、上限、review pending。"""

import json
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
            p1, p2 = self.fake_git()
            with p1, p2:
                result = bundle.build(root)
            text = pathlib.Path(result["bundle"]).read_text(encoding="utf-8")
            self.assertIn("bundle requirement", text)
            self.assertIn("bundle goal", text)
            self.assertIn("diff --git", text)
            self.assertIn("note.txt", text)
            self.assertIn("pytest", text)
            review = json.loads((state.state_dir(root) / "review.json").read_text(encoding="utf-8"))
            self.assertEqual(review["status"], "pending")
            self.assertEqual(review["round"], 1)
            self.assertEqual(review["context_round"], 0)
            self.assertEqual(review["bundle_sha256"], result["bundle_sha256"])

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
            first = review.record(
                root, "NEED_CONTEXT: a.py\nVERDICT: BLOCK\n", session_id="s"
            )
            self.assertEqual(first["status"], "need_context")
            self.assertEqual(first["context_round"], 1)
            with p1, p2:
                bundle.build(root)
            second = review.record(
                root, "NEED_CONTEXT: a.py\nVERDICT: BLOCK\n", session_id="s"
            )
            self.assertEqual(second["status"], "escalated")
            self.assertEqual(second["context_round"], 2)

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
