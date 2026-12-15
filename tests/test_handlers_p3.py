"""P3 Hook 处理器：Session/Subagent/Pre/Post/Stop。"""

import hashlib
import json
import os
import pathlib
import re
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugin" / "scripts"))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from p3_support import (  # noqa: E402
    base_payload,
    context_text,
    deny_reason,
    env,
    frozen,
    is_block,
    is_deny,
    make_active,
)
from spec_loop import handlers, review, state, tree as tree_mod  # noqa: E402


def msys_path(path):
    """把 Windows 盘符路径转成 Git Bash 的 /c/... 形式；非盘符原样返回。"""
    text = pathlib.Path(path).as_posix()
    match = re.match(r"^([A-Za-z]):/(.*)$", text)
    if match:
        return "/%s/%s" % (match.group(1).lower(), match.group(2))
    return text


def tree_payload():
    return {
        "nodes": [
            {
                "id": "n1",
                "parent": None,
                "covers": ["A1", "A2"],
                "allowed_paths": ["plugin/**"],
            }
        ],
        "edges": [],
    }


def bind_workers(root, *agent_ids, node_id="n1"):
    """测试用：把多个 agent 绑定到同一 running 节点，验证 ownership 第二道防线。"""
    value = state.read_json(root, state.TREE)
    node = next(item for item in value["nodes"] if item.get("id") == node_id)
    node["status"] = "running"
    queue = value.get("dispatch_queue")
    if not isinstance(queue, list):
        queue = []
        value["dispatch_queue"] = queue
    for agent_id in agent_ids:
        entry = next(
            (
                item
                for item in queue
                if item.get("node_id") == node_id
                and item.get("agent_id") == agent_id
            ),
            None,
        )
        if entry is None:
            entry = {"node_id": node_id, "agent_id": agent_id}
            queue.append(entry)
        entry.update({"status": "running", "claimed_at": time.time()})
        entry.pop("finished_at", None)
    state.store(root).write(state.TREE, value)


class SessionHandlerTest(unittest.TestCase):
    def test_session_start_binds_and_injects(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_active(root)
            mode = state.read_mode(root)
            mode["session_id"] = None
            state.write_mode(root, mode)
            out = handlers.handle(
                base_payload(root, "SessionStart", source="startup", session="s"),
                env(root),
            )
            self.assertIn("spec-loop", context_text(out))
            self.assertEqual(state.read_mode(root)["session_id"], "s")

    def test_session_start_other_session_hints_without_takeover(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_active(root)
            mode = state.read_mode(root)
            mode["session_id"] = "other"
            state.write_mode(root, mode)
            before = state.read_mode(root)
            out = handlers.handle(
                base_payload(root, "SessionStart", source="startup", session="s"),
                env(root),
            )
            self.assertIn("takeover", context_text(out))
            self.assertEqual(state.read_mode(root)["session_id"], "other")
            self.assertEqual(state.read_mode(root)["active"], before["active"])

    def test_session_start_clear_deactivates(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_active(root)
            out = handlers.handle(
                base_payload(root, "SessionStart", source="clear", session="s"),
                env(root),
            )
            self.assertEqual(out, {})
            self.assertFalse(state.read_mode(root)["active"])

    def test_session_start_clear_from_other_session_does_not_deactivate(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_active(root)
            mode = state.read_mode(root)
            mode["session_id"] = "other"
            state.write_mode(root, mode)
            out = handlers.handle(
                base_payload(root, "SessionStart", source="clear", session="s"),
                env(root),
            )
            self.assertEqual(out, {})
            self.assertTrue(state.read_mode(root)["active"])
            self.assertEqual(state.read_mode(root)["session_id"], "other")

    def test_session_start_clear_without_owner_deactivates(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_active(root)
            mode = state.read_mode(root)
            mode["session_id"] = None
            state.write_mode(root, mode)
            out = handlers.handle(
                base_payload(root, "SessionStart", source="clear", session="s"),
                env(root),
            )
            self.assertEqual(out, {})
            self.assertFalse(state.read_mode(root)["active"])

    def test_session_start_expired_without_owner_hints_takeover(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_active(root)
            mode = state.read_mode(root)
            mode["session_id"] = None
            mode["expires_at"] = 1.0
            # 直接写 mode，避免 write_mode 刷新 expires_at。
            state.store(root).write(state.MODE, mode)
            out = handlers.handle(
                base_payload(root, "SessionStart", source="startup", session="s"),
                env(root),
            )
            self.assertIn("takeover", context_text(out))
            after = state.read_mode(root)
            self.assertTrue(after["active"])
            self.assertIsNone(after.get("session_id"))

    def test_session_start_lock_timeout_does_not_bind_owner(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_active(root)
            mode = state.read_mode(root)
            mode["session_id"] = None
            state.write_mode(root, mode)
            before = state.read_mode(root)
            out = handlers.handle(
                base_payload(
                    root,
                    "SessionStart",
                    source="startup",
                    session="s",
                    _spec_loop_lock_timeout=True,
                ),
                env(root),
            )
            text = context_text(out)
            # 锁超时只注入活跃上下文，不能误报为 takeover 提示。
            self.assertIn("spec-loop 活跃", text)
            self.assertNotIn("takeover", text)
            after = state.read_mode(root)
            self.assertIsNone(after.get("session_id"))
            self.assertEqual(after["revision"], before["revision"])
            self.assertEqual(after["updated_at"], before["updated_at"])

    def test_session_start_clear_lock_timeout_keeps_task_active(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_active(root)
            before = state.read_mode(root)
            out = handlers.handle(
                base_payload(
                    root,
                    "SessionStart",
                    source="clear",
                    session="s",
                    _spec_loop_lock_timeout=True,
                ),
                env(root),
            )
            # clear 遇锁超时：不注入上下文、不写状态，任务保持活跃。
            self.assertEqual(out, {})
            after = state.read_mode(root)
            self.assertTrue(after["active"])
            self.assertEqual(after["revision"], before["revision"])
            self.assertEqual(after["updated_at"], before["updated_at"])


class SubagentStartHandlerTest(unittest.TestCase):
    def test_reviewer_context_has_round_bundle_and_sha(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_active(root)
            value = state.read_json(root, state.REVIEW)
            value["status"] = "pending"
            state.store(root).write(state.REVIEW, value)
            out = handlers.handle(
                base_payload(
                    root,
                    "SubagentStart",
                    agent_id="a1",
                    agent_type="spec-loop:adversarial-reviewer",
                ),
                env(root),
            )
            text = context_text(out)
            self.assertIn("review-bundle.md", text)
            self.assertIn(value["bundle_sha256"], text)
            self.assertIn("VERDICT", text)

    def test_worker_claims_node(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_active(root, kind="tree")
            tree_mod.init(root, tree_payload(), session_id="s")
            out = handlers.handle(
                base_payload(
                    root,
                    "SubagentStart",
                    agent_id="w1",
                    agent_type="spec-loop:tree-worker",
                ),
                env(root),
            )
            self.assertIn("n1", context_text(out))
            value = state.read_json(root, state.TREE)
            self.assertEqual(value["nodes"][0]["status"], "running")
            self.assertTrue(
                any(item.get("agent_id") == "w1" for item in value["dispatch_queue"])
            )

    def test_worker_lock_timeout_does_not_inject_workable_node(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_active(root, kind="tree")
            tree_mod.init(root, tree_payload(), session_id="s")
            out = handlers.handle(
                base_payload(
                    root,
                    "SubagentStart",
                    agent_id="w1",
                    agent_type="spec-loop:tree-worker",
                    _spec_loop_lock_timeout=True,
                ),
                env(root),
            )
            text = context_text(out)
            self.assertIn("锁超时", text)
            self.assertIn("未认领", text)
            self.assertIn("不要编辑", text)
            self.assertNotIn("allowed_paths=", text)
            value = state.read_json(root, state.TREE)
            self.assertEqual(value["nodes"][0]["status"], "pending")

    def test_worker_start_reports_dependency_block(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_active(root, kind="tree")
            tree_mod.init(
                root,
                {
                    "nodes": [
                        {
                            "id": "n1",
                            "parent": None,
                            "covers": ["A1", "A2"],
                            "allowed_paths": ["plugin/n1/**"],
                        },
                        {
                            "id": "n2",
                            "parent": None,
                            "covers": ["A1"],
                            "allowed_paths": ["plugin/n2/**"],
                        },
                    ],
                    "edges": [{"from": "n1", "to": "n2"}],
                },
                session_id="s",
            )
            handlers.handle(
                base_payload(
                    root,
                    "SubagentStart",
                    agent_id="w1",
                    agent_type="spec-loop:tree-worker",
                ),
                env(root),
            )
            handlers.handle(
                base_payload(
                    root,
                    "SubagentStop",
                    agent_id="w1",
                    agent_type="spec-loop:tree-worker",
                    last_assistant_message="NODE_STATUS: blocked",
                ),
                env(root),
            )
            out = handlers.handle(
                base_payload(
                    root,
                    "SubagentStart",
                    agent_id="w2",
                    agent_type="spec-loop:tree-worker",
                ),
                env(root),
            )
            self.assertIn("被依赖阻塞", context_text(out))
            self.assertIn("n2", context_text(out))
            self.assertIn("检查 blocked/failed 源节点或升级", context_text(out))

    def test_worker_start_survives_corrupt_edge(self):
        cases = [
            ("non-list", 5),
            ("null", None),
            ("non-object", [None]),
            ("missing-to", [{"from": "n1"}]),
            ("non-string-from", [{"from": 123, "to": "n1"}]),
            ("missing-source", [{"from": "nope", "to": "n1"}]),
            ("missing-target", [{"from": "n1", "to": "nope"}]),
            ("empty-to", [{"from": "n1", "to": ""}]),
            ("empty-from", [{"from": "", "to": "n1"}]),
            ("non-string-to", [{"from": "n1", "to": 123}]),
        ]
        for name, edges in cases:
            with self.subTest(case=name):
                with tempfile.TemporaryDirectory() as d:
                    root = pathlib.Path(d)
                    make_active(root, kind="tree")
                    tree_mod.init(root, tree_payload(), session_id="s")
                    tree = state.read_json(root, state.TREE)
                    tree["edges"] = edges
                    state.store(root).write(state.TREE, tree)
                    out = handlers.handle(
                        base_payload(
                            root,
                            "SubagentStart",
                            agent_id="w1",
                            agent_type="spec-loop:tree-worker",
                        ),
                        env(root),
                    )
                    text = context_text(out)
                    self.assertIn("被依赖阻塞", text)
                    self.assertIn("<invalid edge", text)
                    self.assertIn("树数据损坏", text)

    def test_worker_start_waits_for_running_source(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_active(root, kind="tree")
            tree_mod.init(
                root,
                {
                    "nodes": [
                        {
                            "id": "n1",
                            "parent": None,
                            "covers": ["A1", "A2"],
                            "allowed_paths": ["plugin/n1/**"],
                        },
                        {
                            "id": "n2",
                            "parent": None,
                            "covers": ["A1"],
                            "allowed_paths": ["plugin/n2/**"],
                        },
                    ],
                    "edges": [{"from": "n1", "to": "n2"}],
                },
                session_id="s",
            )
            handlers.handle(
                base_payload(
                    root,
                    "SubagentStart",
                    agent_id="w1",
                    agent_type="spec-loop:tree-worker",
                ),
                env(root),
            )
            out = handlers.handle(
                base_payload(
                    root,
                    "SubagentStart",
                    agent_id="w2",
                    agent_type="spec-loop:tree-worker",
                ),
                env(root),
            )
            self.assertIn("等待源节点完成后重试", context_text(out))

    def test_auditor_context_has_tree_path(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_active(root, kind="tree")
            tree_mod.init(root, tree_payload(), session_id="s")
            out = handlers.handle(
                base_payload(
                    root,
                    "SubagentStart",
                    agent_id="u1",
                    agent_type="spec-loop:tree-auditor",
                ),
                env(root),
            )
            self.assertIn("tree.json", context_text(out))
            self.assertIn("sha=", context_text(out))
            self.assertIn("AUDIT", context_text(out))


class PreToolUseHandlerTest(unittest.TestCase):
    def test_edit_inside_and_outside_scope(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_active(root)
            inside = base_payload(
                root,
                "PreToolUse",
                tool_name="Write",
                tool_input={"file_path": str(root / "plugin" / "a.py")},
            )
            self.assertEqual(handlers.handle(inside, env(root)), {})
            outside = base_payload(
                root,
                "PreToolUse",
                tool_name="Write",
                tool_input={"file_path": str(root / "other.py")},
            )
            out = handlers.handle(outside, env(root))
            self.assertTrue(is_deny(out))
            self.assertIn("other.py", deny_reason(out))
            self.assertIn("plugin/**", deny_reason(out))

    def test_edit_rejects_state_git_and_test_file(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_active(root, test_files=("tests/test_frozen.py",))
            for rel in (
                ".claude/state/spec-loop/contract.json",
                ".git/config",
                "tests/test_frozen.py",
            ):
                payload = base_payload(
                    root,
                    "PreToolUse",
                    tool_name="Write",
                    tool_input={"file_path": str(root / rel)},
                )
                out = handlers.handle(payload, env(root))
                self.assertTrue(is_deny(out), rel)
                self.assertTrue(deny_reason(out))

    def test_edit_requires_confirmed_contract(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_active(root)
            contract = state.read_contract(root)
            contract["confirmed_at"] = None
            state.write_contract(root, contract)
            payload = base_payload(
                root,
                "PreToolUse",
                tool_name="Write",
                tool_input={"file_path": str(root / "plugin" / "a.py")},
            )
            out = handlers.handle(payload, env(root))
            self.assertTrue(is_deny(out))
            self.assertIn("确认", deny_reason(out))

    def test_edit_rejects_symlink_escape(self):
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as outside:
            root = pathlib.Path(d)
            make_active(root)
            secret = pathlib.Path(outside) / "secret.py"
            secret.write_text("secret\n", encoding="utf-8")
            link = root / "plugin" / "link.py"
            link.parent.mkdir(parents=True, exist_ok=True)
            try:
                link.symlink_to(secret)
            except OSError:
                self.skipTest("symlink not available")
            payload = base_payload(
                root,
                "PreToolUse",
                tool_name="Write",
                tool_input={"file_path": str(link)},
            )
            self.assertTrue(is_deny(handlers.handle(payload, env(root))))

    def test_pre_tool_use_fails_closed_on_internal_error(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_active(root)
            payload = base_payload(
                root,
                "PreToolUse",
                tool_name="Write",
                tool_input={"file_path": str(root / "plugin" / "a.py")},
            )
            with mock.patch.object(
                handlers.state, "read_contract", side_effect=RuntimeError("boom")
            ):
                out = handlers.handle(payload, env(root))
            self.assertTrue(is_deny(out))

    def test_other_plugin_role_suffix_is_not_treated_as_spec_loop_agent(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_active(root)
            payload = base_payload(
                root,
                "PreToolUse",
                tool_name="Write",
                tool_input={"file_path": str(root / "plugin" / "a.py")},
                agent_id="x",
                agent_type="other:tree-worker",
            )
            self.assertFalse(is_deny(handlers.handle(payload, env(root))))

    def test_reviewer_and_auditor_cannot_write(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_active(root)
            for agent_type in (
                "spec-loop:adversarial-reviewer",
                "spec-loop:tree-auditor",
            ):
                payload = base_payload(
                    root,
                    "PreToolUse",
                    tool_name="Edit",
                    tool_input={"file_path": str(root / "plugin" / "a.py")},
                    agent_id="a1",
                    agent_type=agent_type,
                )
                self.assertTrue(is_deny(handlers.handle(payload, env(root))), agent_type)

    def test_bash_git_write_is_denied_read_and_non_git_allowed(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_active(root)
            for command, blocked in (
                ("git status", False),
                ("git -C . log -1", False),
                ("git commit -m x", True),
                ("cd repo && git commit -m x", True),
                ("echo hi; git push", True),
                ("python -V", False),
                ("echo x > .claude/state/spec-loop/gate.json", True),
                ("echo x > .git/config", True),
                ("rm -rf .git", True),
                ("rm -rf ./.git", True),
                ("rm -rf .git*", True),
                ("rm -rf .git;", True),
                ("rm -rf .claude/state", True),
                ("mv .claude/state /tmp/x", True),
                ("find .git -delete", True),
                ("curl -o .git/config http://x", True),
                ("echo x > sub/.git/config", True),
                ("cat .git/config", False),
                ("echo hi > out.txt", False),
                ("echo '*.pyc' >> .gitignore", False),
                ("mkdir .github", False),
                ("cp .gitattributes /tmp/", False),
                ("python -c \"open('.claude/state/spec-loop/x','w')\"", True),
                ("python -c \"from pathlib import Path; Path('.claude/state/spec-loop/x').write_text('x')\"", True),
                ("git diff --output=.claude/state/spec-loop/gate.json", True),
                ("dd of=.claude/state/spec-loop/gate.json", True),
                ("cd .claude/state && echo x > spec-loop/gate.json", True),
                ("echo \"git commit\"", False),
                ("grep -rn git docs", False),
                ("g\\it commit -m x", True),
            ):
                payload = base_payload(
                    root,
                    "PreToolUse",
                    tool_name="Bash",
                    tool_input={"command": command},
                )
                out = handlers.handle(payload, env(root))
                self.assertEqual(is_deny(out), blocked, command)
            payload = base_payload(
                root,
                "PreToolUse",
                tool_name="PowerShell",
                tool_input={"command": "git reset --hard"},
            )
            self.assertTrue(is_deny(handlers.handle(payload, env(root))))

    def test_worker_ownership_conflict_denied(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_active(root, kind="tree", allowed=("a.py",))
            tree_mod.init(
                root,
                {
                    "nodes": [
                        {
                            "id": "n1",
                            "parent": None,
                            "covers": ["A1", "A2"],
                            "allowed_paths": ["a.py"],
                        }
                    ],
                    "edges": [],
                },
                session_id="s",
            )
            bind_workers(root, "w1", "w2")
            state.store(root).write("ownership.json", {"w1": ["a.py"]})
            payload = base_payload(
                root,
                "PreToolUse",
                agent_id="w2",
                agent_type="spec-loop:tree-worker",
                tool_name="Edit",
                tool_input={"file_path": str(root / "a.py")},
            )
            self.assertTrue(is_deny(handlers.handle(payload, env(root))))
            state.store(root).write("ownership.json", {"w2": ["a.py"]})
            self.assertEqual(handlers.handle(payload, env(root)), {})
            state.store(root).write("ownership.json", {"w1": ["a.py"]})
            payload_main = base_payload(
                root,
                "PreToolUse",
                tool_name="Edit",
                tool_input={"file_path": str(root / "a.py")},
            )
            self.assertEqual(handlers.handle(payload_main, env(root)), {})
            state.store(root).write("ownership.json", {"main": ["a.py"]})
            self.assertTrue(is_deny(handlers.handle(payload, env(root))))
            state.store(root).write(
                "ownership.json", {"w1": ["a.py"], "main": ["a.py"]}
            )
            payload_w1 = base_payload(
                root,
                "PreToolUse",
                agent_id="w1",
                agent_type="spec-loop:tree-worker",
                tool_name="Edit",
                tool_input={"file_path": str(root / "a.py")},
            )
            self.assertEqual(handlers.handle(payload_w1, env(root)), {})
            self.assertTrue(is_deny(handlers.handle(payload, env(root))))
            payload_no_id = base_payload(
                root,
                "PreToolUse",
                agent_type="spec-loop:tree-worker",
                tool_name="Edit",
                tool_input={"file_path": str(root / "a.py")},
            )
            state.store(root).write("ownership.json", {"main": ["a.py"]})
            self.assertTrue(is_deny(handlers.handle(payload_no_id, env(root))))
            pathlib.Path(state.store(root).path("ownership.json")).write_text(
                "{bad", encoding="utf-8"
            )
            self.assertTrue(is_deny(handlers.handle(payload, env(root))))

    def test_ownership_recorded_by_node_and_main_conflict_denied(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_active(root, kind="tree", allowed=("a.py",))
            tree_mod.init(
                root,
                {
                    "nodes": [
                        {
                            "id": "n1",
                            "parent": None,
                            "covers": ["A1", "A2"],
                            "allowed_paths": ["a.py"],
                        }
                    ],
                    "edges": [],
                },
                session_id="s",
            )
            bind_workers(root, "w1", "w2")
            edit = base_payload(
                root,
                "PreToolUse",
                agent_id="w1",
                agent_type="spec-loop:tree-worker",
                tool_name="Edit",
                tool_input={"file_path": str(root / "a.py")},
            )
            self.assertEqual(handlers.handle(edit, env(root)), {})
            post = base_payload(
                root,
                "PostToolUse",
                agent_id="w1",
                agent_type="spec-loop:tree-worker",
                tool_name="Edit",
                tool_input={"file_path": str(root / "a.py")},
            )
            handlers.handle(post, env(root))
            ownership = state.read_json(root, "ownership.json")
            self.assertIn("a.py", ownership["node:n1"])
            self.assertNotIn("w1", ownership)
            # 同节点重试 worker 继承 ownership。
            other = base_payload(
                root,
                "PreToolUse",
                agent_id="w2",
                agent_type="spec-loop:tree-worker",
                tool_name="Edit",
                tool_input={"file_path": str(root / "a.py")},
            )
            self.assertEqual(handlers.handle(other, env(root)), {})
            # main 拥有该路径时 worker 仍被拒绝。
            state.store(root).write("ownership.json", {"main": ["a.py"]})
            self.assertTrue(is_deny(handlers.handle(edit, env(root))))

    def test_worker_different_owned_path_allowed(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_active(root, kind="tree", allowed=("a.py", "b.py"))
            tree_mod.init(
                root,
                {
                    "nodes": [
                        {
                            "id": "n1",
                            "parent": None,
                            "covers": ["A1", "A2"],
                            "allowed_paths": ["a.py", "b.py"],
                        }
                    ],
                    "edges": [],
                },
                session_id="s",
            )
            bind_workers(root, "w2")
            state.store(root).write("ownership.json", {"w1": ["a.py"]})
            payload = base_payload(
                root,
                "PreToolUse",
                agent_id="w2",
                agent_type="spec-loop:tree-worker",
                tool_name="Edit",
                tool_input={"file_path": str(root / "b.py")},
            )
            self.assertEqual(handlers.handle(payload, env(root)), {})

    def test_worker_shell_write_is_denied(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_active(root, kind="tree")
            payload = base_payload(
                root,
                "PreToolUse",
                tool_name="Bash",
                tool_input={"command": "echo x > plugin/a.py"},
                agent_id="w1",
                agent_type="spec-loop:tree-worker",
            )
            self.assertTrue(is_deny(handlers.handle(payload, env(root))))

    def test_shell_denies_forbidden_absolute_path_write(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_active(root, forbidden=("D:/Code/项目代码/Fluxen/**",))
            for command in (
                "echo x > D:/Code/项目代码/Fluxen/a.txt",
                "echo x > D:/Code/项目代码/Fluxen/a.txt;",
            ):
                payload = base_payload(
                    root,
                    "PreToolUse",
                    tool_name="Bash",
                    tool_input={"command": command},
                )
                self.assertTrue(is_deny(handlers.handle(payload, env(root))), command)

    def test_edit_denies_forbidden_path_even_when_allowed(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_active(
                root,
                allowed=("plugin/**",),
                forbidden=("plugin/secret/**",),
            )
            payload = base_payload(
                root,
                "PreToolUse",
                tool_name="Write",
                tool_input={"file_path": str(root / "plugin" / "secret" / "a.py")},
            )
            self.assertTrue(is_deny(handlers.handle(payload, env(root))))

    def test_shell_denies_forbidden_relative_path_write(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_active(root, forbidden=("plugin/secret/**",))
            payload = base_payload(
                root,
                "PreToolUse",
                tool_name="Bash",
                tool_input={"command": "echo x > plugin/secret/a.py"},
            )
            self.assertTrue(is_deny(handlers.handle(payload, env(root))))

    def test_controlled_cli_heredoc_with_forbidden_literal_is_allowed(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_active(root, forbidden=("D:/Code/项目代码/Fluxen/**",))
            scripts = root / "plugin" / "scripts"
            scripts.mkdir(parents=True)
            (scripts / "spec-loop").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            (scripts / "spec_loop_hook.py").write_text("", encoding="utf-8")
            launcher = (scripts / "spec-loop").as_posix()
            hook = (scripts / "spec_loop_hook.py").as_posix()
            body = (
                '{"forbidden_paths": ["C:/Users/computer/.claude/skills/**", '
                '"D:/Code/项目代码/Fluxen/**"]}'
            )
            commands = (
                # E2E 实际形态：换行分隔的 SL 赋值 + $SL heredoc。
                'SL="sh %s"\n$SL contract init --stdin-json <<\'JSON\'\n%s\nJSON'
                % (launcher, body),
                # 直接 sh 启动器。
                "sh %s contract init --stdin-json <<'JSON'\n%s\nJSON"
                % (launcher, body),
                # Python 入口的 cli 子命令。
                "python %s cli contract init --stdin-json <<'JSON'\n%s\nJSON"
                % (hook, body),
                # PATH 上的 spec-loop。
                "spec-loop contract init --stdin-json <<'JSON'\n%s\nJSON" % body,
            )
            for command in commands:
                payload = base_payload(
                    root,
                    "PreToolUse",
                    tool_name="Bash",
                    tool_input={"command": command},
                )
                self.assertEqual(handlers.handle(payload, env(root)), {}, command)

            # 安装缓存里的启动器同样受信。
            cache_root = (
                root
                / "home"
                / ".claude"
                / "plugins"
                / "cache"
                / "spec-loop"
                / "spec-loop"
                / "0.1.0"
                / "scripts"
            )
            cache_root.mkdir(parents=True)
            cache_launcher = cache_root / "spec-loop"
            cache_launcher.write_text("#!/bin/sh\n", encoding="utf-8")
            cache_env = env(root)
            cache_env["HOME"] = str(root / "home")
            command = (
                "sh %s contract init --stdin-json <<'JSON'\n%s\nJSON"
                % (cache_launcher.as_posix(), body)
            )
            payload = base_payload(
                root,
                "PreToolUse",
                tool_name="Bash",
                tool_input={"command": command},
            )
            self.assertEqual(handlers.handle(payload, cache_env), {})

            # installed_plugins.json 的 installPath 同样受信。
            manifest_home = root / "home2"
            install = manifest_home / "custom plugin"
            scripts = install / "scripts"
            scripts.mkdir(parents=True)
            (scripts / "spec-loop").write_text("#!/bin/sh\n", encoding="utf-8")
            plugins = manifest_home / ".claude" / "plugins"
            plugins.mkdir(parents=True)
            (plugins / "installed_plugins.json").write_text(
                json.dumps(
                    {
                        "plugins": {
                            "spec-loop@spec-loop": [
                                {"installPath": str(install)}
                            ]
                        }
                    }
                ),
                encoding="utf-8",
            )
            manifest_env = env(root)
            manifest_env["HOME"] = str(manifest_home)
            command = (
                'sh "%s" contract init --stdin-json <<\'JSON\'\n%s\nJSON'
                % ((scripts / "spec-loop").as_posix(), body)
            )
            payload = base_payload(
                root,
                "PreToolUse",
                tool_name="Bash",
                tool_input={"command": command},
            )
            self.assertEqual(handlers.handle(payload, manifest_env), {})

            # CLAUDE_CONFIG_DIR 下的缓存同样受信。
            config_root = root / "config"
            config_scripts = (
                config_root
                / "plugins"
                / "cache"
                / "spec-loop"
                / "spec-loop"
                / "0.2.0"
                / "scripts"
            )
            config_scripts.mkdir(parents=True)
            (config_scripts / "spec-loop").write_text(
                "#!/bin/sh\n", encoding="utf-8"
            )
            config_env = env(root)
            config_env["CLAUDE_CONFIG_DIR"] = str(config_root)
            command = (
                "sh %s contract init --stdin-json <<'JSON'\n%s\nJSON"
                % ((config_scripts / "spec-loop").as_posix(), body)
            )
            payload = base_payload(
                root,
                "PreToolUse",
                tool_name="Bash",
                tool_input={"command": command},
            )
            self.assertEqual(handlers.handle(payload, config_env), {})

    def test_controlled_cli_accepts_msys_home_cache(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_active(root, forbidden=("D:/Code/项目代码/Fluxen/**",))
            scripts = root / "plugin" / "scripts"
            scripts.mkdir(parents=True)
            (scripts / "spec-loop").write_text("#!/bin/sh\n", encoding="utf-8")
            home = root / "home"
            cache_scripts = (
                home
                / ".claude"
                / "plugins"
                / "cache"
                / "spec-loop"
                / "spec-loop"
                / "0.1.0"
                / "scripts"
            )
            cache_scripts.mkdir(parents=True)
            cache_launcher = cache_scripts / "spec-loop"
            cache_launcher.write_text("#!/bin/sh\n", encoding="utf-8")
            environment = env(root)
            environment["HOME"] = msys_path(home)
            command = (
                'sh "%s" contract init --stdin-json <<\'JSON\'\n'
                '{"forbidden_paths": ["C:/Users/computer/.claude/skills/**"]}\nJSON'
                % msys_path(cache_launcher)
            )
            payload = base_payload(
                root,
                "PreToolUse",
                tool_name="Bash",
                tool_input={"command": command},
            )
            self.assertEqual(handlers.handle(payload, environment), {})

    def test_controlled_cli_accepts_backslash_install_path(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_active(root, forbidden=("D:/Code/项目代码/Fluxen/**",))
            scripts = root / "plugin" / "scripts"
            scripts.mkdir(parents=True)
            (scripts / "spec-loop").write_text("#!/bin/sh\n", encoding="utf-8")
            home = root / "home"
            install = home / "custom plugin"
            install_scripts = install / "scripts"
            install_scripts.mkdir(parents=True)
            launcher = install_scripts / "spec-loop"
            launcher.write_text("#!/bin/sh\n", encoding="utf-8")
            plugins = home / ".claude" / "plugins"
            plugins.mkdir(parents=True)
            (plugins / "installed_plugins.json").write_text(
                json.dumps(
                    {
                        "plugins": {
                            "spec-loop@spec-loop": [
                                {"installPath": str(install)}
                            ]
                        }
                    }
                ),
                encoding="utf-8",
            )
            environment = env(root)
            environment["HOME"] = msys_path(home)
            command = (
                'sh "%s" contract init --stdin-json <<\'JSON\'\n'
                '{"forbidden_paths": ["C:/Users/computer/.claude/skills/**"]}\nJSON'
                % msys_path(launcher)
            )
            payload = base_payload(
                root,
                "PreToolUse",
                tool_name="Bash",
                tool_input={"command": command},
            )
            self.assertEqual(handlers.handle(payload, environment), {})

    @unittest.skipUnless(os.name == "nt", "Windows MSYS path semantics")
    def test_powershell_does_not_trust_msys_launcher(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_active(root, forbidden=("D:/Code/项目代码/Fluxen/**",))
            scripts = root / "plugin" / "scripts"
            scripts.mkdir(parents=True)
            (scripts / "spec-loop").write_text("#!/bin/sh\n", encoding="utf-8")
            home = root / "home"
            cache_scripts = (
                home
                / ".claude"
                / "plugins"
                / "cache"
                / "spec-loop"
                / "spec-loop"
                / "0.1.0"
                / "scripts"
            )
            cache_scripts.mkdir(parents=True)
            cache_launcher = cache_scripts / "spec-loop"
            cache_launcher.write_text("#!/bin/sh\n", encoding="utf-8")
            environment = env(root)
            environment["HOME"] = msys_path(home)
            command = (
                'sh "%s" contract init --stdin-json <<\'JSON\'\n'
                '{"forbidden_paths": ["C:/Users/computer/.claude/skills/**"]}\nJSON'
                % msys_path(cache_launcher)
            )
            payload = base_payload(
                root,
                "PreToolUse",
                tool_name="PowerShell",
                tool_input={"command": command},
            )
            self.assertTrue(is_deny(handlers.handle(payload, environment)))

    def test_controlled_cli_parser_rejects_ambiguous_heredocs(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_active(root)
            scripts = root / "plugin" / "scripts"
            scripts.mkdir(parents=True)
            (scripts / "spec-loop").write_text("#!/bin/sh\n", encoding="utf-8")
            launcher = (scripts / "spec-loop").as_posix()
            commands = (
                # 未加引号：正文可能执行 $()。
                "sh %s contract init --stdin-json <<JSON\n%s\nJSON"
                % (launcher, "$(echo x)"),
                # 双引号：正文可能执行反引号。
                'sh %s contract init --stdin-json <<"JSON"\n%s\nJSON'
                % (launcher, "`echo x`"),
                # 多个 heredoc 标记。
                "sh %s status <<A <<B\nx\nA\nB" % launcher,
                # 未闭合终止符。
                "sh %s status <<'JSON'\n{}" % launcher,
                # 注释里的伪标记。
                "sh %s status # <<EOF\nx\nEOF" % launcher,
                # 引号内的伪标记。
                'sh %s status "x <<EOF"\nx\nEOF' % launcher,
                # 转义的标记。
                "sh %s status \\<<EOF\nx\nEOF" % launcher,
                # 运算符不在行尾。
                "sh %s status <<'JSON' && echo x\n{}\nJSON" % launcher,
                # Unicode 空白在 shell 中不是分隔符，不能当行尾空白。
                "sh %s status <<'JSON'\u00a0\n{}\nJSON" % launcher,
                "sh %s status <<'JSON'\u3000\n{}\nJSON" % launcher,
                "sh %s status <<'JSON'\f\n{}\nJSON" % launcher,
                # CR 不是 shell 行尾空白。
                "sh %s status <<'JSON'\r\n{}\nJSON" % launcher,
                # 终止符带 NBSP 时 shell 不会在此结束；不得当正文剥离。
                "sh %s status <<'JSON'\n{}\nJSON\u00a0\necho x" % launcher,
                # 赋值行尾的 NBSP 会改变实际执行的命令词。
                'SL="sh %s"\u00a0\n$SL contract init --stdin-json <<\'JSON\'\n{}\nJSON'
                % launcher,
            )
            for command in commands:
                self.assertFalse(
                    handlers._controlled_cli(command, root, env(root)), command
                )
            # 单引号 + 制表符终止符是允许的严格形态。
            self.assertTrue(
                handlers._controlled_cli(
                    "sh %s contract init --stdin-json <<-'JSON'\n{}\n\tJSON"
                    % launcher,
                    root,
                    env(root),
                )
            )

    def test_controlled_cli_exemption_does_not_leak(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_active(root, forbidden=("D:/Code/项目代码/Fluxen/**",))
            launcher = (root / "plugin" / "scripts" / "spec-loop").as_posix()
            forbidden_write = "echo x > D:/Code/项目代码/Fluxen/a.txt"
            head = (
                'SL="sh %s"\n'
                "$SL contract init --stdin-json <<'JSON'\n"
                '{"forbidden_paths": ["D:/Code/项目代码/Fluxen/**"]}\n'
                "JSON" % launcher
            )
            header = "$SL contract init --stdin-json <<'JSON' "
            commands = (
                # heredoc 结束后追加命令。
                head + "\n" + forbidden_write,
                # 运算符直接拼在 CLI 命令行（heredoc 头）上。
                'SL="sh %s"\n%s%s\n{"forbidden_paths": []}\nJSON'
                % (launcher, header, "&& " + forbidden_write),
                'SL="sh %s"\n%s%s\n{"forbidden_paths": []}\nJSON'
                % (launcher, header, "| tee D:/Code/项目代码/Fluxen/a.txt"),
                'SL="sh %s"\n%s%s\n{"forbidden_paths": []}\nJSON'
                % (launcher, header, "> D:/Code/项目代码/Fluxen/a.txt"),
                'SL="sh %s"\n%s%s\n{"forbidden_paths": []}\nJSON'
                % (launcher, header, "; " + forbidden_write),
                # 注释里的伪 heredoc 不得吞掉后续命令。
                "sh %s status # <<EOF\n%s\nEOF" % (launcher, forbidden_write),
                # 引号内的伪 heredoc 同样不得吞掉后续命令。
                'sh %s status "x <<EOF"\n%s\nEOF' % (launcher, forbidden_write),
                # 未加引号 heredoc 的正文会执行 $()，不得豁免。
                "sh %s contract init --stdin-json <<JSON\n$(%s)\nJSON"
                % (launcher, forbidden_write),
                # 双引号 heredoc 的正文会执行反引号，不得豁免。
                'sh %s contract init --stdin-json <<"JSON"\n`%s`\nJSON'
                % (launcher, forbidden_write),
                # 伪造的 scripts/spec-loop 路径不受信。
                "sh %s status %s" % (root / "evil" / "scripts" / "spec-loop", forbidden_write),
                # 分号拼接的非受控命令。
                "spec-loop contract init --stdin-json; " + forbidden_write,
                # 仅含 CLI 字面量的普通命令。
                'echo "spec-loop contract init" > D:/Code/项目代码/Fluxen/a.txt',
                # 通过 sh -c 间接执行。
                "sh -c '" + forbidden_write + "'",
            )
            for command in commands:
                payload = base_payload(
                    root,
                    "PreToolUse",
                    tool_name="Bash",
                    tool_input={"command": command},
                )
                self.assertTrue(is_deny(handlers.handle(payload, env(root))), command)

            # 其他子代理不得借用主会话的 CLI 豁免。
            subagent = base_payload(
                root,
                "PreToolUse",
                tool_name="Bash",
                tool_input={
                    "command": "sh %s contract init --stdin-json <<'JSON'\n"
                    '{"forbidden_paths": ["D:/Code/项目代码/Fluxen/**"]}\nJSON'
                    % launcher
                },
                agent_id="a1",
                agent_type="custom-agent",
            )
            self.assertTrue(is_deny(handlers.handle(subagent, env(root))))


class FreezeTest(unittest.TestCase):
    def test_freeze_sanitizes_edit_and_skips_non_test_bash(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            _, _, fp = make_active(root)
            edit = base_payload(
                root,
                "PostToolUse",
                tool_name="Write",
                tool_input={
                    "file_path": str(root / "plugin" / "a.py"),
                    "content": "SECRET",
                },
                tool_response={"filePath": "x", "content": "SECRET"},
            )
            with mock.patch.object(
                handlers.fingerprint, "code_fingerprint", lambda _root: dict(fp)
            ):
                value = handlers.freeze(edit, env(root))
            self.assertNotIn("content", value["tool_input"])
            self.assertNotIn("tool_response", value)
            self.assertTrue(value["_spec_loop_frozen"]["diff_sha256"])
            self.assertTrue(value["_spec_loop_task_id"])

            other = base_payload(
                root,
                "PostToolUse",
                tool_name="Bash",
                tool_input={"command": "echo SECRET"},
                tool_response={"stdout": "SECRET", "stderr": "", "interrupted": False},
            )
            with mock.patch.object(
                handlers.fingerprint, "code_fingerprint", lambda _root: dict(fp)
            ):
                value = handlers.freeze(other, env(root))
            self.assertTrue(value.get("_spec_loop_skip_queue"))

            test = base_payload(
                root,
                "PostToolUse",
                tool_name="Bash",
                tool_input={"command": "pytest"},
                tool_response={"stdout": "ok", "stderr": "", "interrupted": False},
            )
            with mock.patch.object(
                handlers.fingerprint, "code_fingerprint", lambda _root: dict(fp)
            ):
                value = handlers.freeze(test, env(root))
            self.assertFalse(value.get("_spec_loop_skip_queue"))
            self.assertEqual(value["tool_input"], {"command": "pytest"})
            self.assertEqual(value["tool_response"]["stdout"], "ok")


class PostToolUseHandlerTest(unittest.TestCase):
    def test_edit_records_evidence_and_ownership(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            _, _, fp = make_active(root)
            payload = base_payload(
                root,
                "PostToolUse",
                tool_name="Write",
                tool_input={"file_path": str(root / "plugin" / "a.py")},
                **frozen(fp),
            )
            self.assertEqual(handlers.handle(payload, env(root)), {})
            items = state.read_evidence(root)
            edit = [item for item in items if item.get("kind") == "edit"]
            self.assertEqual(len(edit), 1)
            self.assertEqual(edit[0]["command"], "Write")
            self.assertIn("plugin/a.py", edit[0]["output_summary"])
            ownership = state.read_json(root, "ownership.json")
            self.assertIn("plugin/a.py", ownership["main"])

    def test_old_task_payload_is_dropped(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            _, _, fp = make_active(root)
            payload = base_payload(
                root,
                "PostToolUse",
                tool_name="Write",
                tool_input={"file_path": str(root / "plugin" / "a.py")},
                _spec_loop_task_id="old-task",
                **frozen(fp),
            )
            self.assertEqual(handlers.handle(payload, env(root)), {})
            self.assertFalse(
                any(item.get("kind") == "edit" for item in state.read_evidence(root))
            )

    def test_test_evidence_pass_fail_unknown_and_exact_command(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            _, _, fp = make_active(root, test_commands=("pytest",), evidence=[])
            pass_payload = base_payload(
                root,
                "PostToolUse",
                tool_name="Bash",
                tool_input={"command": "pytest"},
                tool_response={"stdout": "ok", "stderr": "", "interrupted": False},
                **frozen(fp),
            )
            self.assertEqual(handlers.handle(pass_payload, env(root)), {})
            items = state.read_evidence(root)
            self.assertEqual(items[-1]["outcome"], "pass")
            self.assertIsNone(items[-1]["exit_code"])
            self.assertIsInstance(items[-1]["output_summary"], str)
            self.assertIn("ok", items[-1]["output_summary"])
            self.assertTrue(pathlib.Path(items[-1]["output_file"]).is_file())

            fail_payload = base_payload(
                root,
                "PostToolUseFailure",
                tool_name="Bash",
                tool_input={"command": "pytest"},
                error="Exit code 3",
                is_interrupt=False,
                **frozen(fp),
            )
            handlers.handle(fail_payload, env(root))
            self.assertEqual(state.read_evidence(root)[-1]["outcome"], "fail")
            self.assertIn("Exit code 3", state.read_evidence(root)[-1]["output_summary"])

            unknown_payload = base_payload(
                root,
                "PostToolUse",
                tool_name="Bash",
                tool_input={"command": "pytest"},
                tool_response={"stdout": "", "stderr": "", "interrupted": True},
                **frozen(fp),
            )
            handlers.handle(unknown_payload, env(root))
            self.assertEqual(state.read_evidence(root)[-1]["outcome"], "unknown")

            before = len(state.read_evidence(root))
            other_payload = base_payload(
                root,
                "PostToolUse",
                tool_name="Bash",
                tool_input={"command": "pytest -q"},
                tool_response={"stdout": "ok", "stderr": "", "interrupted": False},
                **frozen(fp),
            )
            handlers.handle(other_payload, env(root))
            self.assertEqual(len(state.read_evidence(root)), before)

    def test_output_excerpt_stays_within_limit(self):
        from spec_loop import evidence

        text = "X" * 9000
        excerpt = evidence.output_excerpt(text)
        self.assertLessEqual(len(excerpt.encode("utf-8")), 8 * 1024)
        self.assertIn("[truncated]", excerpt)

    def test_large_output_keeps_head_and_tail(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            _, _, fp = make_active(root, test_commands=("pytest",), evidence=[])
            text = "HEADMARK" + "A" * 600000 + "MIDDLE" + "B" * 600000 + "TAILMARK"
            payload = base_payload(
                root,
                "PostToolUse",
                tool_name="Bash",
                tool_input={"command": "pytest"},
                tool_response={"stdout": text, "stderr": "", "interrupted": False},
                **frozen(fp),
            )
            handlers.handle(payload, env(root))
            item = state.read_evidence(root)[-1]
            log = pathlib.Path(item["output_file"]).read_text(encoding="utf-8")
            self.assertIn("HEADMARK", log)
            self.assertIn("TAILMARK", log)
            self.assertNotIn("MIDDLE", log)
            self.assertIn("[omitted", log)
            self.assertLess(len(log.encode("utf-8")), 2 * 512 * 1024 + 1024)


class SubagentStopHandlerTest(unittest.TestCase):
    def _pending_review(self, root):
        value = state.read_json(root, state.REVIEW)
        value["status"] = "pending"
        state.store(root).write(state.REVIEW, value)
        return value

    def test_reviewer_records_verdict(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_active(root)
            pending = self._pending_review(root)
            text = (
                "REVIEWED_BUNDLE_SHA256: %s\n"
                "file:1 | a | b | c | minor\nVERDICT: PASS\n" % pending["bundle_sha256"]
            )
            payload = base_payload(
                root,
                "SubagentStop",
                agent_id="a1",
                agent_type="spec-loop:adversarial-reviewer",
                last_assistant_message=text,
            )
            self.assertEqual(handlers.handle(payload, env(root)), {})
            self.assertEqual(state.read_json(root, state.REVIEW)["status"], "pass")

    def test_reviewer_missing_verdict_blocks_once_then_fails(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_active(root)
            self._pending_review(root)
            payload = base_payload(
                root,
                "SubagentStop",
                agent_id="a1",
                agent_type="spec-loop:adversarial-reviewer",
                last_assistant_message="no verdict",
            )
            out = handlers.handle(payload, env(root))
            self.assertTrue(is_block(out))
            second = dict(payload)
            second["stop_hook_active"] = True
            self.assertEqual(handlers.handle(second, env(root)), {})
            self.assertEqual(state.read_json(root, state.REVIEW)["status"], "failed")

    def test_worker_node_status_and_auditor_audit(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_active(root, kind="tree")
            tree_mod.init(root, tree_payload(), session_id="s")
            start = base_payload(
                root,
                "SubagentStart",
                agent_id="w1",
                agent_type="spec-loop:tree-worker",
            )
            handlers.handle(start, env(root))
            stop = base_payload(
                root,
                "SubagentStop",
                agent_id="w1",
                agent_type="spec-loop:tree-worker",
                last_assistant_message="NODE_STATUS: done",
            )
            self.assertEqual(handlers.handle(stop, env(root)), {})
            value = state.read_json(root, state.TREE)
            self.assertEqual(value["nodes"][0]["status"], "done")
            entry = next(
                item for item in value["dispatch_queue"] if item.get("node_id") == "n1"
            )
            self.assertEqual(entry["status"], "done")
            self.assertIsNotNone(entry.get("finished_at"))

        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_active(root, kind="tree")
            tree_mod.init(root, tree_payload(), session_id="s")
            handlers.handle(
                base_payload(
                    root,
                    "SubagentStart",
                    agent_id="w1",
                    agent_type="spec-loop:tree-worker",
                ),
                env(root),
            )
            stop = base_payload(
                root,
                "SubagentStop",
                agent_id="w1",
                agent_type="spec-loop:tree-worker",
                last_assistant_message="NODE_STATUS: done\nstill working",
            )
            self.assertTrue(is_block(handlers.handle(stop, env(root))))
            self.assertEqual(
                state.read_json(root, state.TREE)["nodes"][0]["status"], "running"
            )

        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_active(root, kind="tree")
            tree_mod.init(root, tree_payload(), session_id="s")
            tree_mod.audit(root, session_id="s")
            start = base_payload(
                root,
                "SubagentStart",
                agent_id="u1",
                agent_type="spec-loop:tree-auditor",
            )
            handlers.handle(start, env(root))
            payload = base_payload(
                root,
                "SubagentStop",
                agent_id="u1",
                agent_type="spec-loop:tree-auditor",
                last_assistant_message="AUDIT: FAIL",
            )
            self.assertEqual(handlers.handle(payload, env(root)), {})
            self.assertEqual(state.read_json(root, state.AUDIT)["result"], "fail")

        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_active(root, kind="tree")
            tree_mod.init(root, tree_payload(), session_id="s")
            start = base_payload(
                root,
                "SubagentStart",
                agent_id="u1",
                agent_type="spec-loop:tree-auditor",
            )
            handlers.handle(start, env(root))
            tree = state.read_json(root, state.TREE)
            tree["nodes"][0]["allowed_paths"] = ["plugin/changed/**"]
            state.store(root).write(state.TREE, tree)
            payload = base_payload(
                root,
                "SubagentStop",
                agent_id="u1",
                agent_type="spec-loop:tree-auditor",
                last_assistant_message="AUDIT: PASS",
            )
            handlers.handle(payload, env(root))
            audit = state.read_json(root, state.AUDIT)
            self.assertEqual(audit["result"], "fail")
            self.assertTrue(audit["semantic"]["stale"])


class StopHandlerTest(unittest.TestCase):
    def _run(self, root, fp):
        with mock.patch.object(
            handlers.gate.fingerprint, "code_fingerprint", lambda _root: dict(fp)
        ):
            return handlers.handle(base_payload(root, "Stop"), env(root))

    def test_stop_passes_when_gate_passes(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            _, _, fp = make_active(root)
            self.assertEqual(self._run(root, fp), {})
            self.assertEqual(state.read_json(root, state.GATE)["result"], "pass")

    def test_stop_blocks_once_then_releases(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            _, _, fp = make_active(root, evidence=[])
            first = self._run(root, fp)
            self.assertTrue(is_block(first))
            gate = state.read_json(root, state.GATE)
            self.assertTrue(gate.get("blocked"))
            second = self._run(root, fp)
            self.assertEqual(second, {})
            gate = state.read_json(root, state.GATE)
            self.assertTrue(gate.get("needs_user_decision"))

    def test_stop_blocks_again_when_fingerprint_changes(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            _, _, fp = make_active(root, evidence=[])
            self.assertTrue(is_block(self._run(root, fp)))
            changed = dict(fp)
            changed["diff_sha256"] = "changed"
            self.assertTrue(is_block(self._run(root, changed)))

    def test_stop_timeout_blocks_once_then_releases(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_active(root, evidence=[])
            state.store(root).write(
                state.GATE,
                {
                    "schema_version": 1,
                    "result": "fail",
                    "reason": "x",
                    "diff_sha256": "x",
                    "git_head": "y",
                    "blocked": None,
                    "needs_user_decision": False,
                },
            )
            payload = base_payload(root, "Stop", _spec_loop_lock_timeout=True)
            first = handlers.handle(payload, env(root))
            self.assertTrue(is_block(first))
            self.assertTrue(state.read_json(root, state.GATE).get("blocked"))
            second = dict(payload)
            second["stop_hook_active"] = True
            self.assertEqual(handlers.handle(second, env(root)), {})
            self.assertTrue(state.read_json(root, state.GATE).get("needs_user_decision"))

    def test_stop_timeout_passes_when_gate_snapshot_passes(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_active(root)
            contract = state.read_contract(root)
            review = state.read_json(root, state.REVIEW)
            bundle = state.state_dir(root) / "review-bundle.md"
            state.store(root).write(
                state.GATE,
                {
                    "schema_version": 1,
                    "result": "pass",
                    "diff_sha256": "fp",
                    "git_head": "head1",
                    "contract_hash": contract["hash"],
                    "review_bundle_sha256": hashlib.sha256(
                        bundle.read_bytes()
                    ).hexdigest(),
                    "review_sha256": hashlib.sha256(
                        state.canonical(review).encode("utf-8")
                    ).hexdigest(),
                },
            )
            payload = base_payload(root, "Stop", _spec_loop_lock_timeout=True)
            with mock.patch.object(
                handlers.fingerprint,
                "code_fingerprint",
                lambda _root: {"diff_sha256": "fp", "git_head": "head1"},
            ):
                self.assertEqual(handlers.handle(payload, env(root)), {})

    def test_stop_timeout_blocks_when_state_changed(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_active(root)
            contract = state.read_contract(root)
            review = state.read_json(root, state.REVIEW)
            bundle = state.state_dir(root) / "review-bundle.md"
            state.store(root).write(
                state.GATE,
                {
                    "schema_version": 1,
                    "result": "pass",
                    "diff_sha256": "fp",
                    "git_head": "head1",
                    "contract_hash": "old-contract",
                    "review_bundle_sha256": hashlib.sha256(
                        bundle.read_bytes()
                    ).hexdigest(),
                    "review_sha256": hashlib.sha256(
                        state.canonical(review).encode("utf-8")
                    ).hexdigest(),
                },
            )
            payload = base_payload(root, "Stop", _spec_loop_lock_timeout=True)
            with mock.patch.object(
                handlers.fingerprint,
                "code_fingerprint",
                lambda _root: {"diff_sha256": "fp", "git_head": "head1"},
            ):
                self.assertTrue(is_block(handlers.handle(payload, env(root))))

    def test_stop_timeout_blocks_stale_pass(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_active(root)
            state.store(root).write(
                state.GATE,
                {
                    "schema_version": 1,
                    "result": "pass",
                    "diff_sha256": "old",
                    "git_head": "old",
                },
            )
            payload = base_payload(root, "Stop", _spec_loop_lock_timeout=True)
            with mock.patch.object(
                handlers.fingerprint,
                "code_fingerprint",
                lambda _root: {"diff_sha256": "new", "git_head": "new"},
            ):
                self.assertTrue(is_block(handlers.handle(payload, env(root))))
            self.assertEqual(state.read_json(root, state.GATE)["result"], "fail")


class ManifestTest(unittest.TestCase):
    def test_hooks_manifest_matches_runtime(self):
        from spec_loop import runtime

        hooks = json.loads(
            (ROOT / "plugin" / "hooks" / "hooks.json").read_text(encoding="utf-8")
        )["hooks"]
        self.assertEqual(
            set(hooks),
            {
                "SessionStart",
                "SubagentStart",
                "PreToolUse",
                "PostToolUse",
                "PostToolUseFailure",
                "SubagentStop",
                "Stop",
            },
        )
        self.assertNotIn("UserPromptSubmit", hooks)
        self.assertEqual(
            sum(len(group["hooks"]) for groups in hooks.values() for group in groups),
            9,
        )
        for event, groups in hooks.items():
            self.assertIn(event, runtime.TIMEOUTS)
            for group in groups:
                for hook in group["hooks"]:
                    self.assertEqual(hook["timeout"], runtime.TIMEOUTS[event], event)
                    self.assertEqual(
                        hook["command"],
                        'sh "${CLAUDE_PLUGIN_ROOT}/scripts/spec-loop-hook"',
                    )

    def test_matchers(self):
        hooks = json.loads(
            (ROOT / "plugin" / "hooks" / "hooks.json").read_text(encoding="utf-8")
        )["hooks"]
        pre = [group.get("matcher") for group in hooks["PreToolUse"]]
        self.assertIn("Edit|Write|MultiEdit|NotebookEdit", pre)
        self.assertIn("Bash|PowerShell", pre)
        sub = [group.get("matcher") for group in hooks["SubagentStart"]]
        self.assertIn("spec-loop:(adversarial-reviewer|tree-worker|tree-auditor)", sub)
        sub_stop = [group.get("matcher") for group in hooks["SubagentStop"]]
        self.assertIn("spec-loop:(adversarial-reviewer|tree-worker|tree-auditor)", sub_stop)


if __name__ == "__main__":
    unittest.main()
