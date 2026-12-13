"""失败路径 E2E：通过 handlers/cli 公共入口驱动树工作流。"""

import io
import json
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
TESTS = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "plugin" / "scripts"))
sys.path.insert(0, str(TESTS))

from p2b2_support import setup_task  # noqa: E402
from p3_support import (  # noqa: E402
    base_payload,
    context_text,
    deny_reason,
    env,
    is_deny,
)
from spec_loop import cli, gate as gate_mod, handlers, state  # noqa: E402
from spec_loop.paths import state_dir  # noqa: E402


def tree_node(node_id, covers, allowed):
    return {
        "id": node_id,
        "parent": None,
        "covers": list(covers),
        "allowed_paths": [allowed],
    }


def tree_payload(nodes, edges=None):
    return {"nodes": nodes, "edges": edges or []}


def cli_call(root, argv, stdin_text=None):
    out = io.StringIO()
    err = io.StringIO()
    with mock.patch.object(cli.gitread, "toplevel", lambda _cwd: root):
        if stdin_text is not None:
            with mock.patch("sys.stdin", io.StringIO(stdin_text)):
                code = cli.main(
                    ["--cwd", str(root)] + argv,
                    env={"CLAUDE_CODE_SESSION_ID": "s"},
                    stdout=out,
                    stderr=err,
                )
        else:
            code = cli.main(
                ["--cwd", str(root)] + argv,
                env={"CLAUDE_CODE_SESSION_ID": "s"},
                stdout=out,
                stderr=err,
            )
    return code, out.getvalue(), err.getvalue()


class TreeFailurePathE2ETest(unittest.TestCase):
    def make_tree(self, root, nodes, edges=None):
        setup_task(root, kind="tree")
        code, _, err = cli_call(
            root,
            ["tree", "init", "--stdin-json", "--json"],
            stdin_text=json.dumps(tree_payload(nodes, edges)),
        )
        self.assertEqual(code, 0, err)

    def start_worker(self, root, agent_id):
        return handlers.handle(
            base_payload(
                root,
                "SubagentStart",
                agent_id=agent_id,
                agent_type="spec-loop:tree-worker",
            ),
            env(root),
        )

    def stop_worker(self, root, agent_id, message):
        return handlers.handle(
            base_payload(
                root,
                "SubagentStop",
                agent_id=agent_id,
                agent_type="spec-loop:tree-worker",
                last_assistant_message=message,
            ),
            env(root),
        )

    def edit_worker(self, root, agent_id, path):
        return handlers.handle(
            base_payload(
                root,
                "PreToolUse",
                agent_id=agent_id,
                agent_type="spec-loop:tree-worker",
                tool_name="Edit",
                tool_input={"file_path": path},
            ),
            env(root),
        )

    def test_claim_failure_and_unbound_worker_denied(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            self.make_tree(
                root,
                [tree_node("n1", ("A1", "A2"), "plugin/n1/**")],
            )
            self.start_worker(root, "w1")
            before = state.read_json(root, state.TREE)
            out = self.start_worker(root, "w2")
            self.assertIn("无待派发节点", context_text(out))
            denied = self.edit_worker(root, "w2", "plugin/n1/x.py")
            self.assertTrue(is_deny(denied))
            self.assertIn("未绑定", deny_reason(denied))
            self.assertEqual(
                self.edit_worker(root, "w1", "plugin/n1/x.py"), {}
            )
            value = state.read_json(root, state.TREE)
            self.assertEqual(value, before)
            self.assertEqual(value["nodes"][0]["status"], "running")
            entries = {
                item.get("agent_id"): item
                for item in value["dispatch_queue"]
                if item.get("node_id") == "n1"
            }
            self.assertEqual(entries["w1"]["status"], "running")
            self.assertNotIn("w2", entries)

    def test_blocked_worker_propagates_to_downstream(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            self.make_tree(
                root,
                [
                    tree_node("n1", ("A1",), "plugin/n1/**"),
                    tree_node("n2", ("A2",), "plugin/n2/**"),
                ],
                edges=[{"from": "n1", "to": "n2"}],
            )
            self.start_worker(root, "w1")
            self.stop_worker(root, "w1", "缺少上下文\nNODE_STATUS: blocked")
            value = state.read_json(root, state.TREE)
            self.assertEqual(value["nodes"][0]["status"], "blocked")
            code, out, err = cli_call(root, ["tree", "status", "--json"])
            self.assertEqual(code, 0, err)
            status = json.loads(out)
            blocked = next(item for item in status["blocked"] if item["id"] == "n2")
            self.assertEqual(blocked["waiting_for"], ["n1"])
            self.assertEqual(blocked["blocked_sources"], ["n1"])
            out = self.start_worker(root, "w2")
            self.assertIn("被依赖阻塞", context_text(out))
            self.assertIn("n1", context_text(out))
            denied = self.edit_worker(root, "w2", "plugin/n2/x.py")
            self.assertTrue(is_deny(denied))
            self.assertIn("未绑定", deny_reason(denied))
            code, out, err = cli_call(root, ["tree", "audit", "--json"])
            self.assertEqual(code, 1, err)
            audit = json.loads(out)
            self.assertEqual(audit["result"], "fail", audit)
            self.assertTrue(
                any("non-terminal" in item for item in audit["findings"]),
                audit["findings"],
            )

    def test_dependency_not_ready_then_ready(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            self.make_tree(
                root,
                [
                    tree_node("n1", ("A1",), "plugin/n1/**"),
                    tree_node("n2", ("A2",), "plugin/n2/**"),
                ],
                edges=[{"from": "n1", "to": "n2"}],
            )
            self.start_worker(root, "w1")
            out = self.start_worker(root, "w2")
            self.assertIn("无待派发节点", context_text(out))
            denied = self.edit_worker(root, "w2", "plugin/n2/x.py")
            self.assertTrue(is_deny(denied))
            self.assertIn("未绑定", deny_reason(denied))
            self.stop_worker(root, "w1", "NODE_STATUS: done")
            value = state.read_json(root, state.TREE)
            self.assertEqual(value["nodes"][0]["status"], "done")
            self.start_worker(root, "w2")
            value = state.read_json(root, state.TREE)
            self.assertEqual(value["nodes"][1]["status"], "running")
            self.assertTrue(
                any(
                    item.get("node_id") == "n2" and item.get("agent_id") == "w2"
                    for item in value["dispatch_queue"]
                )
            )

    def test_cli_close_before_gate_fails_without_archive(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            self.make_tree(
                root,
                [tree_node("n1", ("A1", "A2"), "plugin/n1/**")],
            )
            code, _, err = cli_call(root, ["tree", "audit", "--json"])
            self.assertEqual(code, 1, err)
            audit_bytes = (state_dir(root) / "audit.json").read_bytes()
            tree_bytes = (state_dir(root) / "tree.json").read_bytes()
            fp = {
                "diff_sha256": "fp",
                "git_head": "head1",
                "files": {},
                "entries": [],
            }
            with mock.patch.object(
                gate_mod.fingerprint,
                "code_fingerprint",
                lambda _root: dict(fp),
            ):
                code, _, err = cli_call(root, ["tree", "close"])
            self.assertEqual(code, 2, err)
            self.assertIn("blocked by gate", err)
            self.assertFalse((state_dir(root) / "archive").exists())
            self.assertEqual(
                (state_dir(root) / "tree.json").read_bytes(), tree_bytes
            )
            self.assertEqual(
                (state_dir(root) / "audit.json").read_bytes(), audit_bytes
            )
            self.assertEqual(state.read_mode(root)["kind"], "tree")


if __name__ == "__main__":
    unittest.main()
