"""P2b1 审查结果解析与落盘。"""

import hashlib
import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugin" / "scripts"))

from spec_loop import review, state  # noqa: E402


def setup_active(root):
    mode = state.new_mode(root, "change", "s", "abc")
    state.write_mode(root, mode)
    state.write_contract(
        root,
        {
            "schema_version": 1,
            "task_id": mode["task_id"],
            "goal": "review",
            "confirmed_at": 1,
            "phase": "red",
        },
    )
    return mode


class ReviewTest(unittest.TestCase):
    def test_parse_pass(self):
        result = review.parse("file:1 | a | b | c | minor\nVERDICT: PASS\n")
        self.assertEqual(result["verdict"], "PASS")
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["blockers"], 0)

    def test_parse_block_with_blocker(self):
        result = review.parse("x:1 | a | b | c | blocker\nVERDICT: BLOCK\n")
        self.assertEqual(result["status"], "block")
        self.assertEqual(result["blockers"], 1)

    def test_parse_need_context(self):
        result = review.parse("NEED_CONTEXT: a.py, b.py\nVERDICT: BLOCK\n")
        self.assertEqual(result["status"], "need_context")
        self.assertEqual(result["need_context"], ["a.py", "b.py"])

    def test_missing_verdict(self):
        with self.assertRaises(review.ReviewError):
            review.parse("no verdict here")

    def test_pass_with_blocker_is_rejected(self):
        with self.assertRaises(review.ReviewError):
            review.parse("x:1 | a | b | c | blocker\nVERDICT: PASS\n")

    def test_record_round_and_context(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_active(root)
            state.store(root).write(
                state.REVIEW,
                {
                    "schema_version": 1,
                    "round": 1,
                    "context_round": 0,
                    "status": "pending",
                    "bundle_sha256": "x",
                    "diff_sha256": "y",
                    "blockers": 0,
                    "need_context": [],
                },
            )
            text = "REVIEWED_BUNDLE_SHA256: x\nVERDICT: PASS\n"
            result = review.record(root, text, session_id="s")
            self.assertEqual(result["status"], "pass")
            self.assertEqual(result["round"], 1)
            self.assertEqual(result["text_path"], "review-text.md")
            self.assertEqual(
                (state.state_dir(root) / "review-text.md").read_text(
                    encoding="utf-8"
                ),
                text,
            )
            self.assertEqual(
                result["text_sha256"],
                hashlib.sha256(text.encode("utf-8")).hexdigest(),
            )

    def test_record_requires_matching_bundle_sha(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_active(root)
            state.store(root).write(
                state.REVIEW,
                {
                    "schema_version": 1,
                    "round": 1,
                    "context_round": 0,
                    "status": "pending",
                    "bundle_sha256": "x",
                    "diff_sha256": "y",
                    "contract_hash": "z",
                },
            )
            with self.assertRaises(review.ReviewError):
                review.record(root, "VERDICT: PASS\n", session_id="s")
            with self.assertRaises(review.ReviewError):
                review.record(
                    root,
                    "REVIEWED_BUNDLE_SHA256: other\nVERDICT: PASS\n",
                    session_id="s",
                )
            result = review.record(
                root,
                "REVIEWED_BUNDLE_SHA256: x\nVERDICT: PASS\n",
                session_id="s",
            )
            self.assertEqual(result["status"], "pass")

    def test_record_requires_pending_review(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_active(root)
            with self.assertRaises(review.ReviewError):
                review.record(root, "VERDICT: PASS\n", session_id="s")
            for status in ("escalated", "pass"):
                state.store(root).write(
                    state.REVIEW,
                    {
                        "schema_version": 1,
                        "round": 1,
                        "context_round": 0,
                        "status": status,
                        "bundle_sha256": "x",
                        "diff_sha256": "y",
                    },
                )
                with self.assertRaises(review.ReviewError):
                    review.record(root, "VERDICT: PASS\n", session_id="s")

    def test_need_context_escalates_after_two(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_active(root)
            state.store(root).write(
                state.REVIEW,
                {
                    "schema_version": 1,
                    "round": 1,
                    "context_round": 1,
                    "status": "pending",
                    "bundle_sha256": "x",
                    "diff_sha256": "y",
                    "blockers": 0,
                    "need_context": [],
                },
            )
            result = review.record(
                root,
                "REVIEWED_BUNDLE_SHA256: x\nNEED_CONTEXT: a.py\nVERDICT: BLOCK\n",
                session_id="s",
            )
            self.assertEqual(result["status"], "escalated")
            self.assertEqual(result["context_round"], 2)


if __name__ == "__main__":
    unittest.main()
