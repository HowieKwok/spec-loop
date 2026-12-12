"""P1 状态存储：原子写、JSONL、跨进程锁。"""

import json
import os
import pathlib
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugin" / "scripts"))

from spec_loop import store as store_mod  # noqa: E402
from spec_loop.store import Store  # noqa: E402


class StoreTest(unittest.TestCase):
    def test_write_read_and_no_temp_left(self):
        with tempfile.TemporaryDirectory() as d:
            store = Store(d)
            store.write("state.json", {"a": 1})
            self.assertEqual(store.read("state.json"), {"a": 1})
            leftovers = [p for p in pathlib.Path(d).iterdir() if p.suffix == ".tmp"]
            self.assertEqual(leftovers, [])

    def test_missing_or_invalid_returns_default(self):
        with tempfile.TemporaryDirectory() as d:
            store = Store(d)
            self.assertEqual(store.read("missing.json", {"x": 2}), {"x": 2})
            pathlib.Path(d, "bad.json").write_text("{not json", encoding="utf-8")
            self.assertIsNone(store.read("bad.json"))

    def test_append_and_read_lines(self):
        with tempfile.TemporaryDirectory() as d:
            store = Store(d)
            store.append("events.jsonl", {"n": 1})
            store.append("events.jsonl", {"n": 2})
            self.assertEqual([r["n"] for r in store.read_lines("events.jsonl")], [1, 2])
            self.assertEqual([r["n"] for r in store.read_lines("events.jsonl", limit=1)], [2])

    def test_lock_is_exclusive_across_processes(self):
        with tempfile.TemporaryDirectory() as d:
            store = Store(d)
            ready = pathlib.Path(d, "ready")
            scripts = str(ROOT / "plugin" / "scripts")
            holder = f"""
import pathlib, sys, time
sys.path.insert(0, {scripts!r})
from spec_loop.store import Store
s = Store({d!r})
with s.locked("state", timeout=5.0) as got:
    pathlib.Path({str(ready)!r}).write_text("1" if got else "0")
    time.sleep(1.0)
"""
            proc = subprocess.Popen([sys.executable, "-c", holder])
            try:
                deadline = time.time() + 5
                while not ready.exists() and time.time() < deadline:
                    time.sleep(0.02)
                self.assertTrue(ready.exists(), "holder did not take the lock")
                with store.locked("state", timeout=0.2) as got:
                    self.assertFalse(got, "second lock should time out")
            finally:
                proc.wait(timeout=10)

    def test_lock_released_after_context(self):
        with tempfile.TemporaryDirectory() as d:
            store = Store(d)
            with store.locked("state", timeout=1.0) as got:
                self.assertTrue(got)
            with store.locked("state", timeout=1.0) as got:
                self.assertTrue(got)

    @unittest.skipIf(os.name == "nt", "POSIX modes only")
    def test_permissions(self):
        with tempfile.TemporaryDirectory() as d:
            os.chmod(d, 0o755)
            store = Store(d)
            store.write("state.json", {"a": 1})
            self.assertEqual(stat.S_IMODE(os.stat(d).st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(os.stat(pathlib.Path(d, "state.json")).st_mode), 0o600)
            with store.locked("state", timeout=1.0) as got:
                self.assertTrue(got)
                lock = pathlib.Path(d, ".state.lock")
                self.assertEqual(stat.S_IMODE(os.stat(lock).st_mode), 0o600)

    def test_windows_replace_retries_permission_error(self):
        with mock.patch.object(store_mod, "_WINDOWS", True), mock.patch.object(
            store_mod.time, "sleep", lambda _delay: None
        ), mock.patch.object(
            store_mod.os, "replace", side_effect=[PermissionError, PermissionError, None]
        ) as replace:
            store_mod.replace("a", "b")
        self.assertEqual(replace.call_count, 3)

    def test_concurrent_writers_leave_valid_json(self):
        with tempfile.TemporaryDirectory() as d:
            scripts = str(ROOT / "plugin" / "scripts")
            code = """
import sys
sys.path.insert(0, {scripts!r})
from spec_loop.store import Store
Store({d!r}).write("state.json", {{"n": int(sys.argv[1])}})
""".format(scripts=scripts, d=d)
            procs = [
                subprocess.Popen([sys.executable, "-c", code, str(n)]) for n in (1, 2)
            ]
            for proc in procs:
                proc.wait(timeout=10)
            value = Store(d).read("state.json")
            self.assertIn(value["n"], (1, 2))
            leftovers = [p for p in pathlib.Path(d).iterdir() if p.suffix == ".tmp"]
            self.assertEqual(leftovers, [])


if __name__ == "__main__":
    unittest.main()
