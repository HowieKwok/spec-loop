"""M2a 审查遗留回归：共享排空预算、非法租约回收与相关 minor。"""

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
from spec_loop import handlers, runtime, state, tree as tree_mod  # noqa: E402
from spec_loop.paths import state_dir  # noqa: E402

_MISSING = object()


def tree_node(node_id="n1", covers=("A1", "A2")):
    return {
        "id": node_id,
        "parent": None,
        "covers": list(covers),
        "allowed_paths": ["plugin/%s/**" % node_id],
    }


class M2AFixTest(unittest.TestCase):
    def make_tree(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = pathlib.Path(temporary.name)
        setup_task(root, kind="tree")
        tree_mod.init(
            root,
            {"nodes": [tree_node()], "edges": []},
            session_id="s",
        )
        return root

    def set_lease(
        self,
        root,
        node_lease=_MISSING,
        entry_lease=_MISSING,
        claimed_at=_MISSING,
    ):
        value = state.read_json(root, state.TREE)
        node = value["nodes"][0]
        entry = value["dispatch_queue"][0]
        for target, key, value_item in (
            (node, "lease_expires_at", node_lease),
            (entry, "lease_expires_at", entry_lease),
            (entry, "claimed_at", claimed_at),
        ):
            if value_item is _MISSING:
                target.pop(key, None)
            else:
                target[key] = value_item
        state.store(root).write(state.TREE, value)

    # A1：排空预算与 Stop 超时

    def test_stop_timeout_is_40_and_manifest_matches(self):
        self.assertEqual(runtime.TIMEOUTS["Stop"], 40.0)
        hooks = json.loads(
            (ROOT / "plugin" / "hooks" / "hooks.json").read_text(encoding="utf-8")
        )["hooks"]
        for group in hooks["Stop"]:
            for hook in group["hooks"]:
                self.assertEqual(hook["timeout"], 40)

    def test_drain_pair_shares_one_deadline(self):
        root = self.make_tree()
        events = ("Stop", "SubagentStop", "PostToolUse", "PostToolUseFailure")
        for event in events:
            with self.subTest(event=event):
                calls = []

                def fake_drain(
                    queue_dir,
                    handler,
                    max_events=200,
                    budget=5.0,
                    on_error=None,
                ):
                    calls.append((time.monotonic(), float(budget)))
                    return 0

                def slow_handler(_payload):
                    time.sleep(0.2)
                    return {}

                with mock.patch.object(runtime, "drain", side_effect=fake_drain):
                    with mock.patch.dict(runtime.WAITS, {event: 0.5}):
                        with mock.patch.dict(runtime.DRAINS, {event: 0.4}):
                            runtime.process(
                                base_payload(root, event, session="s"),
                                env(root),
                                handler=slow_handler,
                            )
                self.assertEqual(len(calls), 2, event)
                anchor = calls[0][0]
                for at, budget in calls:
                    self.assertLessEqual(
                        at + budget, anchor + 0.45, event
                    )

    def test_drain_pair_still_drains_when_handler_raises(self):
        root = self.make_tree()
        calls = []

        def fake_drain(
            queue_dir,
            handler,
            max_events=200,
            budget=5.0,
            on_error=None,
        ):
            calls.append((time.monotonic(), float(budget)))
            return 0

        def boom(_payload):
            time.sleep(0.2)
            raise RuntimeError("boom")

        with mock.patch.object(runtime, "drain", side_effect=fake_drain):
            with mock.patch.dict(runtime.WAITS, {"Stop": 0.5}):
                with mock.patch.dict(runtime.DRAINS, {"Stop": 0.4}):
                    with self.assertRaises(RuntimeError):
                        runtime.process(
                            base_payload(root, "Stop", session="s"),
                            env(root),
                            handler=boom,
                        )
        self.assertEqual(len(calls), 2)
        anchor = calls[0][0]
        for at, budget in calls:
            self.assertLessEqual(at + budget, anchor + 0.45)

    def test_timeout_invariant_uses_single_drain_budget(self):
        allowances = {"Stop": 10.0}
        for event in runtime.DRAINS:
            timeout = runtime.TIMEOUTS[event]
            wait = runtime.WAITS.get(event, 0.0)
            drain = runtime.DRAINS.get(event, 0.0)
            self.assertLess(
                wait + drain + allowances.get(event, 5.0), timeout, event
            )

    # A2/A3：非法与缺失租约

    def test_invalid_lease_is_visible_reclaimable_and_reclaimable(self):
        for bad in (float("nan"), float("inf"), None):
            with self.subTest(lease=repr(bad)):
                root = self.make_tree()
                tree_mod.claim(root, "w1")
                self.set_lease(
                    root,
                    node_lease=bad,
                    entry_lease=bad,
                    claimed_at=_MISSING,
                )
                self.assertEqual(tree_mod.status(root)["lease_expired"], ["n1"])
                self.assertEqual(
                    tree_mod.reclaim(root, session_id="s")["reclaimed"], ["n1"]
                )
                value = state.read_json(root, state.TREE)
                self.assertEqual(value["nodes"][0]["status"], "pending")
                self.assertNotIn("lease_expires_at", value["nodes"][0])
                claimed = tree_mod.claim(root, "w2")
                self.assertEqual(claimed["id"], "n1")
                self.assertTrue(math.isfinite(claimed["lease_expires_at"]))

    def test_explicit_invalid_lease_does_not_fall_back_to_entry(self):
        root = self.make_tree()
        tree_mod.claim(root, "w1")
        now = time.time()
        self.set_lease(
            root,
            node_lease=float("nan"),
            entry_lease=now + 1000,
            claimed_at=now,
        )
        self.assertEqual(tree_mod.status(root)["lease_expired"], ["n1"])
        self.assertFalse(tree_mod.refresh_lease(root, "n1", "w1"))

    def test_entry_lease_fallback_allows_refresh(self):
        root = self.make_tree()
        tree_mod.claim(root, "w1")
        now = time.time()
        self.set_lease(
            root,
            node_lease=_MISSING,
            entry_lease=now + 1000,
            claimed_at=now - tree_mod.LEASE_SECONDS - 5,
        )
        self.assertEqual(tree_mod.status(root)["lease_expired"], [])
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
        self.assertEqual(out, {})
        self.assertTrue(tree_mod.refresh_lease(root, "n1", "w1"))
        value = state.read_json(root, state.TREE)
        self.assertGreater(value["nodes"][0]["lease_expires_at"], now)

    def test_entry_lease_invalid_or_expired_blocks_refresh(self):
        for bad in (float("nan"), float("inf"), 1.0):
            with self.subTest(entry_lease=repr(bad)):
                root = self.make_tree()
                tree_mod.claim(root, "w1")
                self.set_lease(
                    root,
                    node_lease=_MISSING,
                    entry_lease=bad,
                    claimed_at=time.time(),
                )
                self.assertEqual(tree_mod.status(root)["lease_expired"], ["n1"])
                self.assertFalse(tree_mod.refresh_lease(root, "n1", "w1"))

    def test_missing_lease_falls_back_to_claimed_at(self):
        root = self.make_tree()
        tree_mod.claim(root, "w1")
        self.set_lease(
            root,
            node_lease=_MISSING,
            entry_lease=_MISSING,
            claimed_at=time.time() - tree_mod.LEASE_SECONDS - 5,
        )
        self.assertEqual(tree_mod.status(root)["lease_expired"], ["n1"])
        self.assertEqual(
            tree_mod.reclaim(root, session_id="s")["reclaimed"], ["n1"]
        )

    def test_live_claimed_at_fallback_not_reclaimed(self):
        root = self.make_tree()
        tree_mod.claim(root, "w1")
        self.set_lease(
            root,
            node_lease=_MISSING,
            entry_lease=_MISSING,
            claimed_at=time.time(),
        )
        self.assertEqual(tree_mod.status(root)["lease_expired"], [])
        self.assertEqual(tree_mod.reclaim(root, session_id="s")["reclaimed"], [])

    # A4：worker 判定、ownership、attempts、DRAIN 日志

    def test_worker_rejects_legacy_expired_claimed_at(self):
        root = self.make_tree()
        tree_mod.claim(root, "w1")
        self.set_lease(
            root,
            node_lease=_MISSING,
            entry_lease=_MISSING,
            claimed_at=time.time() - tree_mod.LEASE_SECONDS - 5,
        )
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
        self.assertTrue(is_deny(out), out)
        self.assertIn("租约", deny_reason(out))

    def test_worker_without_binding_does_not_write_ownership(self):
        root = self.make_tree()
        tree_mod.claim(root, "w2")
        payload = base_payload(
            root,
            "PostToolUse",
            agent_id="w1",
            agent_type="spec-loop:tree-worker",
            tool_name="Write",
            tool_input={"file_path": "plugin/n1/x.py"},
        )
        payload["_spec_loop_node_id"] = None
        payload["_spec_loop_event_time"] = time.time()
        handlers.handle(payload, env(root))
        ownership = state.read_json(root, "ownership.json") or {}
        self.assertNotIn("w1", ownership)

    def test_reclaim_marks_attempts_exhausted_blocked(self):
        root = self.make_tree()
        tree_mod.claim(root, "w1")
        value = state.read_json(root, state.TREE)
        value["nodes"][0]["attempts"] = tree_mod.MAX_ATTEMPTS
        value["nodes"][0]["lease_expires_at"] = 1.0
        value["dispatch_queue"][0]["lease_expires_at"] = 1.0
        state.store(root).write(state.TREE, value)
        self.assertEqual(
            tree_mod.reclaim(root, session_id="s")["reclaimed"], ["n1"]
        )
        value = state.read_json(root, state.TREE)
        self.assertEqual(value["nodes"][0]["status"], "blocked")
        self.assertEqual(value["nodes"][0]["blocked_reason"], "attempts exhausted")

    def test_reclaim_without_entry_marks_attempts_exhausted(self):
        root = self.make_tree()
        tree_mod.claim(root, "w1")
        value = state.read_json(root, state.TREE)
        value["nodes"][0]["attempts"] = tree_mod.MAX_ATTEMPTS
        value["nodes"][0]["lease_expires_at"] = 1.0
        value["dispatch_queue"] = []
        state.store(root).write(state.TREE, value)
        self.assertEqual(
            tree_mod.reclaim(root, session_id="s")["reclaimed"], ["n1"]
        )
        value = state.read_json(root, state.TREE)
        self.assertEqual(value["nodes"][0]["status"], "blocked")
        self.assertEqual(value["nodes"][0]["blocked_reason"], "attempts exhausted")

    def test_missing_queue_dir_is_not_logged(self):
        root = self.make_tree()
        queue_dir = str(state_dir(root) / "queue")
        runtime._drain_with_budget(
            queue_dir, lambda _payload: None, 0.05, env(root), "Stop"
        )
        log_path = pathlib.Path(env(root)["SPEC_LOOP_HOME"]) / "errors.log"
        self.assertFalse(log_path.exists())

    def test_drain_logs_unreadable_queue(self):
        root = self.make_tree()
        queue_dir = str(state_dir(root) / "queue")
        with mock.patch.object(runtime.os, "listdir", side_effect=OSError("boom")):
            runtime._drain_with_budget(
                queue_dir, lambda _payload: None, 0.05, env(root), "Stop"
            )
        log = (pathlib.Path(env(root)["SPEC_LOOP_HOME"]) / "errors.log").read_text(
            encoding="utf-8"
        )
        self.assertIn("DRAIN_BUDGET Stop", log)
        self.assertIn("boom", log)

    def test_frozen_event_survives_reclaim_and_reclaim_finish(self):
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
        self.set_lease(root, node_lease=1.0, entry_lease=1.0, claimed_at=_MISSING)
        self.assertEqual(
            tree_mod.reclaim(root, session_id="s")["reclaimed"], ["n1"]
        )
        tree_mod.claim(root, "w2")
        tree_mod.finish(root, "w2", "done")
        tree_mod.finish(root, "w1", "done")
        value = state.read_json(root, state.TREE)
        self.assertEqual(value["nodes"][0]["status"], "done")
        runtime.process(
            frozen,
            env(root),
            handler=lambda item: handlers.handle(item, env(root)),
        )
        edit = next(
            item
            for item in reversed(state.read_evidence(root))
            if item.get("kind") == "edit"
        )
        self.assertEqual(edit["node_id"], "n1")
        self.assertEqual(edit["timestamp"], frozen["_spec_loop_event_time"])
        value = state.read_json(root, state.TREE)
        self.assertNotIn(edit["id"], value["nodes"][0]["evidence_ids"])


if __name__ == "__main__":
    unittest.main()
