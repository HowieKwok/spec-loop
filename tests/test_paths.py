"""P1 路径：git 根、状态目录、mode 路径、exclude 标记段。"""

import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugin" / "scripts"))

from spec_loop.paths import (  # noqa: E402
    ensure_exclude,
    exclude_path,
    find_git_root,
    mode_path,
    project_root,
    remove_exclude,
    state_dir,
)


def fake_repo(root: pathlib.Path) -> None:
    (root / ".git").mkdir()
    (root / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")


class PathsTest(unittest.TestCase):
    def test_find_git_root_from_nested_dir(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            fake_repo(root)
            nested = root / "a" / "b"
            nested.mkdir(parents=True)
            self.assertEqual(find_git_root(nested), root)

    def test_find_git_root_for_git_file(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            worktree = root / "wt"
            worktree.mkdir()
            gitdir = root / "real-git" / "worktrees" / "wt"
            gitdir.mkdir(parents=True)
            (gitdir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
            (worktree / ".git").write_text(f"gitdir: {gitdir}\n", encoding="utf-8")
            self.assertEqual(find_git_root(worktree), worktree)

    def test_project_root_from_env_subdir(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            fake_repo(root)
            nested = root / "a"
            nested.mkdir()
            env = {"CLAUDE_PROJECT_DIR": str(nested)}
            self.assertEqual(project_root({"cwd": str(nested)}, env), root)

    def test_state_and_mode_paths(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            self.assertEqual(state_dir(root), root / ".claude" / "state" / "spec-loop")
            self.assertEqual(mode_path(root), state_dir(root) / "mode.json")

    def test_exclude_add_is_idempotent_and_remove_keeps_user_lines(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            fake_repo(root)
            info = root / ".git" / "info"
            info.mkdir()
            exclude = info / "exclude"
            exclude.write_text("user-rule\n", encoding="utf-8")
            ensure_exclude(root)
            ensure_exclude(root)
            text = exclude.read_text(encoding="utf-8")
            self.assertEqual(text.count("# spec-loop:begin"), 1)
            self.assertIn("/.claude/state/spec-loop/", text)
            self.assertIn("user-rule", text)
            remove_exclude(root)
            self.assertEqual(exclude.read_text(encoding="utf-8"), "user-rule\n")

    def test_exclude_path_uses_commondir_for_worktree(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            worktree = root / "wt"
            worktree.mkdir()
            gitdir = root / "real-git" / "worktrees" / "wt"
            gitdir.mkdir(parents=True)
            (gitdir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
            (gitdir / "commondir").write_text("../..\n", encoding="utf-8")
            (worktree / ".git").write_text(f"gitdir: {gitdir}\n", encoding="utf-8")
            self.assertEqual(
                exclude_path(worktree).resolve(),
                (root / "real-git" / "info" / "exclude").resolve(),
            )

    def test_malformed_exclude_block_is_not_touched(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            fake_repo(root)
            info = root / ".git" / "info"
            info.mkdir()
            exclude = info / "exclude"
            original = "user-rule\n# spec-loop:begin\n"
            exclude.write_text(original, encoding="utf-8")
            self.assertFalse(ensure_exclude(root))
            self.assertEqual(exclude.read_text(encoding="utf-8"), original)
            self.assertFalse(remove_exclude(root))
            self.assertEqual(exclude.read_text(encoding="utf-8"), original)

    def test_reversed_exclude_markers_are_not_touched(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            fake_repo(root)
            info = root / ".git" / "info"
            info.mkdir()
            exclude = info / "exclude"
            original = "user-a\n# spec-loop:end\nuser-b\n# spec-loop:begin\nuser-c\n"
            exclude.write_text(original, encoding="utf-8")
            self.assertFalse(remove_exclude(root))
            self.assertEqual(exclude.read_text(encoding="utf-8"), original)

    def test_crlf_exclude_is_preserved(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            fake_repo(root)
            info = root / ".git" / "info"
            info.mkdir()
            exclude = info / "exclude"
            exclude.write_bytes(b"user-rule\r\n")
            ensure_exclude(root)
            self.assertIn(b"# spec-loop:begin\r\n", exclude.read_bytes())
            remove_exclude(root)
            self.assertEqual(exclude.read_bytes(), b"user-rule\r\n")


if __name__ == "__main__":
    unittest.main()
