"""P2b2 task-tree：init/status/audit/close 的确定性部分。"""

import hashlib
import io
import json
import pathlib
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
TESTS = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "plugin" / "scripts"))
sys.path.insert(0, str(TESTS))

from p2b2_support import append_evidence, make_repo, setup_task  # noqa: E402
from spec_loop import cli, gate as gate_mod, state, tree as tree_mod  # noqa: E402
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


def patched_gate(root, result="pass"):
    """close 测试只关心 close 的 gate 前置；用返回快照替代真实 gate。"""
    task_id = state.read_mode(root)["task_id"]
    return mock.patch.object(
        gate_mod,
        "run",
        return_value={
            "kind": "tree",
            "task_id": task_id,
            "result": result,
            "reason": "test gate",
        },
    )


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
                node("n2", covers=("A2",), status="done"),
            ]
            tree_mod.init(root, payload(nodes=done), session_id="s")
            audit = tree_mod.audit(root, session_id="s")
            self.assertEqual(audit["result"], "fail")
            self.assertTrue(any("evidence" in f.lower() for f in audit["findings"]), audit)

            append_evidence(root, id="e1")
            append_evidence(root, id="e2")
            tree = state.read_json(root, state.TREE)
            tree["nodes"][0]["evidence_ids"] = ["e1"]
            tree["nodes"][1]["evidence_ids"] = ["e2"]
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

    def test_close_unlink_failure_restores_files(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_task(root, kind="tree")
            tree_mod.init(root, payload(), session_id="s")
            state.store(root).write(state.GATE, {"result": "pass"})
            state.store(root).write(state.AUDIT, {"result": "pass"})
            state.store(root).write(state.AUDIT_BINDING, {"agent_id": "a"})
            tree_bytes = (state_dir(root) / "tree.json").read_bytes()
            audit_bytes = (state_dir(root) / "audit.json").read_bytes()
            calls = {"n": 0}
            original = pathlib.Path.unlink

            def flaky(path_self, *args, **kwargs):
                calls["n"] += 1
                if calls["n"] == 2:
                    raise OSError("boom")
                return original(path_self, *args, **kwargs)

            with patched_gate(root):
                with mock.patch.object(pathlib.Path, "unlink", flaky):
                    with self.assertRaises(OSError):
                        tree_mod.close(root, session_id="s")
                self.assertTrue((state_dir(root) / "tree.json").is_file())
                self.assertTrue((state_dir(root) / "audit.json").is_file())
                self.assertEqual(
                    (state_dir(root) / "tree.json").read_bytes(), tree_bytes
                )
                self.assertEqual(
                    (state_dir(root) / "audit.json").read_bytes(), audit_bytes
                )
                self.assertEqual(state.read_mode(root)["kind"], "tree")
                result = tree_mod.close(root, session_id="s")
            self.assertTrue(result["closed"])

    def test_close_write_mode_failure_restores_files(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_task(root, kind="tree")
            tree_mod.init(root, payload(), session_id="s")
            state.store(root).write(state.GATE, {"result": "pass"})
            state.store(root).write(state.AUDIT, {"result": "pass"})
            tree_bytes = (state_dir(root) / "tree.json").read_bytes()
            audit_bytes = (state_dir(root) / "audit.json").read_bytes()
            with patched_gate(root):
                with mock.patch.object(
                    tree_mod.state, "write_mode", side_effect=OSError("boom")
                ):
                    with self.assertRaises(OSError):
                        tree_mod.close(root, session_id="s")
                self.assertEqual(
                    (state_dir(root) / "tree.json").read_bytes(), tree_bytes
                )
                self.assertEqual(
                    (state_dir(root) / "audit.json").read_bytes(), audit_bytes
                )
                self.assertEqual(state.read_mode(root)["kind"], "tree")
                result = tree_mod.close(root, session_id="s")
            self.assertTrue(result["closed"])

    def test_close_restore_failure_reports_archive(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_task(root, kind="tree")
            tree_mod.init(root, payload(), session_id="s")
            state.store(root).write(state.GATE, {"result": "pass"})
            state.store(root).write(state.AUDIT, {"result": "pass"})
            original_unlink = pathlib.Path.unlink
            real_copy = tree_mod.shutil.copy2
            unlink_calls = {"n": 0}
            copy_calls = {"n": 0}

            def flaky_unlink(path_self, *args, **kwargs):
                unlink_calls["n"] += 1
                if unlink_calls["n"] == 2:
                    raise OSError("unlink boom")
                return original_unlink(path_self, *args, **kwargs)

            def flaky_copy(*args, **kwargs):
                copy_calls["n"] += 1
                if copy_calls["n"] >= 4:
                    raise OSError("restore boom")
                return real_copy(*args, **kwargs)

            with patched_gate(root):
                with mock.patch.object(pathlib.Path, "unlink", flaky_unlink):
                    with mock.patch.object(
                        tree_mod.shutil, "copy2", side_effect=flaky_copy
                    ):
                        with self.assertRaises(OSError) as ctx:
                            tree_mod.close(root, session_id="s")
            self.assertIn("restore incomplete", str(ctx.exception))
            self.assertIn("tree-close", str(ctx.exception))
            self.assertIn(
                state.read_mode(root)["task_id"], str(ctx.exception)
            )

    def test_edge_cycle_and_missing_node_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_task(root, kind="tree")
            nodes = [node("n1", covers=("A1",)), node("n2", covers=("A2",))]
            with self.assertRaises(tree_mod.TreeError):
                tree_mod.init(
                    root,
                    payload(
                        nodes=nodes,
                        edges=[
                            {"from": "n1", "to": "n2"},
                            {"from": "n2", "to": "n1"},
                        ],
                    ),
                    session_id="s",
                )
            with self.assertRaises(tree_mod.TreeError):
                tree_mod.init(
                    root,
                    payload(nodes=nodes, edges=[{"from": "n1", "to": "nope"}]),
                    session_id="s",
                )

    def test_multi_root_overlap_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_task(root, kind="tree")
            nodes = [
                node("n1", covers=("A1",), allowed=["plugin/shared/**"]),
                node("n2", covers=("A2",), allowed=["plugin/root2/**"]),
                node("n3", parent="n2", covers=("A2",), allowed=["plugin/n3/**"]),
                node("n4", parent="n2", covers=("A2",), allowed=["plugin/n3/**"]),
            ]
            with self.assertRaises(tree_mod.TreeError):
                tree_mod.init(root, payload(nodes=nodes), session_id="s")

    def test_claim_respects_edge_dependencies(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_task(root, kind="tree")
            nodes = [
                node("n1", covers=("A1",)),
                node("n2", covers=("A2",)),
                node("n3", covers=("A1",)),
            ]
            tree_mod.init(
                root,
                payload(
                    nodes=nodes,
                    edges=[
                        {"from": "n1", "to": "n3"},
                        {"from": "n2", "to": "n3"},
                    ],
                ),
                session_id="s",
            )
            self.assertEqual(tree_mod.claim(root, "w1")["id"], "n1")
            self.assertEqual(tree_mod.claim(root, "w2")["id"], "n2")
            self.assertIsNone(tree_mod.claim(root, "w3"))
            self.assertEqual(
                tree_mod.status(root)["blocked"],
                [
                    {
                        "id": "n3",
                        "waiting_for": ["n1", "n2"],
                        "blocked_sources": [],
                        "invalid": False,
                    }
                ],
            )
            tree_mod.finish(root, "w1", "done")
            self.assertIsNone(tree_mod.claim(root, "w3"))
            self.assertEqual(
                tree_mod.status(root)["blocked"],
                [
                    {
                        "id": "n3",
                        "waiting_for": ["n2"],
                        "blocked_sources": [],
                        "invalid": False,
                    }
                ],
            )
            tree_mod.finish(root, "w2", "done")
            self.assertEqual(tree_mod.claim(root, "w3")["id"], "n3")

    def test_blocked_source_keeps_downstream_unclaimed(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_task(root, kind="tree")
            nodes = [
                node("n1", covers=("A1",)),
                node("n2", covers=("A2",)),
                node("n3", covers=("A1",)),
            ]
            tree_mod.init(
                root,
                payload(
                    nodes=nodes,
                    edges=[
                        {"from": "n1", "to": "n3"},
                        {"from": "n2", "to": "n3"},
                    ],
                ),
                session_id="s",
            )
            tree_mod.claim(root, "w1")
            tree_mod.finish(root, "w1", "blocked")
            tree_mod.claim(root, "w2")
            tree_mod.finish(root, "w2", "done")
            self.assertIsNone(tree_mod.claim(root, "w3"))
            self.assertEqual(
                tree_mod.status(root)["blocked"],
                [
                    {
                        "id": "n3",
                        "waiting_for": ["n1"],
                        "blocked_sources": ["n1"],
                        "invalid": False,
                    }
                ],
            )

    def test_claim_skips_blocked_queue_entry(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_task(root, kind="tree")
            nodes = [node("n1", covers=("A1",)), node("n2", covers=("A2",))]
            tree_mod.init(
                root,
                payload(nodes=nodes, edges=[{"from": "n1", "to": "n2"}]),
                session_id="s",
            )
            tree = state.read_json(root, state.TREE)
            tree["dispatch_queue"] = [
                {"node_id": "n2", "status": "pending"},
                {"node_id": "n1", "status": "pending"},
            ]
            state.store(root).write(state.TREE, tree)
            self.assertEqual(tree_mod.claim(root, "w1")["id"], "n1")
            self.assertEqual(tree_mod.claim(root, "w1")["id"], "n1")

    def test_corrupt_edges_fail_closed(self):
        cases = [
            ("non-list", 5, "<invalid edges>"),
            ("null", None, "<invalid edges>"),
            ("non-object", [None], "<invalid edge>"),
            ("missing-to", [{"from": "n1"}], "<invalid edge>"),
            ("non-string-from", [{"from": 123, "to": "n1"}], "<invalid edge>"),
            ("missing-source", [{"from": "nope", "to": "n1"}], "<invalid edge>"),
            ("missing-target", [{"from": "n1", "to": "nope"}], "<invalid edge>"),
            ("empty-to", [{"from": "n1", "to": ""}], "<invalid edge>"),
            ("empty-from", [{"from": "", "to": "n1"}], "<invalid edge>"),
            ("non-string-to", [{"from": "n1", "to": 123}], "<invalid edge>"),
        ]
        for name, edges, marker in cases:
            with self.subTest(case=name):
                with tempfile.TemporaryDirectory() as d:
                    root = pathlib.Path(d)
                    setup_task(root, kind="tree")
                    tree_mod.init(
                        root,
                        payload(nodes=[node("n1", covers=("A1", "A2"))]),
                        session_id="s",
                    )
                    tree = state.read_json(root, state.TREE)
                    tree["edges"] = edges
                    state.store(root).write(state.TREE, tree)
                    self.assertIsNone(tree_mod.claim(root, "w1"))
                    blocked = tree_mod.status(root)["blocked"]
                    self.assertTrue(blocked)
                    self.assertIn(marker, blocked[0]["waiting_for"])
                    self.assertTrue(blocked[0]["invalid"])

    def test_corrupt_edge_blocks_whole_tree(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_task(root, kind="tree")
            nodes = [node("n1", covers=("A1",)), node("n2", covers=("A2",))]
            tree_mod.init(root, payload(nodes=nodes), session_id="s")
            tree = state.read_json(root, state.TREE)
            tree["edges"] = [{"from": 123, "to": "n2"}]
            state.store(root).write(state.TREE, tree)
            self.assertIsNone(tree_mod.claim(root, "w1"))
            blocked = tree_mod.status(root)["blocked"]
            self.assertEqual({item["id"] for item in blocked}, {"n1", "n2"})
            self.assertTrue(all(item["invalid"] for item in blocked))

    def test_bound_pending_node_cannot_bypass_dependencies(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_task(root, kind="tree")
            nodes = [node("n1", covers=("A1",)), node("n2", covers=("A2",))]
            tree_mod.init(root, payload(nodes=nodes), session_id="s")
            tree = state.read_json(root, state.TREE)
            tree["edges"] = [{"from": "nope", "to": "n2"}]
            tree["dispatch_queue"] = [
                {"node_id": "n2", "agent_id": "w1", "status": "pending"}
            ]
            state.store(root).write(state.TREE, tree)
            self.assertIsNone(tree_mod.claim(root, "w1"))

    def test_bound_pending_ready_node_can_be_claimed(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_task(root, kind="tree")
            nodes = [node("n1", covers=("A1",)), node("n2", covers=("A2",))]
            tree_mod.init(root, payload(nodes=nodes), session_id="s")
            tree = state.read_json(root, state.TREE)
            tree["dispatch_queue"] = [
                {"node_id": "n1", "agent_id": "w1", "status": "pending"}
            ]
            state.store(root).write(state.TREE, tree)
            self.assertEqual(tree_mod.claim(root, "w1")["id"], "n1")
            tree_mod.finish(root, "w1", "done")
            # 已完成节点允许同一 agent 重试；依赖仍须满足。
            self.assertEqual(tree_mod.claim(root, "w1")["id"], "n1")

    def test_dangling_source_blocks_whole_tree(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_task(root, kind="tree")
            nodes = [node("n1", covers=("A1",)), node("n2", covers=("A2",))]
            tree_mod.init(root, payload(nodes=nodes), session_id="s")
            tree = state.read_json(root, state.TREE)
            tree["edges"] = [{"from": "nope", "to": "n2"}]
            state.store(root).write(state.TREE, tree)
            self.assertIsNone(tree_mod.claim(root, "w1"))
            blocked = tree_mod.status(root)["blocked"]
            self.assertEqual({item["id"] for item in blocked}, {"n1", "n2"})
            self.assertTrue(all(item["invalid"] for item in blocked))

    def test_tree_cli_status_prints_blocked(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_task(root, kind="tree")
            tree_mod.init(
                root,
                payload(
                    nodes=[
                        node("n1", covers=("A1",)),
                        node("n2", covers=("A2",)),
                    ],
                    edges=[{"from": "n1", "to": "n2"}],
                ),
                session_id="s",
            )
            tree = state.read_json(root, state.TREE)
            tree["nodes"][0]["status"] = "blocked"
            state.store(root).write(state.TREE, tree)
            code, out, err = cli_call(root, ["tree", "status"])
            self.assertEqual(code, 0, err)
            self.assertIn("blocked:", out)
            self.assertIn("n2", out)
            self.assertIn("waiting_for=n1", out)

    def test_merge_audit_long_message_keeps_prefix(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_task(root, kind="tree")
            tree_mod.init(root, payload(), session_id="s")
            merged = tree_mod.merge_audit(root, "a1", "PASS", "X" * 500)
            self.assertTrue(
                merged["semantic"]["message"].startswith("[no audit baseline")
            )
            self.assertLessEqual(len(merged["semantic"]["message"]), 400)

    def test_reclaim_clears_finished_at_and_syncs_empty_agent_entry(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_task(root, kind="tree")
            tree_mod.init(root, payload(), session_id="s")
            tree_mod.claim(root, "w1")
            tree_mod.finish(root, "w1", "done")
            tree = state.read_json(root, state.TREE)
            tree["dispatch_queue"].append(
                {"node_id": "n1", "status": "pending", "agent_id": ""}
            )
            tree["dispatch_queue"].append(
                {"node_id": "n1", "status": "pending", "agent_id": "other"}
            )
            state.store(root).write(state.TREE, tree)
            tree_mod.claim(root, "w1")
            tree = state.read_json(root, state.TREE)
            entries = [
                item
                for item in tree["dispatch_queue"]
                if item.get("node_id") == "n1"
            ]
            bound = next(item for item in entries if item.get("agent_id") == "w1")
            self.assertNotIn("finished_at", bound)
            self.assertEqual(bound["status"], "running")
            tree_mod.finish(root, "w1", "done")
            tree = state.read_json(root, state.TREE)
            by_agent = {
                item.get("agent_id"): item
                for item in tree["dispatch_queue"]
                if item.get("node_id") == "n1"
            }
            self.assertEqual(by_agent["w1"]["status"], "done")
            self.assertEqual(by_agent[""]["status"], "done")
            self.assertEqual(by_agent["other"]["status"], "pending")

    def test_reclaim_drops_evidence_before_new_claim(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_task(root, kind="tree")
            tree_mod.init(root, payload(), session_id="s")
            tree_mod.claim(root, "w1")
            tree_mod.finish(root, "w1", "done")
            append_evidence(
                root,
                id="old",
                node_id="n1",
                timestamp=time.time() - 100,
            )
            tree_mod.claim(root, "w1")
            append_evidence(root, id="new", node_id="n1")
            tree_mod.finish(root, "w1", "done")
            tree = state.read_json(root, state.TREE)
            self.assertEqual(tree["nodes"][0]["evidence_ids"], ["new"])

    def test_merge_audit_keeps_checks_hash_and_marks_stale(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_task(root, kind="tree")
            tree_mod.init(root, payload(), session_id="s")
            tree = state.read_json(root, state.TREE)
            for index, node in enumerate(tree["nodes"]):
                node["status"] = "done"
                node["evidence_ids"] = ["e%d" % (index + 1)]
                append_evidence(root, id="e%d" % (index + 1))
            state.store(root).write(state.TREE, tree)
            audit = tree_mod.audit(root, session_id="s")
            checks_sha = audit["checks_tree_sha256"]
            tree = state.read_json(root, state.TREE)
            tree["nodes"][0]["attempts"] = 2
            state.store(root).write(state.TREE, tree)
            merged = tree_mod.merge_audit(root, "a1", "PASS", "AUDIT: PASS")
            self.assertEqual(merged["checks_tree_sha256"], checks_sha)
            self.assertEqual(merged["semantic"]["result"], "FAIL")
            self.assertTrue(merged["semantic"]["stale"])

    def test_merge_audit_without_baseline_fails(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_task(root, kind="tree")
            tree_mod.init(root, payload(), session_id="s")
            merged = tree_mod.merge_audit(root, "a1", "PASS", "AUDIT: PASS")
            self.assertIsNone(merged["tree_sha256"])
            self.assertEqual(merged["semantic"]["result"], "FAIL")
            self.assertTrue(merged["semantic"]["stale"])
            self.assertEqual(merged["result"], "fail")
            self.assertTrue(
                any("no audit baseline" in item for item in merged["findings"])
            )
            self.assertTrue(
                merged["semantic"]["message"].startswith("[no audit baseline")
            )
            self.assertTrue(tree_mod.status(root)["audit_stale"])

    def test_merge_audit_with_binding_passes(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_task(root, kind="tree")
            tree_mod.init(root, payload(), session_id="s")
            tree = state.read_json(root, state.TREE)
            for index, node in enumerate(tree["nodes"]):
                node["status"] = "done"
                node["evidence_ids"] = ["e%d" % (index + 1)]
                append_evidence(root, id="e%d" % (index + 1))
            state.store(root).write(state.TREE, tree)
            audit = tree_mod.audit(root, session_id="s")
            state.store(root).write(
                state.AUDIT_BINDING,
                {
                    "agent_id": "a1",
                    "tree_sha256": audit["checks_tree_sha256"],
                    "contract_hash": state.read_contract(root)["hash"],
                },
            )
            merged = tree_mod.merge_audit(root, "a1", "PASS", "AUDIT: PASS")
            self.assertEqual(merged["semantic"]["result"], "PASS")
            self.assertFalse(merged["semantic"]["stale"])
            self.assertEqual(merged["result"], "pass")
            self.assertEqual(merged["tree_sha256"], audit["checks_tree_sha256"])

    def test_merge_audit_legacy_hash_fallback(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_task(root, kind="tree")
            tree_mod.init(root, payload(), session_id="s")
            tree = state.read_json(root, state.TREE)
            current = hashlib.sha256(
                state.canonical(tree).encode("utf-8")
            ).hexdigest()
            state.store(root).write(
                state.AUDIT, {"result": "pass", "tree_sha256": current}
            )
            merged = tree_mod.merge_audit(root, "a1", "PASS", "AUDIT: PASS")
            # 无 AUDIT_BINDING 时 contract baseline 缺失，按 fail-closed 记 FAIL。
            self.assertEqual(merged["semantic"]["result"], "FAIL")
            self.assertTrue(merged["semantic"]["stale"])
            self.assertIn("no contract baseline", merged["semantic"]["message"])
            self.assertEqual(merged["tree_sha256"], current)
            self.assertEqual(merged["checks_tree_sha256"], current)
            state.store(root).write(
                state.AUDIT, {"result": "pass", "tree_sha256": "old"}
            )
            merged = tree_mod.merge_audit(root, "a1", "PASS", "AUDIT: PASS")
            self.assertEqual(merged["semantic"]["result"], "FAIL")
            self.assertEqual(merged["tree_sha256"], "old")

    def test_status_audit_stale_prefers_checks_hash(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_task(root, kind="tree")
            tree_mod.init(root, payload(), session_id="s")
            tree = state.read_json(root, state.TREE)
            current = hashlib.sha256(
                state.canonical(tree).encode("utf-8")
            ).hexdigest()
            state.store(root).write(
                state.AUDIT,
                {
                    "result": "pass",
                    "tree_sha256": current,
                    "checks_tree_sha256": "old",
                },
            )
            self.assertTrue(tree_mod.status(root)["audit_stale"])
            state.store(root).write(
                state.AUDIT, {"result": "pass", "tree_sha256": current}
            )
            self.assertFalse(tree_mod.status(root)["audit_stale"])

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
            with patched_gate(root):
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

    def test_close_requires_passing_gate(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_task(root, kind="tree")
            tree_mod.init(root, payload(), session_id="s")
            with patched_gate(root, "fail"):
                with self.assertRaises(tree_mod.TreeError):
                    tree_mod.close(root, session_id="s")
            self.assertFalse((state_dir(root) / "archive").exists())
            self.assertTrue((state_dir(root) / "tree.json").is_file())
            self.assertEqual(state.read_mode(root)["kind"], "tree")

    def test_close_copy_failure_keeps_tree_and_kind(self):
        for fail_after in (0, 1, 2, 3):
            with self.subTest(fail_after=fail_after):
                with tempfile.TemporaryDirectory() as d:
                    root = pathlib.Path(d)
                    setup_task(root, kind="tree")
                    tree_mod.init(root, payload(), session_id="s")
                    state.store(root).write(state.GATE, {"result": "pass"})
                    state.store(root).write(state.AUDIT, {"result": "pass"})
                    state.store(root).write(
                        state.AUDIT_BINDING, {"agent_id": "a", "tree_sha256": "x"}
                    )
                    calls = {"n": 0}

                    def flaky(*_args, **_kwargs):
                        if calls["n"] == fail_after:
                            raise OSError("boom")
                        calls["n"] += 1
                        return None

                    with patched_gate(root):
                        with mock.patch.object(
                            tree_mod.shutil, "copy2", side_effect=flaky
                        ):
                            with self.assertRaises(OSError):
                                tree_mod.close(root, session_id="s")
                        self.assertTrue((state_dir(root) / "tree.json").is_file())
                        self.assertEqual(state.read_mode(root)["kind"], "tree")
                        result = tree_mod.close(root, session_id="s")
                    self.assertTrue(result["closed"])
                    self.assertTrue(
                        (pathlib.Path(result["archived"]) / "gate.json").is_file()
                    )

    def test_tree_cli_status_and_audit_exit_codes(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_task(root, kind="tree")
            tree_mod.init(root, payload(), session_id="s")
            code, out, err = cli_call(root, ["tree", "status", "--json"])
            self.assertEqual(code, 0, err)
            self.assertEqual(json.loads(out)["nodes"], 2)
            code, out, err = cli_call(root, ["tree", "audit", "--json"])
            self.assertEqual(code, 1, err)
            self.assertEqual(json.loads(out)["result"], "fail")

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
