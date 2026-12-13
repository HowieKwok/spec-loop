"""P2b1 CLI：bundle build / review record / evidence list。"""

import io
import json
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugin" / "scripts"))

from spec_loop import cli, state  # noqa: E402
from spec_loop.paths import state_dir  # noqa: E402


def draft():
    return {
        "goal": "cli bundle",
        "acceptance": [
            {"id": "A1", "type": "positive", "given": "g", "expect": "e"},
            {"id": "A2", "type": "negative", "given": "g", "expect": "e"},
        ],
        "must_not_break": [],
        "allowed_paths": ["plugin/**"],
        "forbidden_paths": [],
        "test_commands": ["pytest"],
        "test_files": [],
        "test_files_may_change": False,
        "red_required": False,
        "verification_mode": "test",
        "review_required": True,
    }


class CliP2bTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        (self.root / ".git").mkdir()
        (self.root / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        (self.root / ".git" / "info").mkdir()
        (self.root / "a.py").write_text("hello\n", encoding="utf-8")
        (self.root / "note.txt").write_text("note\n", encoding="utf-8")
        self.env = {"SPEC_LOOP_HOME": str(self.root / "home"), "CLAUDE_CODE_SESSION_ID": "s1"}

        def fake_run(args, _root):
            if args and args[0] == "diff":
                return "diff --git a/a.py b/a.py\n+hello\n"
            if args and args[0] == "status":
                return " M a.py\0?? note.txt\0"
            raise AssertionError(args)

        self.patches = [
            mock.patch.object(cli.gitread, "toplevel", lambda _cwd: self.root),
            mock.patch.object(cli.gitread, "head", lambda _root: "abc"),
            mock.patch.object(cli.gitread, "status_lines", lambda _root: []),
            mock.patch.object(cli.gitread, "run_readonly", fake_run),
        ]
        for patch in self.patches:
            patch.start()

    def tearDown(self):
        for patch in reversed(self.patches):
            patch.stop()
        self.tmp.cleanup()

    def call(self, argv):
        out = io.StringIO()
        err = io.StringIO()
        code = cli.main(["--cwd", str(self.root)] + argv, env=self.env, stdout=out, stderr=err)
        return code, out.getvalue(), err.getvalue()

    def prepare(self):
        self.call(["arm", "--goal", "bundle", "--json"])
        with mock.patch("sys.stdin", io.StringIO(json.dumps(draft()))):
            self.call(["contract", "init", "--stdin-json"])
        self.call(["contract", "confirm", "--yes"])
        state.store(self.root).append(
            state.EVIDENCE,
            {
                "id": "e1",
                "kind": "test",
                "test_id": "T",
                "command": "pytest",
                "outcome": "pass",
                "output_summary": "ok",
            },
        )

    def test_bundle_review_and_evidence_cli(self):
        self.prepare()
        code, out, err = self.call(["bundle", "build"])
        self.assertEqual(code, 0, err)
        result = json.loads(out)
        self.assertEqual(result["review"]["status"], "pending")
        self.assertTrue((state_dir(self.root) / "review-bundle.md").exists())

        pending = state.read_json(self.root, state.REVIEW)
        review_file = self.root / "review.txt"
        review_file.write_text(
            "REVIEWED_BUNDLE_SHA256: %s\nfile:1 | a | b | c | minor\nVERDICT: PASS\n"
            % pending["bundle_sha256"],
            encoding="utf-8",
        )
        code, out, err = self.call(["review", "record", "--file", str(review_file)])
        self.assertEqual(code, 0, err)
        review = json.loads(out)
        self.assertEqual(review["status"], "pass")
        self.assertEqual(review["round"], 1)

        code, out, err = self.call(["evidence", "list", "--json"])
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual(data["counts"]["pass"], 1)
        self.assertEqual(data["items"][0]["id"], "e1")

        code, _, _ = self.call(["evidence", "list", "--json", "--limit", "-1"])
        self.assertEqual(code, 2)
        code, out, err = self.call(["evidence", "list", "--json", "--limit", "0"])
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["items"], [])

    def test_bundle_requires_confirmed_contract(self):
        self.call(["arm", "--goal", "bundle", "--json"])
        code, _, err = self.call(["bundle", "build"])
        self.assertEqual(code, 2)
        self.assertIn("contract", err)

    def test_takeover_archives_bundle(self):
        self.prepare()
        code, out, err = self.call(["bundle", "build"])
        self.assertEqual(code, 0, err)
        first = state.read_mode(self.root)
        code, _, err = self.call(["arm", "--goal", "second", "--takeover", "--json"])
        self.assertEqual(code, 0, err)
        archive = state_dir(self.root) / "archive" / first["task_id"]
        self.assertTrue((archive / "review-bundle.md").exists())

    def test_unarmed_bundle_and_review_do_not_create_state(self):
        code, _, err = self.call(["bundle", "build"])
        self.assertEqual(code, 2)
        self.assertIn("not active", err)
        review_file = self.root / "review.txt"
        review_file.write_text("VERDICT: PASS\n", encoding="utf-8")
        code, _, err = self.call(["review", "record", "--file", str(review_file)])
        self.assertEqual(code, 2)
        self.assertIn("not active", err)
        self.assertFalse(state_dir(self.root).exists())


if __name__ == "__main__":
    unittest.main()
