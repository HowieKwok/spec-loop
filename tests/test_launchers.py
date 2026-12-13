"""P0 启动器：任意 stdin 都必须只输出一个 JSON 对象，并 fail-open 退出 0。"""

import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "plugin" / "scripts"
ENTRY = SCRIPTS / "spec_loop_hook.py"
SH_HOOK = SCRIPTS / "spec-loop-hook"
CMD_HOOK = SCRIPTS / "spec-loop-hook.cmd"


def run(argv, data, env=None, cwd=None):
    return subprocess.run(
        argv,
        input=data,
        capture_output=True,
        timeout=30,
        env=env,
        cwd=cwd,
    )


def isolated_env(workdir):
    """隔离宿主仓库的活跃任务状态，模拟无 mode 项目。"""
    env = dict(os.environ)
    env.pop("CLAUDE_PROJECT_DIR", None)
    env["PWD"] = str(workdir)
    return env


class PythonEntryTest(unittest.TestCase):
    def test_any_input_is_one_empty_json(self):
        cases = [b"", b"{}", b"not json", b"\xff\xfe", b'{"hook_event_name":"Stop"}']
        with tempfile.TemporaryDirectory() as d:
            env = isolated_env(d)
            env["SPEC_LOOP_HOME"] = d
            for data in cases:
                proc = run([sys.executable, str(ENTRY), "hook"], data, env=env, cwd=d)
                self.assertEqual(proc.returncode, 0, (data, proc.stderr))
                self.assertEqual(json.loads(proc.stdout.decode("utf-8")), {}, data)


@unittest.skipUnless(shutil.which("sh"), "sh not available")
class ShellLauncherTest(unittest.TestCase):
    def test_hook_launcher_returns_empty_json(self):
        with tempfile.TemporaryDirectory() as d:
            proc = run(
                ["sh", str(SH_HOOK)],
                b'{"hook_event_name":"SessionStart"}\n',
                env=isolated_env(d),
                cwd=d,
            )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout.decode("utf-8")), {})

    def test_no_python_still_returns_empty_json(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            (root / ".git").mkdir()
            (root / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
            state = root / ".claude" / "state" / "spec-loop"
            state.mkdir(parents=True)
            (state / "mode.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "active": True,
                        "project_root": str(root),
                        "updated_at": 0,
                        "session_id": None,
                    }
                ),
                encoding="utf-8",
            )
            env = dict(os.environ)
            env["PATH"] = "/nonexistent"
            env["CLAUDE_PROJECT_DIR"] = str(root)
            env["SPEC_LOOP_HOME"] = str(root / "home")
            sh = shutil.which("sh")
            proc = run([sh, str(SH_HOOK)], b'{"hook_event_name":"SessionStart"}\n', env=env)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(json.loads(proc.stdout.decode("utf-8")), {})


@unittest.skipUnless(os.name == "nt" and shutil.which("cmd"), "cmd.exe not available")
class CmdLauncherTest(unittest.TestCase):
    def test_cmd_file_is_ascii_and_crlf(self):
        data = CMD_HOOK.read_bytes()
        self.assertTrue(data.isascii(), "cmd launcher must be ASCII-only")
        self.assertIn(b"\r\n", data, "cmd launcher must use CRLF")

    def test_hook_launcher_returns_empty_json(self):
        with tempfile.TemporaryDirectory() as d:
            proc = run(
                ["cmd.exe", "/c", str(CMD_HOOK)],
                b'{"hook_event_name":"SessionStart"}\n',
                env=isolated_env(d),
                cwd=d,
            )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout.decode("utf-8")), {})

    def test_no_python_still_returns_empty_json(self):
        env = dict(os.environ)
        env["PATH"] = r"C:\Windows\System32"
        proc = run(["cmd.exe", "/c", str(CMD_HOOK)], b'{"hook_event_name":"SessionStart"}\n', env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout.decode("utf-8")), {})


if __name__ == "__main__":
    unittest.main()
