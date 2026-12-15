"""P1 边界小修：证据类型隔离、失败编辑、ownership 非普通文件与 review reset 可观测性。"""

import os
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

from p2b2_support import append_evidence, setup_task, write_review  # noqa: E402
from p3_support import (  # noqa: E402
    base_payload,
    deny_reason,
    env as hook_env,
    frozen,
    is_deny,
)
from spec_loop import (  # noqa: E402
    gate as gate_mod,
    handlers,
    report as report_mod,
    review,
    runtime,
    state,
    tree as tree_mod,
)
from spec_loop.paths import state_dir  # noqa: E402


def run_gate(root, fp):
    with mock.patch.object(
        gate_mod.fingerprint, "code_fingerprint", lambda _root: dict(fp)
    ):
        return gate_mod.run(root, session_id="s")


def checks(result):
    return {item["id"]: item for item in result["checks"]}


def build_report(root, fp):
    with mock.patch.object(
        report_mod.fingerprint, "code_fingerprint", lambda _root: dict(fp)
    ):
        return report_mod.build(root)


class EvidenceKindIsolationTest(unittest.TestCase):
    def test_check_evidence_not_used_as_test_evidence(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            _, _, fp = setup_task(
                root,
                test_commands=("manual",),
                verification_mode="test",
                evidence=[],
            )
            state.store(root).append(
                state.EVIDENCE,
                {
                    "id": "c-pass",
                    "kind": "check",
                    "test_id": "check",
                    "command": "manual",
                    "outcome": "pass",
                    "diff_sha256": "fp",
                    "git_head": "head1",
                    "output_summary": "manual check passed",
                    "timestamp": 1,
                },
            )
            result = run_gate(root, fp)
            tests_check = checks(result)["tests"]
            self.assertEqual(tests_check["status"], "fail", result)
            self.assertIn("manual: missing", tests_check["detail"])

            report_result = build_report(root, fp)
            self.assertTrue(report_result["gate_stale"])
            text = pathlib.Path(report_result["path"]).read_text(encoding="utf-8")
            self.assertIn("manual: 缺失", text)
            self.assertNotIn("c-pass", text)

            # 补当前指纹的 test 证据后通过；后续 check 失败不覆盖 test 结果。
            append_evidence(
                root,
                id="t-pass",
                kind="test",
                test_id="manual",
                command="manual",
                outcome="pass",
                diff_sha256="fp",
            )
            result = run_gate(root, fp)
            self.assertEqual(checks(result)["tests"]["status"], "pass", result)
            append_evidence(
                root,
                id="c-fail",
                kind="check",
                test_id="check",
                command="manual",
                outcome="fail",
                diff_sha256="fp",
            )
            result = run_gate(root, fp)
            self.assertEqual(checks(result)["tests"]["status"], "pass", result)
            report_result = build_report(root, fp)
            self.assertFalse(report_result["gate_stale"])
            text = pathlib.Path(report_result["path"]).read_text(encoding="utf-8")
            self.assertIn("t-pass: manual (pass)", text)
            self.assertNotIn("manual: 缺失", text)


class FailedEditOwnershipTest(unittest.TestCase):
    def make_root(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = pathlib.Path(temporary.name)
        _, _, fp = setup_task(root, allowed=("plugin/**", "a.py"))
        return root, fp

    def edit_payload(self, root, tool, event, fp):
        return base_payload(
            root,
            event,
            session="s",
            tool_name=tool,
            tool_input={"file_path": str(root / "a.py")},
            **frozen(fp),
        )

    def test_failed_edit_skips_evidence_ownership_and_conflict(self):
        root, fp = self.make_root()
        state.store(root).write("ownership.json", {"other": ["a.py"]})
        for tool in ("Write", "Edit"):
            with self.subTest(tool=tool):
                payload = self.edit_payload(
                    root, tool, "PostToolUseFailure", fp
                )
                payload["error"] = "write failed"
                self.assertEqual(handlers.handle(payload, hook_env(root)), {})
        self.assertFalse(
            any(item.get("kind") == "edit" for item in state.read_evidence(root))
        )
        self.assertEqual(
            state.read_json(root, "ownership.json"), {"other": ["a.py"]}
        )
        self.assertFalse((state_dir(root) / "ownership_conflicts.json").exists())

    def test_failed_edit_skips_queue_in_freeze_and_runtime(self):
        root, fp = self.make_root()
        for tool in ("Write", "Edit"):
            with self.subTest(tool=tool):
                payload = self.edit_payload(
                    root, tool, "PostToolUseFailure", fp
                )
                prepared = handlers.freeze(payload, hook_env(root))
                self.assertTrue(prepared.get("_spec_loop_skip_queue"))
                self.assertEqual(runtime.handle(payload, hook_env(root)), {})
        self.assertFalse(
            any(item.get("kind") == "edit" for item in state.read_evidence(root))
        )
        self.assertFalse((state_dir(root) / "ownership.json").exists())
        queue_dir = state_dir(root) / "queue"
        queued = list(queue_dir.glob("*")) if queue_dir.exists() else []
        self.assertEqual(queued, [])

    def test_successful_edit_still_records_evidence_and_ownership(self):
        root, fp = self.make_root()
        payload = self.edit_payload(root, "Write", "PostToolUse", fp)
        self.assertEqual(handlers.handle(payload, hook_env(root)), {})
        items = state.read_evidence(root)
        self.assertEqual(items[-1]["kind"], "edit")
        self.assertEqual(items[-1]["outcome"], "pass")
        ownership = state.read_json(root, "ownership.json")
        self.assertIn("a.py", ownership.get("main", []))


class OwnershipSpecialFileTest(unittest.TestCase):
    def make_worker_root(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = pathlib.Path(temporary.name)
        setup_task(root, kind="tree", allowed=("plugin/**", "a.py"))
        tree_mod.init(
            root,
            {
                "nodes": [
                    {
                        "id": "n1",
                        "parent": None,
                        "covers": ["A1", "A2"],
                        "allowed_paths": ["a.py"],
                        "status": "pending",
                        "evidence_ids": [],
                    }
                ],
                "edges": [],
            },
            session_id="s",
        )
        value = state.read_json(root, state.TREE)
        now = time.time()
        value["dispatch_queue"] = [
            {
                "node_id": "n1",
                "agent_id": "w1",
                "status": "running",
                "claimed_at": now,
                "lease_expires_at": now + 600,
            }
        ]
        for item in value["nodes"]:
            if item.get("id") == "n1":
                item["status"] = "running"
        state.store(root).write(state.TREE, value)
        return root

    def worker_pre(self, root):
        return base_payload(
            root,
            "PreToolUse",
            session="s",
            tool_name="Edit",
            tool_input={"file_path": str(root / "a.py")},
            agent_id="w1",
            agent_type="spec-loop:tree-worker",
        )

    def test_ownership_directory_denies_worker_and_missing_allows(self):
        root = self.make_worker_root()
        ownership_path = pathlib.Path(
            state.store(root).path("ownership.json")
        )
        ownership_path.mkdir()
        out = handlers.handle(self.worker_pre(root), hook_env(root))
        self.assertTrue(is_deny(out), out)
        self.assertIn("ownership", deny_reason(out))
        self.assertIn("不是普通文件", deny_reason(out))
        # main 不受 worker ownership 状态影响。
        main_pre = base_payload(
            root,
            "PreToolUse",
            session="s",
            tool_name="Edit",
            tool_input={"file_path": str(root / "a.py")},
        )
        self.assertEqual(handlers.handle(main_pre, hook_env(root)), {})

        ownership_path.rmdir()
        self.assertEqual(
            handlers.handle(self.worker_pre(root), hook_env(root)), {}
        )

    def test_ownership_dangling_symlink_denies_worker(self):
        root = self.make_worker_root()
        ownership_path = pathlib.Path(
            state.store(root).path("ownership.json")
        )
        try:
            os.symlink(str(root / "missing-target"), str(ownership_path))
        except (OSError, NotImplementedError) as exc:
            self.skipTest("symlink not supported: %s" % exc)
        out = handlers.handle(self.worker_pre(root), hook_env(root))
        self.assertTrue(is_deny(out), out)
        self.assertIn("ownership", deny_reason(out))
        self.assertIn("不是普通文件", deny_reason(out))


class ReviewResetObservabilityTest(unittest.TestCase):
    def make_escalated_root(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = pathlib.Path(temporary.name)
        setup_task(root, review_status="escalated")
        value = state.read_contract(root)
        write_review(
            root,
            status="escalated",
            verdict="BLOCK",
            blockers=1,
            round=2,
            context_round=2,
            task_id=value.get("task_id"),
            contract_hash=value.get("hash"),
        )
        return root

    def reset(self, root):
        return review.reset(
            root,
            reason="重新审查",
            yes=True,
            actor="s",
            session_id="s",
            env=hook_env(root),
        )

    def test_backup_cleanup_failure_logged_and_archived(self):
        root = self.make_escalated_root()
        text_path = state_dir(root) / "review-text.md"
        text_path.write_text("old review text\n", encoding="utf-8")
        revision = int(state.read_json(root, state.REVIEW).get("revision") or 0)
        backup = state_dir(root) / ("review-text.%d.bak" % revision)
        with mock.patch.object(
            pathlib.Path, "unlink", side_effect=OSError("busy")
        ):
            updated = self.reset(root)
        self.assertEqual(updated["status"], "reset")
        self.assertFalse(text_path.exists())
        self.assertTrue(backup.is_file())
        log = (root / "home" / "errors.log").read_text(encoding="utf-8")
        self.assertIn("REVIEW_RESET backup cleanup failed", log)

        archive = state.archive_task(root)
        self.assertTrue((archive / backup.name).is_file())
        self.assertFalse(backup.exists())

    def test_reset_success_removes_backup_without_error_log(self):
        root = self.make_escalated_root()
        text_path = state_dir(root) / "review-text.md"
        text_path.write_text("old review text\n", encoding="utf-8")
        revision = int(state.read_json(root, state.REVIEW).get("revision") or 0)
        backup = state_dir(root) / ("review-text.%d.bak" % revision)
        updated = self.reset(root)
        self.assertEqual(updated["status"], "reset")
        self.assertFalse(text_path.exists())
        self.assertFalse(backup.exists())
        self.assertFalse((root / "home" / "errors.log").exists())

    def test_write_failure_restore_failure_raises_and_logs(self):
        root = self.make_escalated_root()
        text_path = state_dir(root) / "review-text.md"
        text_path.write_text("old review text\n", encoding="utf-8")
        revision = int(state.read_json(root, state.REVIEW).get("revision") or 0)
        backup = state_dir(root) / ("review-text.%d.bak" % revision)
        before = (state_dir(root) / "review.json").read_bytes()
        real_replace = pathlib.Path.replace
        calls = {"count": 0}

        def flaky_replace(self_path, target):
            calls["count"] += 1
            # 第一次是 old_text -> backup，第二次是恢复 backup -> old_text。
            if calls["count"] >= 2:
                raise OSError("restore failed")
            return real_replace(self_path, target)

        with mock.patch.object(
            state.Store, "write", side_effect=RuntimeError("disk")
        ), mock.patch.object(pathlib.Path, "replace", flaky_replace):
            with self.assertRaises(review.ReviewError) as ctx:
                self.reset(root)
        message = str(ctx.exception)
        self.assertIn("disk", message)
        self.assertIn("restore old review text failed", message)
        self.assertIn("restore failed", message)
        self.assertIn(backup.name, message)
        self.assertTrue(backup.is_file())
        self.assertEqual(backup.read_text(encoding="utf-8"), "old review text\n")
        self.assertFalse(text_path.exists())
        self.assertEqual(
            (state_dir(root) / "review.json").read_bytes(), before
        )
        log = (root / "home" / "errors.log").read_text(encoding="utf-8")
        self.assertIn("REVIEW_RESET restore failed", log)


if __name__ == "__main__":
    unittest.main()
