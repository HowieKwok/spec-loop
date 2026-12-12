"""P2a CLI 启动器：spec-loop status 走通真实 shell 入口。"""

import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
CLI = ROOT / "plugin" / "scripts" / "spec-loop"


@unittest.skipUnless(shutil.which("sh"), "sh not available")
class CliLauncherTest(unittest.TestCase):
    def test_status_json_from_launcher(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            (root / ".git").mkdir()
            (root / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
            env = dict(os.environ)
            env["SPEC_LOOP_HOME"] = str(root / "home")
            proc = subprocess.run(
                [shutil.which("sh"), str(CLI)] + status_json_args(root),
                capture_output=True,
                timeout=30,
                env=env,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(json.loads(proc.stdout.decode("utf-8"))["active"], False)


def status_json_args(root):
    return ["--cwd", str(root), "status", "--json"]


if __name__ == "__main__":
    unittest.main()
