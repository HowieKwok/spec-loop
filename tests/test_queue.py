"""P1 队列：只有 PostToolUse 可入队；排空一次、按时间顺序、坏条目丢弃。"""

import json
import os
import pathlib
import stat
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugin" / "scripts"))

from spec_loop.queue import drain, enqueue, queueable  # noqa: E402


class QueueTest(unittest.TestCase):
    def test_queueable_events(self):
        self.assertTrue(queueable("PostToolUse"))
        self.assertTrue(queueable("PostToolUseFailure"))
        for event in ("Stop", "SubagentStop", "SessionStart", "PreToolUse"):
            self.assertFalse(queueable(event))

    def test_enqueue_then_drain_in_order(self):
        with tempfile.TemporaryDirectory() as d:
            for i in range(3):
                self.assertTrue(enqueue(d, {"n": i, "hook_event_name": "PostToolUse"}))
            seen = []
            count = drain(d, lambda p: seen.append(p["n"]), budget=2.0)
            self.assertEqual(count, 3)
            self.assertEqual(seen, [0, 1, 2])
            self.assertEqual(list(pathlib.Path(d).glob("*.json")), [])

    def test_bad_entry_is_removed(self):
        with tempfile.TemporaryDirectory() as d:
            pathlib.Path(d, "000.json").write_text("{bad", encoding="utf-8")
            self.assertTrue(enqueue(d, {"n": 1, "hook_event_name": "PostToolUse"}))
            seen = []
            count = drain(d, lambda p: seen.append(p["n"]), budget=2.0)
            self.assertEqual(count, 1)
            self.assertEqual(seen, [1])
            self.assertFalse(pathlib.Path(d, "000.json").exists())

    def test_handler_error_calls_on_error(self):
        with tempfile.TemporaryDirectory() as d:
            enqueue(d, {"n": 1, "hook_event_name": "PostToolUse"})
            errors = []

            def boom(_payload):
                raise RuntimeError("boom")

            count = drain(d, boom, budget=2.0, on_error=lambda: errors.append(1))
            self.assertEqual(count, 1)
            self.assertEqual(errors, [1])
            self.assertEqual(list(pathlib.Path(d).glob("*.json")), [])

    def test_max_events(self):
        with tempfile.TemporaryDirectory() as d:
            for i in range(5):
                enqueue(d, {"n": i, "hook_event_name": "PostToolUse"})
            seen = []
            count = drain(d, lambda p: seen.append(p["n"]), max_events=2, budget=2.0)
            self.assertEqual(count, 2)
            self.assertEqual(seen, [0, 1])

    @unittest.skipIf(os.name == "nt", "POSIX modes only")
    def test_permissions(self):
        with tempfile.TemporaryDirectory() as d:
            os.chmod(d, 0o755)
            enqueue(d, {"n": 1, "hook_event_name": "PostToolUse"})
            self.assertEqual(stat.S_IMODE(os.stat(d).st_mode), 0o700)
            files = list(pathlib.Path(d).glob("*.json"))
            self.assertEqual(len(files), 1)
            self.assertEqual(stat.S_IMODE(os.stat(files[0]).st_mode), 0o600)


if __name__ == "__main__":
    unittest.main()
