"""P1 运行时锁+队列集成：PostToolUse 入队、持锁者排空、超时不变式。"""

import json
import pathlib
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugin" / "scripts"))

from spec_loop import runtime  # noqa: E402
from spec_loop.paths import state_dir  # noqa: E402
from spec_loop.queue import enqueue  # noqa: E402
from spec_loop.store import Store  # noqa: E402


def setup_repo(root: pathlib.Path):
    (root / ".git").mkdir()
    (root / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    state = state_dir(root)
    state.mkdir(parents=True)
    (state / "mode.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "active": True,
                "project_root": str(root),
                "updated_at": time.time(),
                "session_id": None,
            }
        ),
        encoding="utf-8",
    )
    return state


class RuntimeQueueTest(unittest.TestCase):
    def test_post_tool_use_enqueues_when_locked(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            state = setup_repo(root)
            env = {"CLAUDE_PROJECT_DIR": str(root), "SPEC_LOOP_HOME": d}
            seen = []
            with mock.patch.dict(runtime.WAITS, {"PostToolUse": 0.1}):
                with Store(state).locked("state", timeout=5.0) as got:
                    self.assertTrue(got)
                    out = runtime.process(
                        {"hook_event_name": "PostToolUse", "n": 1},
                        env,
                        handler=lambda p: seen.append(p["n"]),
                    )
                    self.assertEqual(out, {})
                    self.assertEqual(seen, [])
                queue = state / "queue"
                self.assertEqual(len(list(queue.glob("*.json"))), 1)
                runtime.process(
                    {"hook_event_name": "PostToolUse", "n": 2},
                    env,
                    handler=lambda p: seen.append(p["n"]),
                )
            self.assertEqual(seen, [1, 2])
            self.assertEqual(list((state / "queue").glob("*.json")), [])

    def test_post_tool_use_failure_enqueues_when_locked(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            state = setup_repo(root)
            env = {"CLAUDE_PROJECT_DIR": str(root), "SPEC_LOOP_HOME": d}
            seen = []
            with mock.patch.dict(runtime.WAITS, {"PostToolUseFailure": 0.1}):
                with Store(state).locked("state", timeout=5.0) as got:
                    self.assertTrue(got)
                    runtime.process(
                        {"hook_event_name": "PostToolUseFailure", "n": 1},
                        env,
                        handler=lambda p: seen.append(p["n"]),
                    )
                self.assertEqual(len(list((state / "queue").glob("*.json"))), 1)
                runtime.process(
                    {"hook_event_name": "PostToolUseFailure", "n": 2},
                    env,
                    handler=lambda p: seen.append(p["n"]),
                )
            self.assertEqual(seen, [1, 2])

    def test_subagent_stop_drains_queued_post_use(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            state = setup_repo(root)
            env = {"CLAUDE_PROJECT_DIR": str(root), "SPEC_LOOP_HOME": d}
            from spec_loop.queue import enqueue

            self.assertTrue(enqueue(str(state / "queue"), {"hook_event_name": "PostToolUse", "n": 1}))
            seen = []
            runtime.process(
                {"hook_event_name": "SubagentStop", "n": 9},
                env,
                handler=lambda p: seen.append(p.get("n")),
            )
            self.assertEqual(seen, [1, 9])

    def test_stop_second_drain_catches_late_queue(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            state = setup_repo(root)
            env = {"CLAUDE_PROJECT_DIR": str(root), "SPEC_LOOP_HOME": d}
            from spec_loop.queue import enqueue

            seen = []

            def handler(payload):
                seen.append(payload.get("n"))
                if payload.get("hook_event_name") == "Stop":
                    enqueue(str(state / "queue"), {"hook_event_name": "PostToolUse", "n": 2})

            runtime.process({"hook_event_name": "Stop", "n": 1}, env, handler=handler)
            self.assertEqual(seen, [1, 2])
            self.assertEqual(list((state / "queue").glob("*.json")), [])

    def test_enqueue_failure_is_logged(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            state = setup_repo(root)
            env = {"CLAUDE_PROJECT_DIR": str(root), "SPEC_LOOP_HOME": d}
            with mock.patch.dict(runtime.WAITS, {"PostToolUse": 0.1}), mock.patch.object(
                runtime, "enqueue", return_value=False
            ):
                with Store(state).locked("state", timeout=5.0) as got:
                    self.assertTrue(got)
                    out = runtime.process({"hook_event_name": "PostToolUse"}, env)
            self.assertEqual(out, {})
            log = pathlib.Path(d, "errors.log").read_text(encoding="utf-8")
            self.assertIn("enqueue failed", log)

    def test_stop_drains_queued_post_use(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            state = setup_repo(root)
            env = {"CLAUDE_PROJECT_DIR": str(root), "SPEC_LOOP_HOME": d}
            from spec_loop.queue import enqueue

            self.assertTrue(enqueue(str(state / "queue"), {"hook_event_name": "PostToolUse", "n": 1}))
            seen = []
            runtime.process(
                {"hook_event_name": "Stop", "n": 9},
                env,
                handler=lambda p: seen.append(p.get("n")),
            )
            self.assertEqual(seen, [1, 9])

    def test_pre_tool_use_does_not_wait_for_lock(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            state = setup_repo(root)
            env = {"CLAUDE_PROJECT_DIR": str(root), "SPEC_LOOP_HOME": d}
            seen = []
            with Store(state).locked("state", timeout=5.0) as got:
                self.assertTrue(got)
                runtime.process(
                    {"hook_event_name": "PreToolUse", "n": 3},
                    env,
                    handler=lambda p: seen.append(p["n"]),
                )
            self.assertEqual(seen, [3])

    def test_non_queue_event_locked_returns_handler_context(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            state = setup_repo(root)
            env = {"CLAUDE_PROJECT_DIR": str(root), "SPEC_LOOP_HOME": d}
            seen = []
            with mock.patch.dict(runtime.WAITS, {"SessionStart": 0.1}):
                with Store(state).locked("state", timeout=5.0) as got:
                    self.assertTrue(got)
                    out = runtime.process(
                        {"hook_event_name": "SessionStart", "n": 4},
                        env,
                        handler=lambda p: seen.append(p["n"]),
                    )
            self.assertEqual(out, {})
            self.assertEqual(seen, [4])

    def test_freeze_is_applied_before_enqueue(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            state = setup_repo(root)
            env = {"CLAUDE_PROJECT_DIR": str(root), "SPEC_LOOP_HOME": d}
            with mock.patch.dict(runtime.WAITS, {"PostToolUse": 0.1}):
                with Store(state).locked("state", timeout=5.0) as got:
                    self.assertTrue(got)
                    out = runtime.process(
                        {"hook_event_name": "PostToolUse", "n": 1},
                        env,
                        handler=lambda p: None,
                        freeze=lambda p: dict(p, frozen=True),
                    )
                    self.assertEqual(out, {})
            queued = list((state / "queue").glob("*.json"))
            self.assertEqual(len(queued), 1)
            payload = json.loads(queued[0].read_text(encoding="utf-8"))
            self.assertTrue(payload.get("frozen"))

    def test_session_start_other_session_calls_handler(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            state = setup_repo(root)
            (state / "mode.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "active": True,
                        "project_root": str(root),
                        "updated_at": time.time(),
                        "session_id": "other",
                    }
                ),
                encoding="utf-8",
            )
            env = {"CLAUDE_PROJECT_DIR": str(root), "SPEC_LOOP_HOME": d}
            seen = []
            out = runtime.process(
                {"hook_event_name": "SessionStart", "session_id": "s"},
                env,
                handler=lambda p: seen.append(p) or {},
            )
            self.assertEqual(out, {})
            self.assertEqual(len(seen), 1)

    def test_lock_timeout_session_start_reaches_handler_with_flag(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            state = setup_repo(root)
            env = {"CLAUDE_PROJECT_DIR": str(root), "SPEC_LOOP_HOME": d}
            seen = []
            with mock.patch.dict(runtime.WAITS, {"SessionStart": 0.1}):
                with Store(state).locked("state", timeout=5.0) as got:
                    self.assertTrue(got)
                    out = runtime.process(
                        {"hook_event_name": "SessionStart", "session_id": "s"},
                        env,
                        handler=lambda p: seen.append(p) or {"marker": True},
                    )
            self.assertEqual(out, {"marker": True})
            self.assertTrue(seen and seen[0].get("_spec_loop_lock_timeout"))

    def test_lock_timeout_stop_reaches_handler_with_flag(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            state = setup_repo(root)
            env = {"CLAUDE_PROJECT_DIR": str(root), "SPEC_LOOP_HOME": d}
            seen = []
            with mock.patch.dict(runtime.WAITS, {"Stop": 0.1}):
                with Store(state).locked("state", timeout=5.0) as got:
                    self.assertTrue(got)
                    out = runtime.process(
                        {"hook_event_name": "Stop", "session_id": "s"},
                        env,
                        handler=lambda p: seen.append(p) or {"decision": "block", "reason": "x"},
                    )
            self.assertEqual(out["decision"], "block")
            self.assertTrue(seen and seen[0].get("_spec_loop_lock_timeout"))

    def test_drain_budget_exhausted_is_logged(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            state = setup_repo(root)
            env = {"CLAUDE_PROJECT_DIR": str(root), "SPEC_LOOP_HOME": d}
            enqueue(
                str(state / "queue"),
                {"hook_event_name": "PostToolUse", "n": 1},
            )
            seen = []
            with mock.patch.dict(runtime.DRAINS, {"PostToolUse": 0.0}):
                runtime.process(
                    {"hook_event_name": "PostToolUse", "n": 2},
                    env,
                    handler=lambda p: seen.append(p["n"]),
                )
            self.assertEqual(seen, [2])
            log = pathlib.Path(d, "errors.log").read_text(encoding="utf-8")
            self.assertIn("DRAIN_BUDGET", log)
            self.assertEqual(log.count("DRAIN_BUDGET"), 1)

    def test_wait_drain_timeout_invariant(self):
        for event, timeout in runtime.TIMEOUTS.items():
            if event == "PreToolUse":
                self.assertLess(1, timeout)
                continue
            wait = runtime.WAITS.get(event, 0.0)
            if event not in runtime.DRAINS:
                self.assertLess(wait + 1, timeout, event)
                continue
            allowance = 10.0 if event == "Stop" else 5.0
            self.assertLess(
                wait + runtime.DRAINS[event] + allowance, timeout, event
            )


if __name__ == "__main__":
    unittest.main()
