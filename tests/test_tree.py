"""P2b2 task-tree：init/status/audit/close 的确定性部分。"""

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

from p2b2_support import append_evidence, make_repo, setup_task  # noqa: E402
from spec_loop import cli, state, tree as tree_mod  # noqa: E402
from spec_loop.paths import state_dir  # noqa: E402


def node(node_id, parent=None, covers=("A1",), allowed=None, status="pending", evidence_ids=None):
    return {
        "id": node_id,
        "parent": parent,
        "covers": list(covers),
        "allowed_paths": list(allowed or ["plugin/%s/**" % node_id]),
        "status": status,
        "evidence_ids": list(evidence_ids or []),
    }


def payload(nodes=None, edges=None):
    return {
        "nodes": nodes
        or [
            node("n1", covers=("A1",)),
            node("n2", covers=("A2",)),
        ],
        "edges": edges or [],
    }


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


class TreeTest(unittest.TestCase):
    def test_init_and_status(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_task(root, kind="tree")
            result = tree_mod.init(root, payload(), session_id="s")
            self.assertEqual(result["result"], "pass", result)
            self.assertTrue((state_dir(root) / "tree.json").exists())
            summary = tree_mod.status(root)
            self.assertEqual(summary["nodes"], 2)
            self.assertEqual(summary["status"]["pending"], 2)
            self.assertIsNone(summary["audit_result"])

    def test_init_requires_tree_kind(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_task(root, kind="change")
            with self.assertRaises(tree_mod.TreeError):
                tree_mod.init(root, payload(), session_id="s")

    def test_dry_run_without_active_does_not_create_state(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_repo(root)
            result = tree_mod.init(root, payload(), dry_run=True)
            self.assertTrue(result["dry_run"])
            self.assertEqual(result["result"], "pass", result)
            self.assertFalse(state_dir(root).exists())

    def test_duplicate_ids_and_missing_parent(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_task(root, kind="tree")
            with self.assertRaises(tree_mod.TreeError):
                tree_mod.init(root, payload(nodes=[node("n1"), node("n1")]), session_id="s")
            with self.assertRaises(tree_mod.TreeError):
                tree_mod.init(root, payload(nodes=[node("n1", parent="nope")]), session_id="s")
            self.assertFalse((state_dir(root) / "tree.json").exists())

    def test_depth_and_child_limits(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_task(root, kind="tree")
            chain = [
                node("n1", covers=("A1",)),
                node("n2", parent="n1", covers=("A2",)),
                node("n3", parent="n2", covers=("A1",)),
                node("n4", parent="n3", covers=("A2",)),
            ]
            with self.assertRaises(tree_mod.TreeError):
                tree_mod.init(root, payload(nodes=chain), session_id="s")

        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_task(root, kind="tree")
            children = [node("c%d" % i, parent="root", covers=("A1", "A2")) for i in range(9)]
            children.insert(0, node("root", covers=("A1", "A2")))
            with self.assertRaises(tree_mod.TreeError):
                tree_mod.init(root, payload(nodes=children), session_id="s")

    def test_total_node_limit(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_task(root, kind="tree")
            nodes = [node("n%d" % i, covers=("A1", "A2")) for i in range(21)]
            with self.assertRaises(tree_mod.TreeError):
                tree_mod.init(root, payload(nodes=nodes), session_id="s")

        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_task(root, kind="tree")
            chain = []
            parent = None
            for i in range(25):
                chain.append(node("n%d" % i, parent=parent, covers=("A1", "A2")))
                parent = "n%d" % i
            with self.assertRaises(tree_mod.TreeError):
                tree_mod.init(root, payload(nodes=chain), session_id="s")

    def test_edge_cycle(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_task(root, kind="tree")
            with self.assertRaises(tree_mod.TreeError):
                tree_mod.init(
                    root,
                    payload(
                        nodes=[node("n1"), node("n2", covers=("A2",))],
                        edges=[{"from": "n1", "to": "n2"}, {"from": "n2", "to": "n1"}],
                    ),
                    session_id="s",
                )

    def test_sibling_overlap_and_coverage(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_task(root, kind="tree")
            overlap = [
                node("n1", covers=("A1", "A2"), allowed=["plugin/a/**"]),
                node("n2", covers=("A1",), allowed=["plugin/a/b/**"]),
            ]
            with self.assertRaises(tree_mod.TreeError):
                tree_mod.init(root, payload(nodes=overlap), session_id="s")

            missing = [node("n1", covers=("A1",))]
            with self.assertRaises(tree_mod.TreeError):
                tree_mod.init(root, payload(nodes=missing), session_id="s")

            unknown = [node("n1", covers=("A1", "A2", "A3"))]
            with self.assertRaises(tree_mod.TreeError):
                tree_mod.init(root, payload(nodes=unknown), session_id="s")

    def test_done_node_requires_existing_evidence(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_task(root, kind="tree")
            done = [
                node("n1", covers=("A1",), status="done"),
                node("n2", covers=("A2",)),
            ]
            tree_mod.init(root, payload(nodes=done), session_id="s")
            audit = tree_mod.audit(root, session_id="s")
            self.assertEqual(audit["result"], "fail")
            self.assertTrue(any("evidence" in f.lower() for f in audit["findings"]), audit)

            append_evidence(root, id="e1")
            tree = state.read_json(root, state.TREE)
            tree["nodes"][0]["evidence_ids"] = ["e1"]
            state.store(root).write(state.TREE, tree)
            audit = tree_mod.audit(root, session_id="s")
            self.assertEqual(audit["result"], "pass", audit)

    def test_invalid_node_fields_fail_audit_without_crash(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_task(root, kind="tree")
            tree_mod.init(root, payload(), session_id="s")
            tree = state.read_json(root, state.TREE)
            tree["nodes"][0]["status"] = "Done"
            state.store(root).write(state.TREE, tree)
            audit = tree_mod.audit(root, session_id="s")
            self.assertEqual(audit["result"], "fail")
            self.assertTrue(any("status" in item["detail"] for item in audit["checks"] if item["status"] == "fail"))

            tree["nodes"][0]["status"] = "pending"
            tree["nodes"][0]["evidence_ids"] = 123
            state.store(root).write(state.TREE, tree)
            audit = tree_mod.audit(root, session_id="s")
            self.assertEqual(audit["result"], "fail")

            tree["nodes"][0]["id"] = 123
            state.store(root).write(state.TREE, tree)
            audit = tree_mod.audit(root, session_id="s")
            self.assertEqual(audit["result"], "fail")

    def test_done_evidence_must_pass(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_task(root, kind="tree")
            tree_mod.init(
                root,
                payload(nodes=[node("n1", covers=("A1", "A2"), status="done", evidence_ids=["e1"])]),
                session_id="s",
            )
            append_evidence(root, id="e1", outcome="fail")
            audit = tree_mod.audit(root, session_id="s")
            self.assertEqual(audit["result"], "fail")
            self.assertTrue(any("e1" in item for item in audit["findings"]), audit)

            append_evidence(root, id="e2", outcome="pass")
            tree = state.read_json(root, state.TREE)
            tree["nodes"][0]["evidence_ids"] = ["e2"]
            state.store(root).write(state.TREE, tree)
            audit = tree_mod.audit(root, session_id="s")
            self.assertEqual(audit["result"], "pass", audit)

    def test_audit_hash_and_close(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_task(root, kind="tree")
            tree_mod.init(root, payload(), session_id="s")
            audit = tree_mod.audit(root, session_id="s")
            tree = state.read_json(root, state.TREE)
            expected = hashlib.sha256(state.canonical(tree).encode("utf-8")).hexdigest()
            self.assertEqual(audit["tree_sha256"], expected)
            gate = {"result": "pass", "task_id": state.read_mode(root)["task_id"]}
            state.store(root).write(state.GATE, gate)
            gate_bytes = (state_dir(root) / "gate.json").read_bytes()
            result = tree_mod.close(root, session_id="s")
            self.assertTrue(result["closed"])
            self.assertEqual(state.read_mode(root)["kind"], "change")
            self.assertFalse((state_dir(root) / "tree.json").exists())
            self.assertTrue((state_dir(root) / "archive").exists())
            archived_gate = pathlib.Path(result["archived"]) / "gate.json"
            self.assertTrue(archived_gate.is_file())
            self.assertEqual(archived_gate.read_bytes(), gate_bytes)
            self.assertEqual(
                (state_dir(root) / "gate.json").read_bytes(), gate_bytes
            )

    def test_finish_syncs_queue_for_each_terminal_status(self):
        for status in ("done", "blocked", "failed"):
            with self.subTest(status=status):
                with tempfile.TemporaryDirectory() as d:
                    root = pathlib.Path(d)
                    setup_task(root, kind="tree")
                    tree_mod.init(root, payload(), session_id="s")
                    tree_mod.claim(root, "w1")
                    tree_mod.finish(root, "w1", status)
                    value = state.read_json(root, state.TREE)
                    self.assertEqual(value["nodes"][0]["status"], status)
                    entry = next(
                        item
                        for item in value["dispatch_queue"]
                        if item.get("node_id") == value["nodes"][0]["id"]
                    )
                    self.assertEqual(entry["status"], status)
                    self.assertIsNotNone(entry.get("finished_at"))

    def test_finish_keeps_first_finished_at(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_task(root, kind="tree")
            tree_mod.init(root, payload(), session_id="s")
            tree_mod.claim(root, "w1")
            tree_mod.finish(root, "w1", "done")
            first = next(
                item["finished_at"]
                for item in state.read_json(root, state.TREE)["dispatch_queue"]
                if item.get("node_id") == "n1"
            )
            tree_mod.finish(root, "w1", "failed")
            value = state.read_json(root, state.TREE)
            entry = next(
                item for item in value["dispatch_queue"] if item.get("node_id") == "n1"
            )
            self.assertEqual(entry["status"], "failed")
            self.assertEqual(entry["finished_at"], first)

    def test_close_without_gate_creates_no_snapshot(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_task(root, kind="tree")
            tree_mod.init(root, payload(), session_id="s")
            result = tree_mod.close(root, session_id="s")
            self.assertFalse((pathlib.Path(result["archived"]) / "gate.json").exists())

    def test_tree_cli_status_and_audit_exit_codes(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_task(root, kind="tree")
            tree_mod.init(root, payload(), session_id="s")
            code, out, err = cli_call(root, ["tree", "status", "--json"])
            self.assertEqual(code, 0, err)
            self.assertEqual(json.loads(out)["nodes"], 2)
            code, out, err = cli_call(root, ["tree", "audit", "--json"])
            self.assertEqual(code, 0, err)
            self.assertEqual(json.loads(out)["result"], "pass")

        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_task(root, kind="tree")
            tree_mod.init(root, payload(), session_id="s")
            tree = state.read_json(root, state.TREE)
            tree["nodes"][1]["allowed_paths"] = ["plugin/n1/sub/**"]
            state.store(root).write(state.TREE, tree)
            code, out, err = cli_call(root, ["tree", "audit", "--json"])
            self.assertEqual(code, 1, err)
            self.assertEqual(json.loads(out)["result"], "fail")


if __name__ == "__main__":
    unittest.main()
