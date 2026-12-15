"""P2b2 report：四段交付报告与不夸大。"""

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

from p2b2_support import append_evidence, make_repo, setup_task  # noqa: E402
from spec_loop import cli, gate as gate_mod, report as report_mod, state, tree as tree_mod  # noqa: E402
from spec_loop.paths import state_dir  # noqa: E402


def run_gate(root, fp):
    with mock.patch.object(gate_mod.fingerprint, "code_fingerprint", lambda _root: dict(fp)):
        return gate_mod.run(root, session_id="s")


def build_report(root, fp):
    with mock.patch.object(
        report_mod.fingerprint, "code_fingerprint", lambda _root: dict(fp)
    ):
        return report_mod.build(root)


def cli_call(root, argv, env=None):
    out = io.StringIO()
    err = io.StringIO()
    with mock.patch.object(cli.gitread, "toplevel", lambda _cwd: root):
        code = cli.main(
            ["--cwd", str(root)] + argv,
            env=env or {"CLAUDE_CODE_SESSION_ID": "s"},
            stdout=out,
            stderr=err,
        )
    return code, out.getvalue(), err.getvalue()


class ReportTest(unittest.TestCase):
    def test_report_has_four_sections_and_honest_levels(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            _, _, fp = setup_task(root)
            run_gate(root, fp)
            result = build_report(root, fp)
            text = pathlib.Path(result["path"]).read_text(encoding="utf-8")
            for heading in ("## 结论", "## 验收对照", "## Diff 审计", "## 测试完整性与盲区"):
                self.assertIn(heading, text)
            self.assertIn("未在契约中逐项声明", text)
            self.assertIn("实测", text)
            self.assertNotIn("全部验收项已验证", text)

    def test_diff_audit_uses_readable_status(self):
        cases = [("??", "新增"), (" M", "修改"), ("A ", "新增"), ("R ", "重命名")]
        for status, label in cases:
            with self.subTest(status=status):
                with tempfile.TemporaryDirectory() as d:
                    root = pathlib.Path(d)
                    old = "old.py" if status == "R " else None
                    _, _, fp = setup_task(
                        root,
                        entries=[
                            {"status": status, "path": "new.py", "old": old}
                        ],
                        files={"new.py": "sha"},
                    )
                    run_gate(root, fp)
                    result = build_report(root, fp)
                    text = pathlib.Path(result["path"]).read_text(encoding="utf-8")
                    self.assertIn("| new.py | %s |" % label, text)
                    if old:
                        self.assertIn(
                            "| old.py (rename from) | %s |" % label, text
                        )

    def test_report_requires_gate(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_task(root)
            with self.assertRaises(report_mod.ReportError):
                report_mod.build(root)

    def test_failed_gate_is_marked_not_deliverable(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            mode, _, fp = setup_task(root)
            mode["baseline_head"] = "old"
            state.write_mode(root, mode)
            run_gate(root, fp)
            result = build_report(root, fp)
            text = pathlib.Path(result["path"]).read_text(encoding="utf-8")
            self.assertIn("未通过门禁", text)
            self.assertIn("head", text)

    def test_contract_change_after_gate_is_stale(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            _, _, fp = setup_task(root)
            run_gate(root, fp)
            contract = state.read_contract(root)
            contract["allowed_paths"] = ["plugin/**", "docs/**"]
            state.write_contract(root, contract)
            result = build_report(root, fp)
            self.assertTrue(result["gate_stale"])
            text = pathlib.Path(result["path"]).read_text(encoding="utf-8")
            self.assertIn("contract_hash", text)

    def test_evidence_append_after_gate_is_not_stale(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            _, _, fp = setup_task(root)
            run_gate(root, fp)
            append_evidence(root, id="e2")
            result = build_report(root, fp)
            self.assertFalse(result["gate_stale"])

    def test_missing_review_is_declared(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            _, _, fp = setup_task(root, review_status=None)
            run_gate(root, fp)
            result = build_report(root, fp)
            text = pathlib.Path(result["path"]).read_text(encoding="utf-8")
            self.assertIn("审查: 缺失", text)

    def test_stale_gate_is_not_deliverable(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            _, _, fp = setup_task(root)
            run_gate(root, fp)
            changed = dict(fp)
            changed["diff_sha256"] = "new-fingerprint"
            changed["git_head"] = "new-head"
            result = build_report(root, changed)
            self.assertTrue(result["gate_stale"])
            text = pathlib.Path(result["path"]).read_text(encoding="utf-8")
            self.assertIn("gate 已过期", text)
            self.assertIn("未通过门禁", text)
            self.assertNotIn("门禁通过，可按下方证据交付", text)

    def test_manual_mode_level(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            _, _, fp = setup_task(root, verification_mode="manual", test_commands=())
            run_gate(root, fp)
            result = build_report(root, fp)
            text = pathlib.Path(result["path"]).read_text(encoding="utf-8")
            self.assertIn("人工", text)

    def test_manual_latest_check_governs_report_staleness(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            _, _, fp = setup_task(root, verification_mode="manual", test_commands=())
            run_gate(root, fp)
            state.store(root).append(
                state.EVIDENCE,
                {
                    "id": "c-fail",
                    "kind": "check",
                    "test_id": "check",
                    "command": "manual",
                    "outcome": "fail",
                    "diff_sha256": "fp",
                    "output_summary": "manual check failed",
                    "timestamp": 2,
                },
            )
            result = build_report(root, fp)
            self.assertTrue(result["gate_stale"])
            self.assertEqual(result["gate_result"], "fail")
            text = pathlib.Path(result["path"]).read_text(encoding="utf-8")
            self.assertIn("latest check outcome=fail", text)
            self.assertIn("c-fail (fail)", text)
            self.assertNotIn("门禁通过，可按下方证据交付", text)

            # 重新记录 pass 后恢复当前证据，不再因旧 fail 过期。
            state.store(root).append(
                state.EVIDENCE,
                {
                    "id": "c-pass",
                    "kind": "check",
                    "test_id": "check",
                    "command": "manual",
                    "outcome": "pass",
                    "diff_sha256": "fp",
                    "output_summary": "manual check passed again",
                    "timestamp": 3,
                },
            )
            result = build_report(root, fp)
            self.assertFalse(result["gate_stale"])
            self.assertEqual(result["gate_result"], "pass")
            text = pathlib.Path(result["path"]).read_text(encoding="utf-8")
            self.assertIn("c-pass (pass)", text)

    def test_tree_covers_maps_implementation_location(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            _, _, fp = setup_task(root, kind="tree")
            tree_mod.init(
                root,
                {
                    "nodes": [
                        {"id": "n1", "parent": None, "covers": ["A1"], "allowed_paths": ["plugin/a/**"]},
                        {"id": "n2", "parent": None, "covers": ["A2"], "allowed_paths": ["plugin/b/**"]},
                    ],
                    "edges": [],
                },
                session_id="s",
            )
            tree_mod.audit(root, session_id="s")
            run_gate(root, fp)
            result = build_report(root, fp)
            text = pathlib.Path(result["path"]).read_text(encoding="utf-8")
            self.assertIn("n1", text)
            self.assertIn("plugin/a/**", text)

    def test_unarmed_report_does_not_create_state(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_repo(root)
            code, _, err = cli_call(root, ["report", "build", "--json"], env={})
            self.assertEqual(code, 2, err)
            self.assertFalse(state_dir(root).exists())


if __name__ == "__main__":
    unittest.main()
