"""M1 红测试：task-tree 信任闭环的预期行为。"""

import hashlib
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugin" / "scripts"))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from p2b2_support import setup_task  # noqa: E402
from p3_support import base_payload, env, is_deny  # noqa: E402
from spec_loop import gate as gate_mod, handlers, scope, state, tree as tree_mod  # noqa: E402
from spec_loop.paths import state_dir  # noqa: E402


def tree_node(
    node_id,
    parent=None,
    covers=("A1",),
    allowed=None,
    status="pending",
    evidence_ids=None,
):
    return {
        "id": node_id,
        "parent": parent,
        "covers": list(covers),
        "allowed_paths": list(allowed or ["plugin/%s/**" % node_id]),
        "status": status,
        "evidence_ids": list(evidence_ids or []),
    }


def tree_payload(nodes=None, edges=None):
    return {
        "nodes": nodes
        or [
            tree_node("n1", covers=("A1",)),
            tree_node("n2", covers=("A2",)),
        ],
        "edges": edges or [],
    }


def current_tree_sha(root):
    tree = state.read_json(root, state.TREE)
    return hashlib.sha256(state.canonical(tree).encode("utf-8")).hexdigest()


def passing_tree(root):
    """建立可过真实 gate 的树状态；返回 setup_task 的指纹。"""
    _, _, fp = setup_task(root, kind="tree", allowed=("plugin/**",))
    tree_mod.init(
        root,
        tree_payload(
            nodes=[
                tree_node(
                    "n1",
                    covers=("A1", "A2"),
                    status="done",
                    evidence_ids=["e1"],
                )
            ]
        ),
        session_id="s",
    )
    audit = tree_mod.audit(root, session_id="s")
    assert audit["result"] == "pass", audit
    state.store(root).write(
        state.AUDIT_BINDING,
        {
            "agent_id": "auditor-1",
            "tree_sha256": current_tree_sha(root),
            "contract_hash": state.read_contract(root)["hash"],
        },
    )
    merged = tree_mod.merge_audit(root, "auditor-1", "PASS", "AUDIT: PASS")
    assert (merged.get("semantic") or {}).get("result") == "PASS", merged
    return fp


class TreeTrustRedTest(unittest.TestCase):
    """这些用例在当前实现下必须失败，修复后才应通过。"""

    def make_tree(self, nodes=None, edges=None):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = pathlib.Path(temporary.name)
        setup_task(root, kind="tree", allowed=("plugin/**",))
        tree_mod.init(root, tree_payload(nodes, edges), session_id="s")
        return root

    def make_passing_root(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = pathlib.Path(temporary.name)
        return root, passing_tree(root)

    def make_bound_dependent(self, status):
        root = self.make_tree(
            nodes=[
                tree_node("n1", covers=("A1",)),
                tree_node("n2", covers=("A2",), status=status),
            ],
            edges=[{"from": "n1", "to": "n2"}],
        )
        tree = state.read_json(root, state.TREE)
        queue = tree.get("dispatch_queue")
        if not isinstance(queue, list):
            queue = []
            tree["dispatch_queue"] = queue
        queue.append({"node_id": "n2", "agent_id": "w2", "status": status})
        state.store(root).write(state.TREE, tree)
        return state.read_json(root, state.TREE)

    def test_bound_pending_waits_for_edge_source(self):
        tree = self.make_bound_dependent("pending")
        self.assertIsNone(tree_mod.first_pending(tree, "w2"))

    def test_bound_done_waits_for_edge_source(self):
        tree = self.make_bound_dependent("done")
        self.assertIsNone(tree_mod.first_pending(tree, "w2"))

    def make_deterministic_root(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = pathlib.Path(temporary.name)
        _, _, fp = setup_task(root, kind="tree", allowed=("plugin/**",))
        tree_mod.init(
            root,
            tree_payload(
                nodes=[
                    tree_node(
                        "n1",
                        covers=("A1", "A2"),
                        status="done",
                        evidence_ids=["e1"],
                    )
                ]
            ),
            session_id="s",
        )
        audit = tree_mod.audit(root, session_id="s")
        self.assertEqual(audit["result"], "pass", audit)
        return root, fp

    def test_close_rejects_missing_semantic(self):
        root, fp = self.make_deterministic_root()
        with mock.patch.object(
            gate_mod.fingerprint, "code_fingerprint", lambda _root: dict(fp)
        ):
            with self.assertRaises(tree_mod.TreeError):
                tree_mod.close(root, session_id="s")
        self.assertFalse((state_dir(root) / "archive").exists())

    def test_close_rejects_stale_semantic(self):
        root, fp = self.make_passing_root()
        tree = state.read_json(root, state.TREE)
        tree["nodes"][0]["attempts"] = 1
        state.store(root).write(state.TREE, tree)
        tree_mod.audit(root, session_id="s")
        with mock.patch.object(
            gate_mod.fingerprint, "code_fingerprint", lambda _root: dict(fp)
        ):
            with self.assertRaises(tree_mod.TreeError):
                tree_mod.close(root, session_id="s")
        self.assertFalse((state_dir(root) / "archive").exists())

    def test_close_without_gate_is_rejected(self):
        root = self.make_tree()
        fp = {"diff_sha256": "fp", "git_head": "head1", "files": {}, "entries": []}
        with mock.patch.object(
            gate_mod.fingerprint, "code_fingerprint", lambda _root: dict(fp)
        ):
            with self.assertRaises(tree_mod.TreeError):
                tree_mod.close(root, session_id="s")
        self.assertFalse((state_dir(root) / "archive").exists())

    def test_close_with_real_gate_and_semantic_pass(self):
        root, fp = self.make_passing_root()
        with mock.patch.object(
            gate_mod.fingerprint, "code_fingerprint", lambda _root: dict(fp)
        ):
            result = tree_mod.close(root, session_id="s")
        self.assertTrue(result["closed"])
        self.assertEqual(result["gate_result"], "pass")
        self.assertEqual(state.read_mode(root)["kind"], "change")
        archived = pathlib.Path(result["archived"])
        self.assertTrue((archived / "gate.json").is_file())
        self.assertFalse((state_dir(root) / "tree.json").exists())
        self.assertEqual(state.read_json(root, state.GATE)["result"], "pass")

    def test_audit_marks_semantic_stale_after_tree_change(self):
        root = self.make_tree(
            nodes=[
                tree_node(
                    "n1",
                    covers=("A1", "A2"),
                    status="done",
                    evidence_ids=["e1"],
                )
            ]
        )
        tree_mod.audit(root, session_id="s")
        state.store(root).write(
            state.AUDIT_BINDING,
            {
                "agent_id": "auditor-1",
                "tree_sha256": current_tree_sha(root),
                "contract_hash": state.read_contract(root)["hash"],
            },
        )
        tree_mod.merge_audit(root, "auditor-1", "PASS", "AUDIT: PASS")
        tree = state.read_json(root, state.TREE)
        tree["nodes"][0]["attempts"] = 1
        state.store(root).write(state.TREE, tree)
        audit = tree_mod.audit(root, session_id="s")
        self.assertTrue((audit.get("semantic") or {}).get("stale"), audit)
        self.assertTrue(tree_mod.status(root)["semantic_stale"])
        again = tree_mod.audit(root, session_id="s")
        self.assertTrue((again.get("semantic") or {}).get("stale"), again)

    def test_status_marks_semantic_stale_before_audit(self):
        root = self.make_tree(
            nodes=[
                tree_node(
                    "n1",
                    covers=("A1", "A2"),
                    status="done",
                    evidence_ids=["e1"],
                )
            ]
        )
        tree_mod.audit(root, session_id="s")
        state.store(root).write(
            state.AUDIT_BINDING,
            {
                "agent_id": "auditor-1",
                "tree_sha256": current_tree_sha(root),
                "contract_hash": state.read_contract(root)["hash"],
            },
        )
        tree_mod.merge_audit(root, "auditor-1", "PASS", "AUDIT: PASS")
        tree = state.read_json(root, state.TREE)
        tree["nodes"][0]["attempts"] = 1
        state.store(root).write(state.TREE, tree)
        status = tree_mod.status(root)
        self.assertTrue(status["semantic_stale"], status)
        self.assertFalse(
            (state.read_json(root, state.AUDIT).get("semantic") or {}).get("stale")
        )

    def test_claimed_at_bool_denied(self):
        root = self.make_tree()
        tree_mod.claim(root, "w1")
        tree = state.read_json(root, state.TREE)
        entry = next(
            item
            for item in tree["dispatch_queue"]
            if item.get("agent_id") == "w1"
        )
        entry["claimed_at"] = True
        state.store(root).write(state.TREE, tree)
        payload = base_payload(
            root,
            "PreToolUse",
            agent_id="w1",
            agent_type="spec-loop:tree-worker",
            tool_name="Edit",
            tool_input={"file_path": "plugin/n1/x.py"},
        )
        self.assertTrue(is_deny(handlers.handle(payload, env(root))))

    def test_claimed_at_non_finite_denied(self):
        values = (
            float("nan"),
            float("inf"),
            float("-inf"),
            10 ** 400,
        )
        for value in values:
            with self.subTest(claimed_at=repr(value)):
                root = self.make_tree()
                tree_mod.claim(root, "w1")
                tree = state.read_json(root, state.TREE)
                entry = next(
                    item
                    for item in tree["dispatch_queue"]
                    if item.get("agent_id") == "w1"
                )
                entry["claimed_at"] = value
                state.store(root).write(state.TREE, tree)
                payload = base_payload(
                    root,
                    "PreToolUse",
                    agent_id="w1",
                    agent_type="spec-loop:tree-worker",
                    tool_name="Edit",
                    tool_input={"file_path": "plugin/n1/x.py"},
                )
                self.assertTrue(
                    is_deny(handlers.handle(payload, env(root))), value
                )

    def test_bound_worker_inside_node_allowed(self):
        root = self.make_tree()
        tree_mod.claim(root, "w1")
        payload = base_payload(
            root,
            "PreToolUse",
            agent_id="w1",
            agent_type="spec-loop:tree-worker",
            tool_name="Edit",
            tool_input={"file_path": "plugin/n1/x.py"},
        )
        self.assertEqual(handlers.handle(payload, env(root)), {})

    def test_bound_worker_outside_node_denied(self):
        root = self.make_tree()
        tree_mod.claim(root, "w1")
        payload = base_payload(
            root,
            "PreToolUse",
            agent_id="w1",
            agent_type="spec-loop:tree-worker",
            tool_name="Edit",
            tool_input={"file_path": "plugin/n2/x.py"},
        )
        self.assertTrue(is_deny(handlers.handle(payload, env(root))))

    def test_bound_node_not_running_denied(self):
        root = self.make_tree()
        tree_mod.claim(root, "w1")
        tree = state.read_json(root, state.TREE)
        node = next(item for item in tree["nodes"] if item.get("id") == "n1")
        node["status"] = "done"
        state.store(root).write(state.TREE, tree)
        payload = base_payload(
            root,
            "PreToolUse",
            agent_id="w1",
            agent_type="spec-loop:tree-worker",
            tool_name="Edit",
            tool_input={"file_path": "plugin/n1/x.py"},
        )
        self.assertTrue(is_deny(handlers.handle(payload, env(root))))

    def test_stale_queue_binding_denied(self):
        root = self.make_tree()
        tree_mod.claim(root, "w1")
        tree = state.read_json(root, state.TREE)
        tree["dispatch_queue"].append(
            {"node_id": "n1", "agent_id": "w2", "status": "pending"}
        )
        state.store(root).write(state.TREE, tree)
        payload = base_payload(
            root,
            "PreToolUse",
            agent_id="w2",
            agent_type="spec-loop:tree-worker",
            tool_name="Edit",
            tool_input={"file_path": "plugin/n1/x.py"},
        )
        self.assertTrue(is_deny(handlers.handle(payload, env(root))))

    def test_worker_outside_contract_denied_even_if_tree_hand_edited(self):
        root = self.make_tree()
        tree_mod.claim(root, "w1")
        tree = state.read_json(root, state.TREE)
        node = next(item for item in tree["nodes"] if item.get("id") == "n1")
        node["allowed_paths"] = ["src/**"]
        state.store(root).write(state.TREE, tree)
        payload = base_payload(
            root,
            "PreToolUse",
            agent_id="w1",
            agent_type="spec-loop:tree-worker",
            tool_name="Edit",
            tool_input={"file_path": "src/x.py"},
        )
        self.assertTrue(is_deny(handlers.handle(payload, env(root))))

    def test_merge_audit_deduplicates_findings(self):
        root, _ = self.make_passing_root()
        tree_mod.merge_audit(root, "auditor-1", "FAIL", "AUDIT: FAIL")
        tree_mod.merge_audit(root, "auditor-1", "FAIL", "AUDIT: FAIL")
        audit = state.read_json(root, state.AUDIT)
        matches = [
            item
            for item in audit["findings"]
            if "tree-auditor: AUDIT: FAIL" in item
        ]
        self.assertEqual(len(matches), 1, audit["findings"])

    def test_audit_preserves_semantic(self):
        root = self.make_tree(
            nodes=[
                tree_node(
                    "n1",
                    covers=("A1", "A2"),
                    status="done",
                    evidence_ids=["e1"],
                )
            ]
        )
        audit = tree_mod.audit(root, session_id="s")
        self.assertEqual(audit["result"], "pass", audit)
        state.store(root).write(
            state.AUDIT_BINDING,
            {
                "agent_id": "auditor-1",
                "tree_sha256": current_tree_sha(root),
                "contract_hash": state.read_contract(root)["hash"],
            },
        )
        tree_mod.merge_audit(root, "auditor-1", "PASS", "AUDIT: PASS")
        audit = tree_mod.audit(root, session_id="s")
        semantic = audit.get("semantic") or {}
        self.assertEqual(semantic.get("result"), "PASS", audit)
        self.assertFalse(semantic.get("stale"), audit)

    def test_empty_covers_rejected(self):
        with self.assertRaises(tree_mod.TreeError):
            self.make_tree(
                nodes=[
                    tree_node("n1", covers=("A1", "A2")),
                    tree_node("n2", covers=()),
                ]
            )

    def test_node_path_outside_contract_rejected(self):
        with self.assertRaises(tree_mod.TreeError):
            self.make_tree(
                nodes=[
                    tree_node("n1", covers=("A1",)),
                    tree_node("n2", covers=("A2",), allowed=["src/**"]),
                ]
            )

    def test_parent_child_overlap_rejected(self):
        with self.assertRaises(tree_mod.TreeError):
            self.make_tree(
                nodes=[
                    tree_node("n1", covers=("A1",), allowed=["plugin/**"]),
                    tree_node(
                        "n2",
                        parent="n1",
                        covers=("A2",),
                        allowed=["plugin/x/**"],
                    ),
                ]
            )

    def test_cousin_overlap_rejected(self):
        with self.assertRaises(tree_mod.TreeError):
            self.make_tree(
                nodes=[
                    tree_node("r", covers=("A1",), allowed=["plugin/root/**"]),
                    tree_node("p1", parent="r", covers=("A1",), allowed=["plugin/p1/**"]),
                    tree_node("p2", parent="r", covers=("A1",), allowed=["plugin/p2/**"]),
                    tree_node("n1", parent="p1", covers=("A2",), allowed=["plugin/shared/**"]),
                    tree_node("n2", parent="p2", covers=("A2",), allowed=["plugin/shared/**"]),
                ]
            )

    def test_unbound_worker_edit_denied(self):
        root = self.make_tree()
        payload = base_payload(
            root,
            "PreToolUse",
            tool_name="Edit",
            tool_input={"file_path": "plugin/x.py"},
            agent_type="spec-loop:tree-worker",
            agent_id="w1",
        )
        out = handlers.handle(payload, env(root))
        self.assertTrue(is_deny(out), out)

    def test_scope_is_subset(self):
        self.assertTrue(scope.is_subset("plugin/a/**", "plugin/**"))
        self.assertFalse(scope.is_subset("plugin*", "plugin/**"))


if __name__ == "__main__":
    unittest.main()
