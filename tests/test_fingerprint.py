"""P2b1 指纹：status -z 解析、状态目录过滤、路径+sha+HEAD。"""

import hashlib
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugin" / "scripts"))

from spec_loop import fingerprint  # noqa: E402


class FingerprintTest(unittest.TestCase):
    def test_parse_status_z(self):
        text = " M a.py\0?? b.txt\0R  new.py\0old.py\0"
        entries = fingerprint.parse_status_z(text)
        self.assertEqual(entries[0]["status"], " M")
        self.assertEqual(entries[0]["path"], "a.py")
        self.assertEqual(entries[1]["status"], "??")
        self.assertEqual(entries[2]["old"], "old.py")

    def test_state_path_filter(self):
        self.assertTrue(fingerprint.is_state_path(".claude/state/spec-loop/x"))
        self.assertTrue(fingerprint.is_state_path(".claude/state/spec-loop"))
        self.assertFalse(fingerprint.is_state_path(".claude/state/other/x"))

    def test_real_repo_changed_entries(self):
        entries = fingerprint.changed_entries(ROOT)
        self.assertIsInstance(entries, list)
        for entry in entries:
            self.assertFalse(fingerprint.is_state_path(entry["path"]), entry)

    def test_symlink_hash_does_not_read_target(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            outside = root.parent / "spec-loop-fp-secret.txt"
            outside.write_text("secret\n", encoding="utf-8")
            try:
                (root / "link.txt").symlink_to(outside)
            except OSError:
                outside.unlink()
                self.skipTest("symlink not available")
            digest = fingerprint.file_sha256(root, "link.txt")
            target = os.readlink(root / "link.txt")
            self.assertEqual(digest, hashlib.sha256(target.encode("utf-8")).hexdigest())
            self.assertNotEqual(
                digest, hashlib.sha256(b"secret\n").hexdigest()
            )
            outside.unlink()

    def test_code_fingerprint_hashes_and_head(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            (root / "a.py").write_text("hello\n", encoding="utf-8")
            (root / "b.txt").write_text("new\n", encoding="utf-8")
            status = " M a.py\0?? b.txt\0?? .claude/state/spec-loop/mode.json\0"
            with mock.patch.object(
                fingerprint.gitread, "run_readonly", lambda _args, _root: status
            ), mock.patch.object(fingerprint.gitread, "head", lambda _root: "abc"):
                fp = fingerprint.code_fingerprint(root)
            self.assertEqual(fp["git_head"], "abc")
            self.assertIn("a.py", fp["files"])
            self.assertIn("b.txt", fp["files"])
            self.assertNotIn(".claude/state/spec-loop/mode.json", fp["files"])
            self.assertEqual(len(fp["diff_sha256"]), 64)


if __name__ == "__main__":
    unittest.main()
