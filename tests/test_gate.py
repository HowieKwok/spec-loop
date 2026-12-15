"""P2b2 gate：确定性检查、失败注入、gate show 与 CLI。"""

import hashlib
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

from p2b2_support import (  # noqa: E402
    append_evidence,
    make_repo,
    setup_task,
    write_review,
)
from spec_loop import cli, gate as gate_mod, state, tree as tree_mod  # noqa: E402
from spec_loop.paths import state_dir  # noqa: E402


def run_gate(root, fp):
    with mock.patch.object(gate_mod.fingerprint, "code_fingerprint", lambda _root: dict(fp)):
        return gate_mod.run(root, session_id="s")


def checks(result):
    return {item["id"]: item for item in result["checks"]}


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


def tree_payload(nodes=None, edges=None):
    return {
        "nodes": nodes
        or [
            {"id": "n1", "parent": None, "covers": ["A1"], "allowed_paths": ["plugin/a/**"]},
            {"id": "n2", "parent": None, "covers": ["A2"], "allowed_paths": ["plugin/b/**"]},
        ],
        "edges": edges or [],
    }


def tree_sha(root):
    tree = state.read_json(root, state.TREE)
    return hashlib.sha256(state.canonical(tree).encode("utf-8")).hexdigest()


def attach_semantic(root, result="PASS", stale=False, sha=None, contract_hash=None):
    audit = state.read_json(root, state.AUDIT)
    if contract_hash is None:
        contract_hash = state.read_contract(root).get("hash")
    audit["semantic"] = {
        "result": result,
        "stale": stale,
        "tree_sha256": sha if sha is not None else tree_sha(root),
        "contract_hash": contract_hash,
    }
    state.store(root).write(state.AUDIT, audit)


def ready_gate_tree(root):
    """建立可过确定性 tree gate 的状态，供 semantic 矩阵复用。"""
    _, _, fp = setup_task(root, kind="tree")
    tree_mod.init(root, tree_payload(), session_id="s")
    tree = state.read_json(root, state.TREE)
    for index, node in enumerate(tree["nodes"]):
        node["status"] = "done"
        node["evidence_ids"] = ["e%d" % (index + 1)]
        append_evidence(root, id="e%d" % (index + 1))
    state.store(root).write(state.TREE, tree)
    audit = tree_mod.audit(root, session_id="s")
    assert audit["result"] == "pass", audit
    return fp


class GateTest(unittest.TestCase):
    def test_pass_writes_gate_and_show(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            _, _, fp = setup_task(root)
            result = run_gate(root, fp)
            self.assertEqual(result["result"], "pass", result)
            ids = set(checks(result))
            for name in ("mode", "contract", "head", "scope", "red", "test_files", "tests", "review", "tree"):
                self.assertIn(name, ids)
            stored = state.read_json(root, state.GATE)
            self.assertEqual(stored["result"], "pass")
            self.assertEqual(gate_mod.show(root)["result"], "pass")

    def test_contract_hash_and_confirmed_hash_mismatch(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            _, contract, fp = setup_task(root)
            contract["allowed_paths"] = ["plugin/**", "other/**"]
            state.store(root).write(state.CONTRACT, contract)
            result = run_gate(root, fp)
            self.assertEqual(result["result"], "fail")
            self.assertEqual(checks(result)["contract"]["status"], "fail")

        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            _, contract, fp = setup_task(root)
            contract["confirmed_hash"] = "bad"
            state.write_contract(root, contract)
            result = run_gate(root, fp)
            self.assertEqual(checks(result)["contract"]["status"], "fail")

    def test_head_change_fails(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            mode, _, fp = setup_task(root)
            mode["baseline_head"] = "old"
            state.write_mode(root, mode)
            result = run_gate(root, fp)
            self.assertEqual(checks(result)["head"]["status"], "fail")

    def test_scope_outside_forbidden_and_rename_old(self):
        cases = [
            (
                {"entries": [{"status": " M", "path": "other.py", "old": None}]},
                {},
            ),
            (
                {
                    "forbidden": ("plugin/secret/**",),
                    "entries": [{"status": " M", "path": "plugin/secret/x.py", "old": None}],
                },
                {},
            ),
            (
                {
                    "entries": [
                        {"status": "R ", "path": "plugin/a.py", "old": "other/old.py"}
                    ]
                },
                {},
            ),
        ]
        for kwargs, _ in cases:
            with self.subTest(kwargs=kwargs), tempfile.TemporaryDirectory() as d:
                root = pathlib.Path(d)
                _, _, fp = setup_task(root, **kwargs)
                result = run_gate(root, fp)
                self.assertEqual(checks(result)["scope"]["status"], "fail", result)

    def test_state_directory_entry_is_ignored(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            _, _, fp = setup_task(
                root,
                entries=[
                    {"status": "??", "path": ".claude/state/spec-loop/x", "old": None}
                ],
            )
            result = run_gate(root, fp)
            self.assertEqual(checks(result)["scope"]["status"], "pass", result)
            self.assertEqual(result["result"], "pass", result)

    def test_test_evidence_missing_latest_fail_stale_and_unknown(self):
        scenarios = [
            ({"evidence": []}, "missing"),
            ({"extra": {"id": "e2", "outcome": "fail"}}, "fail"),
            ({"extra": {"id": "e2", "diff_sha256": "old"}}, "stale"),
            ({"extra": {"id": "e2", "outcome": "unknown"}}, "unknown"),
        ]
        for scenario, label in scenarios:
            with self.subTest(label=label), tempfile.TemporaryDirectory() as d:
                root = pathlib.Path(d)
                kwargs = {"evidence": scenario["evidence"]} if "evidence" in scenario else {}
                _, _, fp = setup_task(root, **kwargs)
                if "extra" in scenario:
                    append_evidence(root, **scenario["extra"])
                result = run_gate(root, fp)
                self.assertEqual(checks(result)["tests"]["status"], "fail", result)

    def test_static_mode_requires_check_with_summary(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            _, _, fp = setup_task(root, verification_mode="static", test_commands=())
            result = run_gate(root, fp)
            self.assertEqual(checks(result)["tests"]["status"], "pass", result)

        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            _, _, fp = setup_task(
                root,
                verification_mode="static",
                test_commands=(),
                evidence=[
                    {
                        "id": "e1",
                        "kind": "check",
                        "outcome": "pass",
                        "diff_sha256": "fp",
                        "output_summary": "",
                        "timestamp": 1,
                    }
                ],
            )
            result = run_gate(root, fp)
            self.assertEqual(checks(result)["tests"]["status"], "fail")

    def test_test_files_drift_fails(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            _, _, fp = setup_task(root, test_files=("test_a.py",))
            (root / "test_a.py").write_text("changed\n", encoding="utf-8")
            result = run_gate(root, fp)
            self.assertEqual(checks(result)["test_files"]["status"], "fail")

    def test_review_states_never_pass(self):
        for status in ("pending", "block", "need_context", "escalated"):
            with self.subTest(status=status), tempfile.TemporaryDirectory() as d:
                root = pathlib.Path(d)
                _, _, fp = setup_task(root, review_status=status)
                result = run_gate(root, fp)
                self.assertEqual(checks(result)["review"]["status"], "fail", result)

    def test_review_contract_hash_must_match(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            _, _, fp = setup_task(root)
            write_review(root, contract_hash="bad")
            result = run_gate(root, fp)
            self.assertEqual(checks(result)["review"]["status"], "fail")

    def test_red_requires_non_empty_evidence_id(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            _, _, fp = setup_task(root, red_required=True)
            append_evidence(root, id="edit1", kind="edit", command="Edit", timestamp=1)
            append_evidence(root, id=None, outcome="fail", timestamp=0)
            result = run_gate(root, fp)
            self.assertEqual(checks(result)["red"]["status"], "fail")

    def test_invalid_contract_types_fail_without_crash(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            _, contract, fp = setup_task(root)
            contract["allowed_paths"] = 7
            state.store(root).write(state.CONTRACT, contract)
            result = run_gate(root, fp)
            self.assertEqual(result["result"], "fail")
            self.assertEqual(checks(result)["contract"]["status"], "fail")
            self.assertTrue((state_dir(root) / "gate.json").exists())

    def test_review_infinite_blockers_fail_without_crash(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            _, _, fp = setup_task(root)
            write_review(root, blockers=float("inf"))
            result = run_gate(root, fp)
            self.assertEqual(checks(result)["review"]["status"], "fail")

    def test_contract_schema_version_must_be_one(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            _, contract, fp = setup_task(root)
            contract["schema_version"] = 2
            state.write_contract(root, contract)
            result = run_gate(root, fp)
            self.assertEqual(checks(result)["contract"]["status"], "fail")

    def test_review_bundle_and_diff_hash_must_match(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            _, _, fp = setup_task(root)
            write_review(root, bundle_sha256="bad")
            result = run_gate(root, fp)
            self.assertEqual(checks(result)["review"]["status"], "fail")

        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            _, _, fp = setup_task(root)
            write_review(root, diff_sha256="old")
            result = run_gate(root, fp)
            self.assertEqual(checks(result)["review"]["status"], "fail")

    def test_review_not_required_skips(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            _, _, fp = setup_task(root, review_required=False, review_status=None)
            result = run_gate(root, fp)
            self.assertEqual(checks(result)["review"]["status"], "skip", result)
            self.assertEqual(result["result"], "pass", result)

    def test_red_evidence_ordering(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            _, contract, fp = setup_task(root, red_required=True)
            result = run_gate(root, fp)
            self.assertEqual(checks(result)["red"]["status"], "fail")

            contract = state.read_contract(root)
            contract["red_evidence_id"] = "red1"
            state.write_contract(root, contract)
            append_evidence(root, id="red1", outcome="fail", timestamp=1000)
            result = run_gate(root, fp)
            self.assertEqual(checks(result)["red"]["status"], "fail")  # 无 edit 证据

            append_evidence(root, id="edit1", kind="edit", command="Edit", timestamp=2000)
            result = run_gate(root, fp)
            self.assertEqual(checks(result)["red"]["status"], "pass", result)

        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            _, contract, fp = setup_task(root, red_required=True)
            contract["red_evidence_id"] = "red1"
            state.write_contract(root, contract)
            append_evidence(root, id="edit1", kind="edit", command="Edit", timestamp=2000)
            append_evidence(root, id="red1", outcome="fail", timestamp=3000)
            result = run_gate(root, fp)
            self.assertEqual(checks(result)["red"]["status"], "fail")

    def test_tree_kind_requires_fresh_passing_audit(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            _, _, fp = setup_task(root, kind="tree")
            result = run_gate(root, fp)
            self.assertEqual(checks(result)["tree"]["status"], "fail")

        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            _, _, fp = setup_task(root, kind="tree")
            tree_mod.init(root, tree_payload(), session_id="s")
            audit = tree_mod.audit(root, session_id="s")
            self.assertEqual(audit["result"], "fail")
            result = run_gate(root, fp)
            self.assertEqual(checks(result)["tree"]["status"], "fail")

        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            _, _, fp = setup_task(root, kind="tree")
            tree_mod.init(root, tree_payload(), session_id="s")
            tree = state.read_json(root, state.TREE)
            for index, node in enumerate(tree["nodes"]):
                node["status"] = "done"
                node["evidence_ids"] = ["e%d" % (index + 1)]
                append_evidence(root, id="e%d" % (index + 1))
            state.store(root).write(state.TREE, tree)
            audit = tree_mod.audit(root, session_id="s")
            self.assertEqual(audit["result"], "pass", audit)
            attach_semantic(root)
            result = run_gate(root, fp)
            self.assertEqual(checks(result)["tree"]["status"], "pass", result)

            tree = state.read_json(root, state.TREE)
            tree["nodes"][0]["allowed_paths"] = ["plugin/changed/**"]
            state.store(root).write(state.TREE, tree)
            result = run_gate(root, fp)
            self.assertEqual(checks(result)["tree"]["status"], "fail")  # stale audit

    def test_tree_gate_rejects_stale_checks_hash(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            _, _, fp = setup_task(root, kind="tree")
            tree_mod.init(root, tree_payload(), session_id="s")
            tree = state.read_json(root, state.TREE)
            for index, node in enumerate(tree["nodes"]):
                node["status"] = "done"
                node["evidence_ids"] = ["e%d" % (index + 1)]
                append_evidence(root, id="e%d" % (index + 1))
            state.store(root).write(state.TREE, tree)
            audit = tree_mod.audit(root, session_id="s")
            self.assertEqual(audit["result"], "pass", audit)
            audit["checks_tree_sha256"] = "old"
            state.store(root).write(state.AUDIT, audit)
            result = run_gate(root, fp)
            self.assertEqual(checks(result)["tree"]["status"], "fail")

    def test_tree_gate_accepts_legacy_audit_without_checks_hash(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            _, _, fp = setup_task(root, kind="tree")
            tree_mod.init(root, tree_payload(), session_id="s")
            tree = state.read_json(root, state.TREE)
            for index, node in enumerate(tree["nodes"]):
                node["status"] = "done"
                node["evidence_ids"] = ["e%d" % (index + 1)]
                append_evidence(root, id="e%d" % (index + 1))
            state.store(root).write(state.TREE, tree)
            audit = tree_mod.audit(root, session_id="s")
            audit.pop("checks_tree_sha256", None)
            state.store(root).write(state.AUDIT, audit)
            attach_semantic(root)
            result = run_gate(root, fp)
            self.assertEqual(checks(result)["tree"]["status"], "pass", result)

    def test_tree_gate_requires_fresh_semantic_pass(self):
        cases = [
            ("missing", None),
            ("fail", ("FAIL", False, None)),
            ("stale", ("PASS", True, None)),
            ("hash", ("PASS", False, "old")),
        ]
        for name, value in cases:
            with self.subTest(name=name):
                with tempfile.TemporaryDirectory() as d:
                    root = pathlib.Path(d)
                    fp = ready_gate_tree(root)
                    if value is not None:
                        result, stale, sha = value
                        attach_semantic(root, result, stale, sha)
                    gate_result = run_gate(root, fp)
                    self.assertEqual(
                        checks(gate_result)["tree"]["status"], "fail", gate_result
                    )

        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            fp = ready_gate_tree(root)
            attach_semantic(root)
            gate_result = run_gate(root, fp)
            self.assertEqual(
                checks(gate_result)["tree"]["status"], "pass", gate_result
            )

    def test_reason_lists_first_two_failures(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            mode, _, fp = setup_task(root, evidence=[])
            mode["baseline_head"] = "old"
            state.write_mode(root, mode)
            result = run_gate(root, fp)
            self.assertEqual(result["result"], "fail")
            self.assertIn("head", result["reason"])
            self.assertIn("tests", result["reason"])
            self.assertLessEqual(len(result["reason"]), 400)

    def test_cli_gate_fail_exit_one_and_gate_show(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            mode, _, fp = setup_task(root)
            mode["baseline_head"] = "old"
            state.write_mode(root, mode)
            with mock.patch.object(
                cli.gate_mod.fingerprint, "code_fingerprint", lambda _root: dict(fp)
            ):
                code, out, err = cli_call(root, ["gate", "--json"])
            self.assertEqual(code, 1, err)
            self.assertEqual(json.loads(out)["result"], "fail")
            code, out, err = cli_call(root, ["gate", "show", "--json"])
            self.assertEqual(code, 0, err)
            self.assertEqual(json.loads(out)["result"], "fail")

    def test_fingerprint_error_writes_fail_gate(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_task(root)
            with mock.patch.object(
                gate_mod.fingerprint,
                "code_fingerprint",
                side_effect=RuntimeError("git failed"),
            ):
                result = gate_mod.run(root, session_id="s")
            self.assertEqual(result["result"], "fail")
            self.assertTrue((state_dir(root) / "gate.json").exists())

    def test_run_with_locked_true_inside_existing_lock(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            _, _, fp = setup_task(root)
            with mock.patch.object(
                gate_mod.fingerprint, "code_fingerprint", lambda _root: dict(fp)
            ):
                with state.store(root).locked("state", timeout=5.0) as got:
                    self.assertTrue(got)
                    result = gate_mod.run(root, session_id="s", locked=True)
            self.assertEqual(result["result"], "pass")

    def test_unarmed_gate_does_not_create_state(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_repo(root)
            code, _, err = cli_call(root, ["gate", "--json"], env={})
            self.assertEqual(code, 2, err)
            self.assertFalse(state_dir(root).exists())
            code, _, err = cli_call(root, ["gate", "show", "--json"], env={})
            self.assertEqual(code, 2, err)
            self.assertFalse(state_dir(root).exists())


if __name__ == "__main__":
    unittest.main()
