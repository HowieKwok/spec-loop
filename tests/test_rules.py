"""P1 规则分类：只读 git 白名单与写命令拒绝。"""

import pathlib
import sys
import unittest
from pathlib import Path

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugin" / "scripts"))

from spec_loop import gitread  # noqa: E402
from spec_loop.gitread import run_readonly, toplevel  # noqa: E402
from spec_loop.rules import classify_command, classify_git  # noqa: E402


class RulesTest(unittest.TestCase):
    def test_read_only_subcommands(self):
        for args in (
            ["status"],
            ["diff", "HEAD"],
            ["log", "--oneline", "-1"],
            ["show", "HEAD"],
            ["ls-files"],
            ["rev-parse", "--show-toplevel"],
            ["blame", "README.md"],
            ["grep", "spec"],
        ):
            self.assertEqual(classify_git(args), "read", args)

    def test_write_subcommands(self):
        for args in (
            ["add", "."],
            ["commit", "-m", "x"],
            ["apply", "patch.diff"],
            ["update-index", "--add", "x"],
            ["cherry-pick", "abc"],
            ["reset", "--hard"],
            ["checkout", "main"],
        ):
            self.assertEqual(classify_git(args), "write", args)

    def test_global_options_are_skipped(self):
        self.assertEqual(classify_git(["-C", ".", "status"]), "read")
        self.assertEqual(classify_git(["-c", "x=y", "diff"]), "read")
        self.assertEqual(classify_git(["-C", ".", "commit"]), "write")

    def test_command_classification(self):
        self.assertEqual(classify_command("git status"), "read")
        self.assertEqual(classify_command("git -C repo status"), "read")
        self.assertEqual(classify_command("git commit -m x"), "write")
        self.assertEqual(classify_command("python -V"), "other")
        self.assertEqual(classify_command("cd repo && git commit -m x"), "write")
        self.assertEqual(classify_command("echo hi; git push"), "write")
        self.assertEqual(classify_command("echo hi; git status"), "read")
        self.assertEqual(classify_command("echo hi"), "other")
        self.assertEqual(classify_command("git --version"), "read")
        self.assertEqual(classify_command("git --help"), "read")
        self.assertEqual(classify_command("git status\ngit commit -m x"), "write")
        self.assertEqual(classify_command('bash -c "git commit"'), "write")
        self.assertEqual(classify_command("git.exe push"), "write")
        self.assertEqual(classify_command("GIT_AUTHOR_NAME=x git commit"), "write")
        self.assertEqual(classify_command("if git commit; then :; fi"), "write")
        self.assertEqual(classify_command("> log git commit"), "write")
        self.assertEqual(classify_command("cd repo&&git commit -m x"), "write")
        self.assertEqual(classify_command("echo hi;git push"), "write")
        self.assertEqual(classify_command("$(git commit -m x)"), "write")
        self.assertEqual(classify_command("g'it' commit -m x"), "write")
        self.assertEqual(classify_command("a=$(git push)"), "write")
        self.assertEqual(classify_command("g\\it commit -m x"), "write")
        self.assertEqual(classify_command("gi\\t commit"), "write")
        self.assertEqual(classify_command("g\\i\\t commit"), "write")
        self.assertEqual(classify_command("git\\ commit"), "write")

    def test_run_readonly_and_toplevel(self):
        self.assertEqual(toplevel(ROOT).resolve(), ROOT.resolve())
        out = run_readonly(["rev-parse", "--show-toplevel"], ROOT)
        self.assertEqual(Path(out.strip()).resolve(), ROOT.resolve())
        with self.assertRaises(ValueError):
            run_readonly(["commit", "-m", "no"], ROOT)
        for args in (
            ["-c", "x=y", "status"],
            ["status", "--output=x"],
            ["status", "--ext-diff"],
            ["--git-dir=x", "status"],
            ["--work-tree=x", "status"],
            ["--config-env=x=y", "status"],
        ):
            with self.assertRaises(ValueError, msg=args):
                run_readonly(args, ROOT)

    def test_real_repo_head_and_status_are_read_only(self):
        self.assertEqual(len(gitread.head(ROOT)), 40)
        self.assertIsInstance(gitread.status_lines(ROOT), list)


if __name__ == "__main__":
    unittest.main()
