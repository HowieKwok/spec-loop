"""M2a：事件时间、迟到证据、租约/回收与 attempts 上限。"""

import io
import json
import math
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

from p2b2_support import setup_task  # noqa: E402
from p3_support import base_payload, deny_reason, env, is_deny  # noqa: E402
from spec_loop import cli, handlers, runtime, state, tree as tree_mod  # noqa: E402
from spec_loop.paths import state_dir  # noqa: E402
from spec_loop.store import Store  # noqa: E402


def tree_node(node_id, covers=("A1", "A2")):
    return {
        "id": node_id,
        "parent": None,
        "covers": list(covers),
        "allowed_paths": ["plugin/%s/**" % node_id],
    }


def cli_call(root, argv):
    out = io.StringIO()
    err = io.StringIO()
    with mock.patch.object(cli.gitread, "toplevel", lambda _cwd: root):
        code = cli.main(
            ["--cwd", str(root)] + argv,
            env={"CLAUDE_CODE_SESSION_ID": "s"},
            stdout=out,
            stderr=err,
        )
    return code, out.getvalue(), err.getvalue()


class M2AContinuityTest(unittest.TestCase):
    def make_tree(self, nodes=None, edges=None):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = pathlib.Path(temporary.name)
        setup_task(root, kind="tree")
        tree_mod.init(
            root,
            {"nodes": nodes or [tree_node("n1")], "edges": edges or []},
            session_id="s",
        )
        return root

    def edit_payload(self, root, agent_id, event_time=None, node_id=None):
        payload = base_payload(
            root,
            "PostToolUse",
            agent_id=agent_id,
            agent_type="spec-loop:tree-worker",
            tool_name="Write",
            tool_input={"file_path": "plugin/n1/x.py"},
        )
        if event_time is not None:
            payload["_spec_loop_event_time"] = event_time
        if node_id is not None:
            payload["_spec_loop_node_id"] = node_id
        return payload

    def test_freeze_records_receipt_time_and_node(self):
        root = self.make_tree()
        tree_mod.claim(root, "w1")
        payload = base_payload(
            root,
            "PostToolUse",
            agent_id="w1",
            agent_type="spec-loop:tree-worker",
            tool_name="Write",
            tool_input={"file_path": "plugin/n1/x.py"},
        )
        frozen = handlers.freeze(payload, env(root))
        self.assertEqual(frozen["_spec_loop_node_id"], "n1")
        self.assertGreater(frozen["_spec_loop_event_time"], 0)
        with mock.patch.object(
            handlers.time,
            "time",
            return_value=frozen["_spec_loop_event_time"] + 60,
        ):
            handlers.handle(frozen, env(root))
        edit = next(
            item
            for item in reversed(state.read_evidence(root))
            if item.get("kind") == "edit"
        )
        self.assertEqual(edit["timestamp"], frozen["_spec_loop_event_time"])
        self.assertEqual(edit["node_id"], "n1")

    def test_late_edit_evidence_attached_once(self):
        root = self.make_tree()
        tree_mod.claim(root, "w1")
        tree_mod.finish(root, "w1", "done")
        value = state.read_json(root, state.TREE)
        entry = next(
            item for item in value["dispatch_queue"] if item.get("node_id") == "n1"
        )
        entry["claimed_at"] = 100.0
        entry["finished_at"] = 200.0
        state.store(root).write(state.TREE, value)
        self.assertTrue(
            tree_mod.attach_late_evidence(root, "n1", "edit-late", 150.0)
        )
        self.assertFalse(
            tree_mod.attach_late_evidence(root, "n1", "edit-late", 150.0)
        )
        self.assertFalse(
            tree_mod.attach_late_evidence(root, "n1", "edit-late-2", 250.0)
        )
        value = state.read_json(root, state.TREE)
        self.assertEqual(value["nodes"][0]["evidence_ids"], ["edit-late"])

    def test_post_tool_use_attaches_late_edit(self):
        root = self.make_tree()
        tree_mod.claim(root, "w1")
        tree_mod.finish(root, "w1", "done")
        value = state.read_json(root, state.TREE)
        entry = next(
            item for item in value["dispatch_queue"] if item.get("node_id") == "n1"
        )
        entry["claimed_at"] = 100.0
        entry["finished_at"] = 200.0
        state.store(root).write(state.TREE, value)
        handlers.handle(
            self.edit_payload(root, "w1", event_time=150.0, node_id="n1"),
            env(root),
        )
        value = state.read_json(root, state.TREE)
        self.assertEqual(len(value["nodes"][0]["evidence_ids"]), 1)

    def test_claim_sets_lease_and_reclaims_expired(self):
        root = self.make_tree()
        node = tree_mod.claim(root, "w1")
        self.assertGreater(node["lease_expires_at"], time.time())
        self.assertIsNone(tree_mod.claim(root, "w2"))
        value = state.read_json(root, state.TREE)
        entry = next(
            item for item in value["dispatch_queue"] if item.get("node_id") == "n1"
        )
        self.assertEqual(entry["agent_id"], "w1")
        value["nodes"][0]["lease_expires_at"] = 1.0
        entry["lease_expires_at"] = 1.0
        state.store(root).write(state.TREE, value)
        state.store(root).write("ownership.json", {"w1": ["plugin/n1/x.py"]})
        claimed = tree_mod.claim(root, "w2")
        self.assertEqual(claimed["id"], "n1")
        value = state.read_json(root, state.TREE)
        self.assertEqual(value["nodes"][0]["status"], "running")
        self.assertEqual(value["nodes"][0]["attempts"], 2)
        entry = next(
            item for item in value["dispatch_queue"] if item.get("node_id") == "n1"
        )
        self.assertEqual(entry["agent_id"], "w2")
        self.assertNotIn("w1", state.read_json(root, "ownership.json") or {})
        self.assertEqual(tree_mod.status(root)["lease_expired"], [])

    def test_queued_event_keeps_frozen_time_and_node(self):
        root = self.make_tree()
        tree_mod.claim(root, "w1")
        payload = base_payload(
            root,
            "PostToolUse",
            agent_id="w1",
            agent_type="spec-loop:tree-worker",
            tool_name="Write",
            tool_input={"file_path": "plugin/n1/x.py"},
        )
        frozen = handlers.freeze(payload, env(root))
        with mock.patch.dict(runtime.WAITS, {"PostToolUse": 0.05}):
            with Store(state_dir(root)).locked("state", timeout=5.0) as got:
                self.assertTrue(got)
                out = runtime.process(
                    frozen,
                    env(root),
                    handler=lambda item: handlers.handle(item, env(root)),
                )
                self.assertEqual(out, {})
        runtime.process(
            {"hook_event_name": "SubagentStop", "session_id": "s"},
            env(root),
            handler=lambda item: handlers.handle(item, env(root)),
        )
        edit = next(
            item
            for item in reversed(state.read_evidence(root))
            if item.get("kind") == "edit"
        )
        self.assertEqual(edit["timestamp"], frozen["_spec_loop_event_time"])
        self.assertEqual(edit["node_id"], "n1")

    def test_reclaimed_old_worker_cannot_write_ownership(self):
        root = self.make_tree()
        tree_mod.claim(root, "w1")
        value = state.read_json(root, state.TREE)
        value["nodes"][0]["lease_expires_at"] = 1.0
        value["dispatch_queue"][0]["lease_expires_at"] = 1.0
        state.store(root).write(state.TREE, value)
        tree_mod.claim(root, "w2")
        handlers.handle(
            self.edit_payload(
                root, "w1", event_time=time.time(), node_id="n1"
            ),
            env(root),
        )
        ownership = state.read_json(root, "ownership.json") or {}
        self.assertNotIn("w1", ownership)
        out = handlers.handle(
            base_payload(
                root,
                "PreToolUse",
                agent_id="w2",
                agent_type="spec-loop:tree-worker",
                tool_name="Edit",
                tool_input={"file_path": "plugin/n1/x.py"},
            ),
            env(root),
        )
        self.assertEqual(out, {})

    def test_expired_lease_is_not_refreshed(self):
        root = self.make_tree()
        tree_mod.claim(root, "w1")
        value = state.read_json(root, state.TREE)
        value["nodes"][0]["lease_expires_at"] = 1.0
        value["dispatch_queue"][0]["lease_expires_at"] = 1.0
        state.store(root).write(state.TREE, value)
        handlers.handle(
            self.edit_payload(
                root, "w1", event_time=time.time(), node_id="n1"
            ),
            env(root),
        )
        value = state.read_json(root, state.TREE)
        self.assertEqual(value["nodes"][0]["lease_expires_at"], 1.0)
        self.assertEqual(
            tree_mod.status(root)["lease_expired"], ["n1"]
        )

    def test_invalid_event_time_falls_back(self):
        root = self.make_tree()
        tree_mod.claim(root, "w1")
        payload = self.edit_payload(
            root, "w1", event_time=10 ** 400, node_id="n1"
        )
        handlers.handle(payload, env(root))
        edit = next(
            item
            for item in reversed(state.read_evidence(root))
            if item.get("kind") == "edit"
        )
        self.assertTrue(math.isfinite(edit["timestamp"]))
        self.assertLessEqual(edit["timestamp"], time.time() + 1)

    def test_edit_refreshes_lease(self):
        root = self.make_tree()
        tree_mod.claim(root, "w1")
        value = state.read_json(root, state.TREE)
        value["nodes"][0]["lease_expires_at"] = time.time() + 1
        value["dispatch_queue"][0]["lease_expires_at"] = time.time() + 1
        state.store(root).write(state.TREE, value)
        handlers.handle(
            self.edit_payload(root, "w1", event_time=time.time(), node_id="n1"),
            env(root),
        )
        value = state.read_json(root, state.TREE)
        self.assertGreater(
            value["nodes"][0]["lease_expires_at"],
            time.time() + tree_mod.LEASE_SECONDS - 5,
        )

    def test_expired_lease_worker_edit_denied(self):
        root = self.make_tree()
        tree_mod.claim(root, "w1")
        value = state.read_json(root, state.TREE)
        value["nodes"][0]["lease_expires_at"] = 1.0
        value["dispatch_queue"][0]["lease_expires_at"] = 1.0
        state.store(root).write(state.TREE, value)
        out = handlers.handle(
            base_payload(
                root,
                "PreToolUse",
                agent_id="w1",
                agent_type="spec-loop:tree-worker",
                tool_name="Edit",
                tool_input={"file_path": "plugin/n1/x.py"},
            ),
            env(root),
        )
        self.assertTrue(is_deny(out))
        self.assertIn("租约", deny_reason(out))

    def test_attempts_cap_blocks_node(self):
        root = self.make_tree()
        value = state.read_json(root, state.TREE)
        value["nodes"][0]["attempts"] = tree_mod.MAX_ATTEMPTS
        state.store(root).write(state.TREE, value)
        self.assertEqual(
            tree_mod.status(root)["attempts_exhausted"], ["n1"]
        )
        self.assertIsNone(tree_mod.claim(root, "w1"))
        value = state.read_json(root, state.TREE)
        self.assertEqual(value["nodes"][0]["status"], "blocked")
        self.assertEqual(
            value["nodes"][0]["blocked_reason"], "attempts exhausted"
        )
        self.assertEqual(
            tree_mod.status(root)["attempts_exhausted"], ["n1"]
        )
        audit = tree_mod.audit(root, session_id="s")
        self.assertEqual(audit["result"], "fail", audit)

    def test_cli_tree_reclaim(self):
        root = self.make_tree()
        tree_mod.claim(root, "w1")
        value = state.read_json(root, state.TREE)
        value["nodes"][0]["lease_expires_at"] = 1.0
        value["dispatch_queue"][0]["lease_expires_at"] = 1.0
        state.store(root).write(state.TREE, value)
        code, out, err = cli_call(root, ["tree", "reclaim", "--json"])
        self.assertEqual(code, 0, err)
        result = json.loads(out)
        self.assertEqual(result["reclaimed"], ["n1"])
        self.assertEqual(result["agents"], ["w1"])
        value = state.read_json(root, state.TREE)
        self.assertEqual(value["nodes"][0]["status"], "pending")
        self.assertFalse(
            any(
                item.get("agent_id") == "w1"
                for item in value["dispatch_queue"]
            )
        )

    def test_cli_reclaim_live_lease_is_noop(self):
        root = self.make_tree()
        tree_mod.claim(root, "w1")
        before = (state_dir(root) / "tree.json").read_bytes()
        code, out, err = cli_call(root, ["tree", "reclaim", "--json"])
        self.assertEqual(code, 0, err)
        result = json.loads(out)
        self.assertEqual(result["reclaimed"], [])
        self.assertEqual(result["agents"], [])
        self.assertEqual(
            (state_dir(root) / "tree.json").read_bytes(), before
        )

    def test_reclaim_running_node_without_entry(self):
        root = self.make_tree()
        tree_mod.claim(root, "w1")
        value = state.read_json(root, state.TREE)
        value["nodes"][0]["lease_expires_at"] = 1.0
        value["dispatch_queue"] = []
        state.store(root).write(state.TREE, value)
        result = tree_mod.reclaim(root, session_id="s")
        self.assertEqual(result["reclaimed"], ["n1"])
        value = state.read_json(root, state.TREE)
        self.assertEqual(value["nodes"][0]["status"], "pending")

    def test_drain_budgets_increased(self):
        self.assertGreaterEqual(runtime.DRAINS["SubagentStop"], 4.0)
        self.assertGreaterEqual(runtime.DRAINS["Stop"], 6.0)
        allowances = {"Stop": 10.0}
        for event, timeout in runtime.TIMEOUTS.items():
            if event == "PreToolUse":
                continue
            wait = runtime.WAITS.get(event, 0.0)
            if event not in runtime.DRAINS:
                self.assertLess(wait + 1, timeout, event)
                continue
            self.assertLess(
                wait + runtime.DRAINS[event] + allowances.get(event, 5.0),
                timeout,
                event,
            )


if __name__ == "__main__":
    unittest.main()
