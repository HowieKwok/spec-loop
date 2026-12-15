"""M3a：static/manual check 证据入口与 review reset。"""

import io
import json
import pathlib
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
TESTS = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "plugin" / "scripts"))
sys.path.insert(0, str(TESTS))

from p2b2_support import draft as contract_draft, setup_task, write_review  # noqa: E402
from p3_support import base_payload, context_text, env as hook_env  # noqa: E402
from spec_loop import bundle, cli, contract as contract_mod, fingerprint, handlers, review, state  # noqa: E402
from spec_loop.paths import state_dir  # noqa: E402

FP = {"diff_sha256": "fp", "git_head": "head1", "files": {}, "entries": []}


def file_bytes(root, name):
    path = state_dir(root) / name
    return path.read_bytes() if path.is_file() else None


class CliToolTestBase(unittest.TestCase):
    def make_root(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = pathlib.Path(temporary.name)
        (root / ".git").mkdir()
        (root / ".git" / "HEAD").write_text(
            "ref: refs/heads/main\n", encoding="utf-8"
        )
        return root

    def patch_fp(self, fp=None):
        self.fp = dict(fp or FP)
        patcher = mock.patch.object(
            fingerprint,
            "code_fingerprint",
            lambda _root, entries=None: dict(self.fp),
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def call(self, root, argv, session="s"):
        out = io.StringIO()
        err = io.StringIO()
        with mock.patch.object(cli.gitread, "toplevel", lambda _cwd: root):
            code = cli.main(
                ["--cwd", str(root)] + argv,
                env={"CLAUDE_CODE_SESSION_ID": session},
                stdout=out,
                stderr=err,
            )
        return code, out.getvalue(), err.getvalue()


class EvidenceRecordTest(CliToolTestBase):
    def setUp(self):
        self.patch_fp()

    def test_record_check_binds_current_fingerprint(self):
        root = self.make_root()
        setup_task(
            root,
            verification_mode="static",
            test_commands=(),
            evidence=[],
        )
        before_contract = file_bytes(root, state.CONTRACT)
        before_review = file_bytes(root, state.REVIEW)
        before_mode = file_bytes(root, state.MODE)
        code, out, err = self.call(
            root,
            [
                "evidence",
                "record",
                "--kind",
                "check",
                "--outcome",
                "pass",
                "--summary",
                "人工核对 X 通过",
            ],
        )
        self.assertEqual(code, 0, err)
        item = json.loads(out)
        self.assertTrue(item["id"].startswith("check-"))
        self.assertEqual(item["kind"], "check")
        self.assertEqual(item["outcome"], "pass")
        self.assertEqual(item["diff_sha256"], "fp")
        self.assertEqual(item["git_head"], "head1")
        self.assertIn("人工核对 X 通过", item["output_summary"])
        self.assertEqual(len(state.read_evidence(root)), 1)
        self.assertEqual(state.read_evidence(root)[0], item)
        self.assertEqual(file_bytes(root, state.CONTRACT), before_contract)
        self.assertEqual(file_bytes(root, state.REVIEW), before_review)
        self.assertEqual(file_bytes(root, state.MODE), before_mode)
        self.assertIsNone(file_bytes(root, state.GATE))

    def test_record_check_rejects_empty_summary(self):
        root = self.make_root()
        setup_task(
            root,
            verification_mode="static",
            test_commands=(),
            evidence=[],
        )
        for summary in ("", "   \t"):
            code, _, err = self.call(
                root,
                [
                    "evidence",
                    "record",
                    "--kind",
                    "check",
                    "--outcome",
                    "pass",
                    "--summary",
                    summary,
                ],
            )
            self.assertEqual(code, 2)
            self.assertIn("summary", err)
        self.assertEqual(state.read_evidence(root), [])

    def test_record_check_rejects_inactive_and_unconfirmed(self):
        root = self.make_root()
        code, _, err = self.call(
            root,
            [
                "evidence",
                "record",
                "--kind",
                "check",
                "--outcome",
                "pass",
                "--summary",
                "x",
            ],
        )
        self.assertEqual(code, 2)
        self.assertIn("not active", err)
        self.assertEqual(state.read_evidence(root), [])

        setup_task(root, verification_mode="static", test_commands=(), evidence=[])
        contract = state.read_contract(root)
        contract["confirmed_at"] = None
        contract["confirmed_hash"] = None
        state.write_contract(root, contract)
        code, _, err = self.call(
            root,
            [
                "evidence",
                "record",
                "--kind",
                "check",
                "--outcome",
                "pass",
                "--summary",
                "x",
            ],
        )
        self.assertEqual(code, 2)
        self.assertIn("not confirmed", err)
        self.assertEqual(state.read_evidence(root), [])

        setup_task(root, verification_mode="static", test_commands=(), evidence=[])
        code, _, err = self.call(
            root,
            [
                "evidence",
                "record",
                "--kind",
                "check",
                "--outcome",
                "pass",
                "--summary",
                "x",
            ],
            session="other",
        )
        self.assertEqual(code, 2)
        self.assertIn("not active", err)
        self.assertEqual(state.read_evidence(root), [])

    def test_record_check_rejects_invalid_kind_and_outcome(self):
        root = self.make_root()
        setup_task(root, verification_mode="static", test_commands=(), evidence=[])
        cases = [
            ["--kind", "test", "--outcome", "pass", "--summary", "x"],
            ["--kind", "check", "--outcome", "bad", "--summary", "x"],
        ]
        for args in cases:
            code, _, err = self.call(root, ["evidence", "record"] + args)
            self.assertEqual(code, 2)
            self.assertTrue(
                "kind" in err or "outcome" in err,
                err,
            )
        self.assertEqual(state.read_evidence(root), [])

    def test_static_gate_acceptance_matrix(self):
        scenarios = [
            (
                "fresh_pass",
                {
                    "kind": "check",
                    "outcome": "pass",
                    "diff_sha256": "fp",
                    "output_summary": "checked",
                },
                True,
            ),
            (
                "empty_summary",
                {
                    "kind": "check",
                    "outcome": "pass",
                    "diff_sha256": "fp",
                    "output_summary": "   ",
                },
                False,
            ),
            (
                "unknown",
                {
                    "kind": "check",
                    "outcome": "unknown",
                    "diff_sha256": "fp",
                    "output_summary": "unsure",
                },
                False,
            ),
            (
                "fail",
                {
                    "kind": "check",
                    "outcome": "fail",
                    "diff_sha256": "fp",
                    "output_summary": "broken",
                },
                False,
            ),
            (
                "stale",
                {
                    "kind": "check",
                    "outcome": "pass",
                    "diff_sha256": "old",
                    "output_summary": "checked",
                },
                False,
            ),
        ]
        for label, evidence, expected_pass in scenarios:
            with self.subTest(label=label):
                root = self.make_root()
                item = {
                    "id": "c1",
                    "test_id": "check",
                    "command": "manual",
                    "timestamp": time.time(),
                }
                item.update(evidence)
                setup_task(
                    root,
                    verification_mode="static",
                    test_commands=(),
                    evidence=[item],
                )
                code, out, err = self.call(root, ["verify", "--json"])
                result = json.loads(out)
                checks = {c["id"]: c for c in result["checks"]}
                if expected_pass:
                    self.assertEqual(code, 0, err)
                    self.assertEqual(checks["tests"]["status"], "pass")
                else:
                    self.assertEqual(code, 1, err)
                    self.assertEqual(checks["tests"]["status"], "fail")
                self.assertIsNone(file_bytes(root, state.GATE))

    def test_record_then_verify_passes_and_stale_refails(self):
        root = self.make_root()
        setup_task(root, verification_mode="manual", test_commands=(), evidence=[])
        code, out, err = self.call(
            root,
            [
                "evidence",
                "record",
                "--kind",
                "check",
                "--outcome",
                "pass",
                "--summary",
                "人工验证通过",
            ],
        )
        self.assertEqual(code, 0, err)
        code, out, err = self.call(root, ["verify", "--json"])
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["result"], "pass")
        self.fp["diff_sha256"] = "changed"
        code, out, err = self.call(root, ["verify", "--json"])
        self.assertEqual(code, 1, err)
        self.assertEqual(json.loads(out)["result"], "fail")

    def test_latest_check_supersedes_earlier_result(self):
        root = self.make_root()
        setup_task(root, verification_mode="manual", test_commands=(), evidence=[])

        def record(outcome, summary):
            code, _, err = self.call(
                root,
                [
                    "evidence",
                    "record",
                    "--kind",
                    "check",
                    "--outcome",
                    outcome,
                    "--summary",
                    summary,
                ],
            )
            self.assertEqual(code, 0, err)

        def tests_check():
            code, out, _ = self.call(root, ["verify", "--json"])
            result = json.loads(out)
            checks = {c["id"]: c for c in result["checks"]}
            return code, checks["tests"]

        record("pass", "first")
        code, check = tests_check()
        self.assertEqual(code, 0)
        self.assertEqual(check["status"], "pass")

        # 同一指纹下后续 fail 不得被更早的 pass 掩盖。
        record("fail", "second")
        code, check = tests_check()
        self.assertEqual(code, 1)
        self.assertEqual(check["status"], "fail")
        self.assertIn("fail", check["detail"])

        record("unknown", "third")
        code, check = tests_check()
        self.assertEqual(code, 1)
        self.assertEqual(check["status"], "fail")
        self.assertIn("unknown", check["detail"])

        record("pass", "fourth")
        code, check = tests_check()
        self.assertEqual(code, 0)
        self.assertEqual(check["status"], "pass")


class ReviewResetTest(CliToolTestBase):
    def setUp(self):
        self.patch_fp()

    def make_task(self, status="escalated", **review_fields):
        root = self.make_root()
        setup_task(root)
        fields = {
            "status": status,
            "round": 2,
            "context_round": 2,
            "verdict": "BLOCK",
            "blockers": 1,
            "error": "boom",
        }
        fields.update(review_fields)
        write_review(root, **fields)
        return root

    def test_reset_escalated_records_actor_time_reason(self):
        root = self.make_task(
            text_path="review-text.md", text_sha256="old-text-sha"
        )
        before_contract = file_bytes(root, state.CONTRACT)
        code, out, err = self.call(
            root,
            ["review", "reset", "--yes", "--reason", "用户确认重新审查"],
        )
        self.assertEqual(code, 0, err)
        value = json.loads(out)
        self.assertEqual(value["status"], "reset")
        self.assertIsNone(value["verdict"])
        self.assertEqual(value["blockers"], 0)
        self.assertEqual(value["need_context"], [])
        self.assertNotIn("error", value)
        self.assertNotIn("text_path", value)
        self.assertNotIn("text_sha256", value)
        self.assertEqual(len(value["resets"]), 1)
        entry = value["resets"][0]
        self.assertEqual(entry["actor"], "s")
        self.assertEqual(entry["reason"], "用户确认重新审查")
        self.assertEqual(entry["previous_status"], "escalated")
        self.assertEqual(
            entry["contract_hash"], state.read_contract(root)["hash"]
        )
        self.assertIsInstance(entry["time"], (int, float))
        self.assertEqual(file_bytes(root, state.CONTRACT), before_contract)

    def test_reset_failed_allowed(self):
        root = self.make_task(status="failed")
        code, out, err = self.call(
            root, ["review", "reset", "--yes", "--reason", "重新审查"]
        )
        self.assertEqual(code, 0, err)
        value = json.loads(out)
        self.assertEqual(value["status"], "reset")
        self.assertEqual(value["round"], 0)
        self.assertEqual(value["context_round"], 0)
        self.assertEqual(value["resets"][0]["previous_status"], "failed")
        self.assertEqual(value["resets"][0]["previous_round"], 2)
        self.assertEqual(value["resets"][0]["previous_context_round"], 2)

    def test_reset_requires_yes_and_reason(self):
        root = self.make_task()
        before = file_bytes(root, state.REVIEW)
        cases = [
            (["review", "reset", "--reason", "x"], "--yes"),
            (["review", "reset", "--yes", "--reason", "   "], "reason"),
            (["review", "reset", "--yes"], "reason"),
        ]
        for argv, needle in cases:
            code, _, err = self.call(root, argv)
            self.assertEqual(code, 2, err)
            self.assertIn(needle, err)
            self.assertEqual(file_bytes(root, state.REVIEW), before)

    def test_reset_rejects_other_statuses_and_mismatched_contract(self):
        for status in ("pending", "pass", "block", "need_context"):
            with self.subTest(status=status):
                root = self.make_task(status=status)
                before = file_bytes(root, state.REVIEW)
                code, _, err = self.call(
                    root,
                    ["review", "reset", "--yes", "--reason", "x"],
                )
                self.assertEqual(code, 2)
                self.assertIn("escalated or failed", err)
                self.assertEqual(file_bytes(root, state.REVIEW), before)
        root = self.make_task(status="failed", contract_hash="other")
        before = file_bytes(root, state.REVIEW)
        code, _, err = self.call(
            root, ["review", "reset", "--yes", "--reason", "x"]
        )
        self.assertEqual(code, 2)
        self.assertIn("contract_hash", err)
        self.assertEqual(file_bytes(root, state.REVIEW), before)

    def test_reset_rejects_inactive_or_unconfirmed(self):
        root = self.make_task()
        before = file_bytes(root, state.REVIEW)
        code, _, err = self.call(
            root,
            ["review", "reset", "--yes", "--reason", "x"],
            session="other",
        )
        self.assertEqual(code, 2)
        self.assertIn("not active", err)
        self.assertEqual(file_bytes(root, state.REVIEW), before)

        root = self.make_task()
        contract = state.read_contract(root)
        contract["confirmed_at"] = None
        contract["confirmed_hash"] = None
        state.write_contract(root, contract)
        before = file_bytes(root, state.REVIEW)
        code, _, err = self.call(
            root, ["review", "reset", "--yes", "--reason", "x"]
        )
        self.assertEqual(code, 2)
        self.assertIn("not confirmed", err)
        self.assertEqual(file_bytes(root, state.REVIEW), before)

    def test_reset_requires_new_bundle_and_keeps_history(self):
        root = self.make_task()
        code, _, err = self.call(
            root, ["review", "reset", "--yes", "--reason", "重新审查"]
        )
        self.assertEqual(code, 0, err)
        # reset 后不能直接落盘旧审查文本。
        with self.assertRaises(review.ReviewError):
            review.record(root, "REVIEWED_BUNDLE_SHA256: x\nVERDICT: PASS", session_id="s")

        # 新 bundle 生成新的 pending 审查并保留 resets 历史。
        state.write_requirement(root, "m3a reset requirement\n")

        def fake_run(args, _root):
            if args and args[0] == "diff":
                return "diff --git a/a.py b/a.py\n+hello\n"
            if args and args[0] == "status":
                return ""
            raise AssertionError(args)

        with mock.patch.object(bundle.gitread, "run_readonly", fake_run), \
                mock.patch.object(bundle.gitread, "head", lambda _root: "head1"):
            result = bundle.build(root)
        new_review = state.read_json(root, state.REVIEW)
        self.assertEqual(new_review["status"], "pending")
        self.assertEqual(new_review["round"], 1)
        self.assertEqual(new_review["context_round"], 0)
        self.assertEqual(len(new_review["resets"]), 1)
        self.assertEqual(new_review["bundle_sha256"], result["bundle_sha256"])

        # 新 bundle 后再 failed，第二次 reset 被每契约 1 次上限拒绝。
        write_review(root, status="failed")
        before = file_bytes(root, state.REVIEW)
        code, _, err = self.call(
            root, ["review", "reset", "--yes", "--reason", "again"]
        )
        self.assertEqual(code, 2)
        self.assertIn("limit", err)
        self.assertEqual(file_bytes(root, state.REVIEW), before)

    def build_with_fake_git(self, root):
        state.write_requirement(root, "m3a contract-change requirement\n")

        def fake_run(args, _root):
            if args and args[0] == "diff":
                return "diff --git a/a.py b/a.py\n+hello\n"
            if args and args[0] == "status":
                return ""
            raise AssertionError(args)

        with mock.patch.object(bundle.gitread, "run_readonly", fake_run), \
                mock.patch.object(bundle.gitread, "head", lambda _root: "head1"):
            return bundle.build(root)

    def test_contract_change_after_escalated_remains_blocked(self):
        root = self.make_task(status="escalated")
        with self.assertRaises(bundle.BundleError):
            self.build_with_fake_git(root)
        contract = contract_draft(allowed=("plugin/**",))
        contract["goal"] = "changed M3a goal"
        contract_mod.init(root, contract)
        contract_mod.confirm(root, yes=True)
        # 改契约哈希不能绕过 escalated 阻断，也不能 reset 旧契约审查。
        with self.assertRaises(bundle.BundleError):
            self.build_with_fake_git(root)
        before = file_bytes(root, state.REVIEW)
        code, _, err = self.call(
            root,
            ["review", "reset", "--yes", "--reason", "用户确认改契约后重开"],
        )
        self.assertEqual(code, 2)
        self.assertIn("contract_hash", err)
        self.assertEqual(file_bytes(root, state.REVIEW), before)

    def test_reset_write_failure_restores_old_review_text(self):
        root = self.make_task()
        state.write_text(root, "review-text.md", "old review text\n")
        before = file_bytes(root, state.REVIEW)
        with mock.patch.object(
            state.Store, "write", side_effect=RuntimeError("disk")
        ):
            with self.assertRaises(RuntimeError):
                review.reset(
                    root,
                    reason="重新审查",
                    yes=True,
                    actor="s",
                    session_id="s",
                )
        self.assertEqual(file_bytes(root, state.REVIEW), before)
        self.assertEqual(
            (state_dir(root) / "review-text.md").read_text(encoding="utf-8"),
            "old review text\n",
        )

    def test_reset_reopens_context_budget(self):
        root = self.make_task()
        code, _, err = self.call(
            root, ["review", "reset", "--yes", "--reason", "重新审查"]
        )
        self.assertEqual(code, 0, err)
        result = self.build_with_fake_git(root)
        value = state.read_json(root, state.REVIEW)
        self.assertEqual(value["round"], 1)
        self.assertEqual(value["context_round"], 0)
        recorded = review.record(
            root,
            "REVIEWED_BUNDLE_SHA256: %s\nNEED_CONTEXT: a.py\nVERDICT: BLOCK\n"
            % result["bundle_sha256"],
            session_id="s",
        )
        self.assertEqual(recorded["status"], "need_context")
        self.assertEqual(recorded["context_round"], 1)

    def test_session_start_tree_reset_prefers_rebuild_bundle(self):
        root = self.make_root()
        setup_task(root, kind="tree")
        write_review(root, status="reset", round=0, context_round=0)
        out = handlers.handle(
            base_payload(root, "SessionStart", source="startup", session="s"),
            hook_env(root),
        )
        text = context_text(out)
        self.assertIn("review=reset", text)
        self.assertIn("bundle build", text)
        self.assertIn("adversarial-reviewer", text)

    def test_reset_removes_old_text_and_new_generation_changes_bundle_sha(self):
        root = self.make_task(status="pass", round=1, context_round=0)
        first = self.build_with_fake_git(root)
        old_sha = first["bundle_sha256"]
        old_text = "REVIEWED_BUNDLE_SHA256: %s\nVERDICT: PASS\n" % old_sha
        state.write_text(root, "review-text.md", old_text)
        write_review(
            root,
            status="failed",
            round=1,
            context_round=0,
            bundle_sha256=old_sha,
            text_path="review-text.md",
            text_sha256="old-hash",
        )
        code, _, err = self.call(
            root, ["review", "reset", "--yes", "--reason", "重新审查"]
        )
        self.assertEqual(code, 0, err)
        self.assertFalse((state_dir(root) / "review-text.md").exists())
        value = state.read_json(root, state.REVIEW)
        self.assertNotIn("text_path", value)
        self.assertNotIn("text_sha256", value)
        # 相同代码与指纹下，reset 代次仍改变 bundle 内容与 sha。
        second = self.build_with_fake_git(root)
        self.assertNotEqual(second["bundle_sha256"], old_sha)
        value = state.read_json(root, state.REVIEW)
        self.assertEqual(value["generation"], 2)
        self.assertEqual(value["status"], "pending")
        with self.assertRaises(review.ReviewError):
            review.record(root, old_text, session_id="s")

        # 再次 escalated 后，每契约 1 次 reset 上限拒绝第二次 reset。
        write_review(
            root,
            status="escalated",
            resets=value["resets"],
        )
        before = file_bytes(root, state.REVIEW)
        code, _, err = self.call(
            root, ["review", "reset", "--yes", "--reason", "again"]
        )
        self.assertEqual(code, 2)
        self.assertIn("limit", err)
        self.assertEqual(file_bytes(root, state.REVIEW), before)

    def test_session_start_guides_rebuild_after_reset(self):
        root = self.make_task()
        code, _, err = self.call(
            root, ["review", "reset", "--yes", "--reason", "重新审查"]
        )
        self.assertEqual(code, 0, err)
        out = handlers.handle(
            base_payload(root, "SessionStart", source="startup", session="s"),
            hook_env(root),
        )
        text = context_text(out)
        self.assertIn("review=reset", text)
        self.assertIn("bundle build", text)
        self.assertIn("adversarial-reviewer", text)


if __name__ == "__main__":
    unittest.main()
