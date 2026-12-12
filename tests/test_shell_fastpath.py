"""P1 Shell 快速路径：无 mode 不启动 Python；有 mode 才交给 Python。"""

import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SH_HOOK = ROOT / "plugin" / "scripts" / "spec-loop-hook"


def fake_repo(root: pathlib.Path) -> None:
    (root / ".git").mkdir()
    (root / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")


def wrapper(path: pathlib.Path) -> None:
    path.write_text(
        "#!/bin/sh\n"
        'echo ran >> "$MARKER"\n'
        "cat >/dev/null\n"
        "printf '{}\\n'\n",
        encoding="utf-8",
    )
    path.chmod(0o755)


@unittest.skipUnless(shutil.which("sh"), "sh not available")
class ShellFastPathTest(unittest.TestCase):
    def run_hook(self, project, env_extra):
        env = dict(os.environ)
        env.pop("SPEC_LOOP_DISABLE", None)
        env["SPEC_LOOP_HOME"] = str(pathlib.Path(project) / "home")
        env.update(env_extra)
        return subprocess.run(
            ["sh", str(SH_HOOK)],
            input=b'{"hook_event_name":"SessionStart"}\n',
            capture_output=True,
            timeout=30,
            env=env,
            cwd=str(project),
        )

    def test_no_mode_skips_python(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            fake_repo(root)
            mark = root / "ran"
            py = root / "fake-python"
            wrapper(py)
            proc = self.run_hook(
                root,
                {
                    "CLAUDE_PROJECT_DIR": str(root),
                    "SPEC_LOOP_PYTHON": str(py),
                    "MARKER": str(mark),
                },
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(json.loads(proc.stdout.decode("utf-8")), {})
            self.assertFalse(mark.exists(), "fast path must not start Python")

    def test_active_mode_runs_python(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            fake_repo(root)
            state = root / ".claude" / "state" / "spec-loop"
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
            mark = root / "ran"
            py = root / "fake-python"
            wrapper(py)
            proc = self.run_hook(
                root,
                {
                    "CLAUDE_PROJECT_DIR": str(root),
                    "SPEC_LOOP_PYTHON": str(py),
                    "MARKER": str(mark),
                },
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(json.loads(proc.stdout.decode("utf-8")), {})
            self.assertTrue(mark.exists(), "active mode must start Python")

    def test_active_mode_from_subdir_runs_python(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            fake_repo(root)
            sub = root / "a" / "b"
            sub.mkdir(parents=True)
            state = root / ".claude" / "state" / "spec-loop"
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
            mark = root / "ran"
            py = root / "fake-python"
            wrapper(py)
            proc = self.run_hook(
                sub,
                {
                    "CLAUDE_PROJECT_DIR": str(sub),
                    "SPEC_LOOP_PYTHON": str(py),
                    "MARKER": str(mark),
                },
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertTrue(mark.exists(), "subdir should walk up to the mode")

    def test_disable_skips_python(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            fake_repo(root)
            state = root / ".claude" / "state" / "spec-loop"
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
            mark = root / "ran"
            py = root / "fake-python"
            wrapper(py)
            proc = self.run_hook(
                root,
                {
                    "CLAUDE_PROJECT_DIR": str(root),
                    "SPEC_LOOP_PYTHON": str(py),
                    "SPEC_LOOP_DISABLE": "1",
                    "MARKER": str(mark),
                },
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(json.loads(proc.stdout.decode("utf-8")), {})
            self.assertFalse(mark.exists())


if __name__ == "__main__":
    unittest.main()
