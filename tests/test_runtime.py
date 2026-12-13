"""P1 运行时：单 JSON、fail-open、kill switch、errors.log、mode no-op。"""

import contextlib
import importlib.util
import io
import json
import os
import pathlib
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugin" / "scripts"))

from spec_loop import runtime  # noqa: E402
from spec_loop.mode import is_active, read_mode  # noqa: E402
from spec_loop.paths import mode_path, state_dir  # noqa: E402


def fake_repo(root: pathlib.Path) -> None:
    (root / ".git").mkdir()
    (root / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")


def call(payload, env=None, raw=None):
    text = raw if raw is not None else json.dumps(payload)
    stdin = io.TextIOWrapper(io.BytesIO(text.encode("utf-8")), encoding="utf-8")
    out = io.StringIO()
    code = runtime.main(["hook"], stdin=stdin, stdout=out, env=env or {})
    return code, out.getvalue()


class RuntimeTest(unittest.TestCase):
    def test_empty_and_invalid_input_are_empty_json(self):
        with tempfile.TemporaryDirectory() as d:
            for raw in ("", "not json", "[]"):
                code, out = call({}, {"SPEC_LOOP_HOME": d}, raw=raw)
                self.assertEqual(code, 0)
                self.assertEqual(json.loads(out), {})

    def test_kill_switch_skips_handle(self):
        with mock.patch.object(runtime, "handle", side_effect=AssertionError("should not run")):
            code, out = call({"hook_event_name": "SessionStart"}, {"SPEC_LOOP_DISABLE": "1"})
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), {})

    def test_error_is_logged_and_fail_open(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(runtime, "handle", side_effect=RuntimeError("boom")):
                code, out = call({"hook_event_name": "SessionStart"}, {"SPEC_LOOP_HOME": d})
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out), {})
            log = pathlib.Path(d, "errors.log").read_text(encoding="utf-8")
            self.assertIn("RuntimeError", log)

    def test_no_mode_creates_no_project_state(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            fake_repo(root)
            code, out = call(
                {"hook_event_name": "SessionStart", "cwd": str(root)},
                {"CLAUDE_PROJECT_DIR": str(root), "SPEC_LOOP_HOME": d},
            )
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out), {})
            self.assertFalse(state_dir(root).exists())

    def test_active_mode_session_start_injects(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            fake_repo(root)
            state_dir(root).mkdir(parents=True)
            mode_path(root).write_text(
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
            code, out = call(
                {"hook_event_name": "SessionStart", "cwd": str(root)},
                {"CLAUDE_PROJECT_DIR": str(root), "SPEC_LOOP_HOME": d},
            )
            self.assertEqual(code, 0)
            result = json.loads(out)
            self.assertEqual(
                result["hookSpecificOutput"]["hookEventName"], "SessionStart"
            )
            self.assertIn("spec-loop", result["hookSpecificOutput"]["additionalContext"])

    def _mode(self, now, **overrides):
        base = {
            "schema_version": 1,
            "active": True,
            "project_root": "/root",
            "updated_at": now,
            "session_id": None,
        }
        base.update(overrides)
        return base

    def test_mode_active_and_expiry(self):
        now = 1000.0
        self.assertTrue(is_active(self._mode(now), "s", now=now, project_root="/root"))
        self.assertFalse(is_active(self._mode(now, active=False), "s", now=now))
        self.assertFalse(is_active(self._mode(now - 13 * 3600), "s", now=now))
        self.assertFalse(is_active(self._mode(now, session_id="other"), "s", now=now))

    def test_read_mode_missing_and_invalid(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            self.assertIsNone(read_mode(root))
            state_dir(root).mkdir(parents=True)
            mode_path(root).write_text("{bad", encoding="utf-8")
            self.assertIsNone(read_mode(root))

    def test_mode_strict_checks(self):
        now = 1000.0
        bad = [
            self._mode(now, active="false"),
            self._mode(now, schema_version=2),
            self._mode(now, schema_version=True),
            self._mode(now, schema_version=1.0),
            {k: v for k, v in self._mode(now).items() if k != "schema_version"},
            {k: v for k, v in self._mode(now).items() if k != "project_root"},
            {k: v for k, v in self._mode(now).items() if k != "updated_at"},
            self._mode(now, project_root="/other"),
            self._mode(now, expires_at=[]),
            self._mode(now, updated_at="bad"),
        ]
        for mode in bad:
            self.assertFalse(is_active(mode, "s", now=now, project_root="/root"), mode)
        self.assertTrue(
            is_active(self._mode(now - 13 * 3600, session_id="s"), "s", now=now)
        )

    def test_entry_fail_open_logs(self):
        script = ROOT / "plugin" / "scripts" / "spec_loop_hook.py"
        spec = importlib.util.spec_from_file_location("spec_loop_entry_test", script)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as d:
            env = {"SPEC_LOOP_HOME": d}
            old = dict(os.environ)
            os.environ.update(env)
            try:
                with mock.patch(
                    "sys.stdin", io.TextIOWrapper(io.BytesIO(b"{}"), encoding="utf-8")
                ), contextlib.redirect_stdout(io.StringIO()) as out:
                    code = module._fail_open()
            finally:
                os.environ.clear()
                os.environ.update(old)
            self.assertEqual(code, 0)
            self.assertEqual(out.getvalue(), "{}\n")
            log = pathlib.Path(d, "errors.log")
            self.assertTrue(log.exists())
            self.assertTrue(log.read_text(encoding="utf-8").strip())


if __name__ == "__main__":
    unittest.main()
