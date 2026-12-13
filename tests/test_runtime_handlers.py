"""P3 集成：runtime.handle 真实 handlers + 锁内 Stop/PostToolUse。"""

import json
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugin" / "scripts"))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from p3_support import base_payload, context_text, env, make_active  # noqa: E402
from spec_loop import handlers, runtime, state  # noqa: E402
from spec_loop.store import Store  # noqa: E402


class RuntimeHandlersTest(unittest.TestCase):
    def test_runtime_handle_stop_runs_gate_under_lock(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            _, _, fp = make_active(root)
            with mock.patch.object(
                handlers.gate.fingerprint,
                "code_fingerprint",
                lambda _root: dict(fp),
            ):
                out = runtime.handle(base_payload(root, "Stop"), env(root))
            self.assertEqual(out, {})
            self.assertEqual(state.read_json(root, state.GATE)["result"], "pass")

    def test_runtime_handle_post_edit_records_frozen_evidence(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            _, _, fp = make_active(root)
            payload = base_payload(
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
                handlers.fingerprint,
                "code_fingerprint",
                lambda _root: dict(fp),
            ):
                out = runtime.handle(payload, env(root))
            self.assertEqual(out, {})
            items = [item for item in state.read_evidence(root) if item.get("kind") == "edit"]
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["diff_sha256"], fp["diff_sha256"])

    def test_runtime_handle_session_start_other_session_hint(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_active(root)
            mode = state.read_mode(root)
            mode["session_id"] = "other"
            state.write_mode(root, mode)
            out = runtime.handle(
                base_payload(root, "SessionStart", session="s", source="startup"),
                env(root),
            )
            self.assertIn("takeover", context_text(out))

    def test_runtime_handle_queue_freeze_sanitizes_edit(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            _, _, fp = make_active(root)
            payload = base_payload(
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
                handlers.fingerprint,
                "code_fingerprint",
                lambda _root: dict(fp),
            ), mock.patch.dict(runtime.WAITS, {"PostToolUse": 0.1}):
                with Store(state.state_dir(root)).locked("state", timeout=5.0) as got:
                    self.assertTrue(got)
                    out = runtime.handle(payload, env(root))
                    self.assertEqual(out, {})
            queue = state.state_dir(root) / "queue"
            queued = list(queue.glob("*.json"))
            self.assertEqual(len(queued), 1)
            value = json.loads(queued[0].read_text(encoding="utf-8"))
            self.assertNotIn("content", value["tool_input"])
            self.assertNotIn("tool_response", value)
            self.assertTrue(value["_spec_loop_frozen"]["diff_sha256"])


if __name__ == "__main__":
    unittest.main()
