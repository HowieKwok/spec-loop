"""P2b1 真实 git E2E：复制 HEAD 归档 + .git，子进程跑 arm→contract→bundle→review。"""

import io
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugin" / "scripts"))

from spec_loop import fingerprint, state  # noqa: E402


def draft():
    return {
        "goal": "e2e",
        "acceptance": [
            {"id": "A1", "type": "positive", "given": "g", "expect": "e"},
            {"id": "A2", "type": "negative", "given": "g", "expect": "e"},
        ],
        "must_not_break": [],
        # 复制 .git 后部分文件只剩 stat 差异；允许 tests/ 以隔离该测试环境噪声。
        "allowed_paths": [
            "README.md",
            "plugin/scripts/spec_loop/**",
            ".gitattributes",
            ".gitignore",
            "LICENSE",
            "tests/**",
        ],
        "forbidden_paths": [],
        "test_commands": ["python -V"],
        "test_files": [],
        "test_files_may_change": False,
        "red_required": False,
        "verification_mode": "test",
        "review_required": True,
    }


class RealGitE2ETest(unittest.TestCase):
    def run_cli(self, dest, args, data=None):
        env = dict(os.environ)
        env["SPEC_LOOP_HOME"] = str(dest.parent / "home")
        env["CLAUDE_CODE_SESSION_ID"] = "e2e"
        return subprocess.run(
            [sys.executable, str(dest / "plugin/scripts/spec_loop_hook.py"), "cli", "--cwd", str(dest)] + args,
            input=data,
            text=True,
            capture_output=True,
            timeout=60,
            env=env,
        )

    def test_real_git_flow(self):
        if not shutil.which("git"):
            self.skipTest("git not available")
        if not (ROOT / ".git").exists():
            self.skipTest("source checkout has no .git")
        with tempfile.TemporaryDirectory() as d:
            base = pathlib.Path(d)
            dest = base / "repo"
            dest.mkdir()
            archive = subprocess.run(["git", "archive", "HEAD"], cwd=str(ROOT), capture_output=True, check=True)
            with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as tar:
                tar.extractall(dest)
            shutil.copytree(ROOT / ".git", dest / ".git")
            shutil.copytree(
                ROOT / "plugin" / "scripts" / "spec_loop",
                dest / "plugin" / "scripts" / "spec_loop",
                dirs_exist_ok=True,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
            )
            self.assertIn("_fence", (dest / "plugin/scripts/spec_loop/bundle.py").read_text(encoding="utf-8"))
            (dest / "README.md").write_text("e2e change\n", encoding="utf-8")

            arm = self.run_cli(dest, ["arm", "--goal", "e2e", "--allow-dirty", "--json"])
            self.assertEqual(arm.returncode, 0, arm.stderr)
            init = self.run_cli(
                dest, ["contract", "init", "--stdin-json"], data=json.dumps(draft())
            )
            self.assertEqual(init.returncode, 0, init.stderr)
            confirm = self.run_cli(dest, ["contract", "confirm", "--yes"])
            self.assertEqual(confirm.returncode, 0, confirm.stderr)

            fp = fingerprint.code_fingerprint(dest)
            state.store(dest).append(
                state.EVIDENCE,
                {
                    "id": "e2e-test",
                    "kind": "test",
                    "test_id": "python -V",
                    "command": "python -V",
                    "outcome": "pass",
                    "diff_sha256": fp["diff_sha256"],
                    "git_head": fp["git_head"],
                    "timestamp": time.time(),
                    "output_summary": "Python ok",
                },
            )
            bundle = self.run_cli(dest, ["bundle", "build"])
            self.assertEqual(bundle.returncode, 0, bundle.stderr)
            self.assertEqual(json.loads(bundle.stdout)["review"]["status"], "pending")

            pending = state.read_json(dest, state.REVIEW)
            review = base / "review.txt"
            review.write_text(
                "REVIEWED_BUNDLE_SHA256: %s\nfile:1 | a | b | c | minor\nVERDICT: PASS\n"
                % pending["bundle_sha256"],
                encoding="utf-8",
            )
            record = self.run_cli(dest, ["review", "record", "--file", str(review)])
            self.assertEqual(record.returncode, 0, record.stderr)
            self.assertEqual(json.loads(record.stdout)["status"], "pass")

            gate = self.run_cli(dest, ["gate", "--json"])
            self.assertEqual(gate.returncode, 0, gate.stderr)
            self.assertEqual(json.loads(gate.stdout)["result"], "pass")
            report = self.run_cli(dest, ["report", "build", "--json"])
            self.assertEqual(report.returncode, 0, report.stderr)
            report_path = pathlib.Path(json.loads(report.stdout)["path"])
            self.assertTrue(report_path.is_file())
            self.assertIn("## 验收对照", report_path.read_text(encoding="utf-8"))

            (dest / "outside.txt").write_text("out of scope\n", encoding="utf-8")
            blocked = self.run_cli(dest, ["gate", "--json"])
            self.assertEqual(blocked.returncode, 1, blocked.stderr)
            blocked_checks = {
                item["id"]: item for item in json.loads(blocked.stdout)["checks"]
            }
            self.assertEqual(blocked_checks["scope"]["status"], "fail")


if __name__ == "__main__":
    unittest.main()
