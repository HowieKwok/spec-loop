"""M2c：只读 verify 与 gate 同判定。"""

import io
import json
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
TESTS = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "plugin" / "scripts"))
sys.path.insert(0, str(TESTS))

from p2b2_support import setup_task  # noqa: E402
from spec_loop import cli, fingerprint, gate, state  # noqa: E402
from spec_loop.paths import state_dir  # noqa: E402

FP = {"diff_sha256": "fp", "git_head": "head1", "files": {}, "entries": []}


def snapshot_state(root):
    directory = state_dir(root)
    if not directory.exists():
        return {}
    out = {}
    for path in sorted(directory.rglob("*")):
        if path.is_file():
            out[str(path.relative_to(directory))] = path.read_bytes()
    return out


class VerifyCliTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = pathlib.Path(temporary.name)
        (self.root / ".git").mkdir()
        (self.root / ".git" / "HEAD").write_text(
            "ref: refs/heads/main\n", encoding="utf-8"
        )
        self.fp = dict(FP)
        self.patch = mock.patch.object(
            fingerprint, "code_fingerprint", lambda _root: dict(self.fp)
        )
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def call(self, argv, session="s"):
        out = io.StringIO()
        err = io.StringIO()
        with mock.patch.object(cli.gitread, "toplevel", lambda _cwd: self.root):
            code = cli.main(
                ["--cwd", str(self.root)] + argv,
                env={"CLAUDE_CODE_SESSION_ID": session},
                stdout=out,
                stderr=err,
            )
        return code, out.getvalue(), err.getvalue()

    def make_pass_task(self, kind="change"):
        setup_task(self.root, kind=kind, test_commands=("pytest",))
        return state.read_mode(self.root)

    def test_verify_pass_exit_0_and_read_only(self):
        self.make_pass_task()
        before = snapshot_state(self.root)
        code, out, err = self.call(["verify", "--json"])
        self.assertEqual(code, 0, err)
        result = json.loads(out)
        self.assertEqual(result["result"], "pass")
        self.assertTrue(result["read_only"])
        self.assertEqual(snapshot_state(self.root), before)
        self.assertFalse((state_dir(self.root) / state.GATE).exists())

    def test_verify_fail_exit_1(self):
        self.make_pass_task()
        self.fp["diff_sha256"] = "changed"
        before = snapshot_state(self.root)
        code, out, err = self.call(["verify", "--json"])
        self.assertEqual(code, 1, err)
        result = json.loads(out)
        self.assertEqual(result["result"], "fail")
        checks = {item["id"]: item["status"] for item in result["checks"]}
        self.assertEqual(checks["tests"], "fail")
        self.assertEqual(checks["review"], "fail")
        self.assertEqual(snapshot_state(self.root), before)
        self.assertFalse((state_dir(self.root) / state.GATE).exists())

    def test_verify_human_output_exit_1(self):
        self.make_pass_task()
        self.fp["diff_sha256"] = "changed"
        code, out, err = self.call(["verify"])
        self.assertEqual(code, 1, err)
        self.assertIn("[fail] tests:", out)
        self.assertIn("verify: fail", out)

    def test_verify_unarmed_exit_2(self):
        code, out, err = self.call(["verify", "--json"])
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("not active", err)
        self.assertFalse((state_dir(self.root) / state.GATE).exists())

    def test_verify_other_session_exit_2(self):
        self.make_pass_task()
        before = snapshot_state(self.root)
        code, out, err = self.call(["verify", "--json"], session="intruder")
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("not active", err)
        self.assertEqual(snapshot_state(self.root), before)

    def test_verify_matches_gate_result_and_checks(self):
        self.make_pass_task()
        code, out, err = self.call(["gate", "--json"])
        self.assertEqual(code, 0, err)
        written = json.loads(out)
        gate_path = state_dir(self.root) / state.GATE
        before = gate_path.read_bytes()
        code, out, err = self.call(["verify", "--json"])
        self.assertEqual(code, 0, err)
        checked = json.loads(out)
        self.assertEqual(checked["result"], written["result"])
        self.assertEqual(checked["checks"], written["checks"])
        self.assertEqual(gate_path.read_bytes(), before)

    def test_verify_does_not_touch_existing_gate_revision(self):
        self.make_pass_task()
        gate_path = state_dir(self.root) / state.GATE
        gate_path.write_text(
            json.dumps({"result": "fail", "revision": 7}), encoding="utf-8"
        )
        before = gate_path.read_bytes()
        code, out, err = self.call(["verify", "--json"])
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["result"], "pass")
        self.assertEqual(gate_path.read_bytes(), before)
        self.assertEqual(json.loads(gate_path.read_text(encoding="utf-8"))["revision"], 7)

    def test_verify_tree_missing_audit_fails_readonly(self):
        self.make_pass_task(kind="tree")
        from spec_loop import tree as tree_mod

        tree_payload = {
            "nodes": [
                {
                    "id": "n1",
                    "parent": None,
                    "covers": ["A1", "A2"],
                    "allowed_paths": ["plugin/n1/**"],
                }
            ],
            "edges": [],
        }
        tree_mod.init(self.root, tree_payload, session_id="s")
        before = snapshot_state(self.root)
        code, out, err = self.call(["verify", "--json"])
        self.assertEqual(code, 1, err)
        result = json.loads(out)
        tree_check = next(item for item in result["checks"] if item["id"] == "tree")
        self.assertEqual(tree_check["status"], "fail")
        self.assertIn("audit.json missing", tree_check["detail"])
        self.assertEqual(snapshot_state(self.root), before)
        self.assertFalse((state_dir(self.root) / state.GATE).exists())

    def test_gate_check_requires_active(self):
        with self.assertRaises(gate.GateError):
            gate.check(self.root, session_id="s")


if __name__ == "__main__":
    unittest.main()
