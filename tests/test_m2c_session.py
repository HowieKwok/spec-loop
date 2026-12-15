"""M2c：SessionStart 恢复摘要、树状态下一步与 compact 来源。"""

import hashlib
import pathlib
import sys
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
TESTS = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "plugin" / "scripts"))
sys.path.insert(0, str(TESTS))

from p2b2_support import setup_task  # noqa: E402
from p3_support import base_payload, context_text, env  # noqa: E402
from spec_loop import handlers, state, tree as tree_mod  # noqa: E402
from spec_loop.paths import state_dir  # noqa: E402

PRODUCTS = (
    state.CONTRACT,
    state.EVIDENCE,
    state.REVIEW,
    state.GATE,
    state.TREE,
    state.AUDIT,
    state.AUDIT_BINDING,
    state.REQUIREMENT,
    state.REPORT,
    "review-bundle.md",
    "review-text.md",
    "ownership.json",
    "fingerprints.json",
)


def snapshot(root, include_mode=False):
    names = PRODUCTS + ((state.MODE,) if include_mode else ())
    out = {}
    for name in names:
        path = state_dir(root) / name
        if path.is_file():
            out[name] = path.read_bytes()
    return out


def session_text(root, source="startup", session="s", **fields):
    out = handlers.handle(
        base_payload(root, "SessionStart", source=source, session=session, **fields),
        env(root),
    )
    return context_text(out)


def tree_hash(value):
    return hashlib.sha256(state.canonical(value).encode("utf-8")).hexdigest()


def make_tree(root, nodes, queue=None, edges=None):
    mode = state.read_mode(root)
    value = {
        "schema_version": 1,
        "task_id": mode["task_id"],
        "nodes": nodes,
        "edges": edges or [],
        "dispatch_queue": queue or [],
        "revision": 1,
        "updated_at": time.time(),
    }
    state.store(root).write(state.TREE, value)
    return value


def node(node_id, status="pending", attempts=0, **extra):
    value = {
        "id": node_id,
        "parent": None,
        "covers": ["A1"],
        "allowed_paths": ["plugin/%s/**" % node_id],
        "status": status,
        "attempts": attempts,
        "evidence_ids": [],
    }
    value.update(extra)
    return value


class SessionRecoveryTest(unittest.TestCase):
    def make_root(self, **kwargs):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = pathlib.Path(temporary.name)
        setup_task(root, **kwargs)
        return root

    def test_change_session_summary_and_next_action(self):
        root = self.make_root()
        mode = state.read_mode(root)
        state.store(root).write(
            state.GATE,
            {
                "result": "fail",
                "task_id": mode["task_id"],
                "contract_hash": state.read_contract(root)["hash"],
                "reason": "tests: missing",
            },
        )
        before = snapshot(root)
        text = session_text(root)
        self.assertIn("spec-loop 活跃", text)
        self.assertIn("kind=change", text)
        self.assertIn("task=%s" % mode["task_id"], text)
        self.assertIn("stage=", text)
        self.assertIn("gate=fail", text)
        self.assertIn("review=pass", text)
        self.assertIn("evidence pass=1", text)
        self.assertEqual(text.count("下一步:"), 1)
        self.assertIn("gate show", text)
        self.assertNotIn("tree nodes=", text)
        self.assertNotIn("lease_expired=", text)
        self.assertLess(len(text), 1000)
        self.assertEqual(snapshot(root), before)

    def test_contract_stage_next_action(self):
        root = self.make_root()
        contract = state.read_contract(root)
        contract["confirmed_at"] = None
        contract["confirmed_hash"] = None
        state.write_contract(root, contract)
        text = session_text(root)
        self.assertIn("stage=contract", text)
        self.assertIn("contract confirm --yes", text)
        self.assertEqual(text.count("下一步:"), 1)

    def test_review_pending_next_action(self):
        root = self.make_root(review_status="pending")
        text = session_text(root)
        self.assertIn("review=pending", text)
        self.assertIn("adversarial-reviewer", text)
        self.assertEqual(text.count("下一步:"), 1)

    def test_review_pending_precedes_stale_gate_failure(self):
        root = self.make_root(review_status="pending")
        state.store(root).write(state.GATE, {"result": "fail"})
        text = session_text(root)
        self.assertIn("review=pending", text)
        self.assertIn("adversarial-reviewer", text)
        self.assertNotIn("gate show", text)

    def test_gate_pass_without_scan_suggests_verify(self):
        root = self.make_root()
        mode = state.read_mode(root)
        state.store(root).write(
            state.GATE,
            {
                "result": "pass",
                "task_id": mode["task_id"],
                "contract_hash": state.read_contract(root)["hash"],
            },
        )
        text = session_text(root)
        self.assertIn("gate=pass", text)
        self.assertIn("spec-loop verify", text)

    def test_lock_timeout_writes_nothing(self):
        root = self.make_root()
        state.store(root).write(state.GATE, {"result": "fail", "revision": 3})
        before = snapshot(root, include_mode=True)
        text = session_text(root, _spec_loop_lock_timeout=True)
        self.assertIn("spec-loop 活跃", text)
        self.assertIn("下一步:", text)
        self.assertEqual(snapshot(root, include_mode=True), before)

    def test_compact_tree_summary_preserves_owner(self):
        root = self.make_root(kind="tree")
        now = time.time()
        queue = [
            {
                "node_id": "n3",
                "status": "running",
                "agent_id": "w3",
                "claimed_at": now - 1000,
                "lease_expires_at": 1.0,
            }
        ]
        edges = [{"from": "n5", "to": "n4"}]
        make_tree(
            root,
            [
                node("n1", "done"),
                node("n2", "pending", attempts=3),
                node("n3", "running"),
                node("n4", "pending"),
                node("n5", "pending"),
            ],
            queue=queue,
            edges=edges,
        )
        text_startup = session_text(root, source="startup", session="s")
        text_compact = session_text(root, source="compact", session="s")
        self.assertEqual(text_compact, text_startup)
        self.assertIn("kind=tree", text_compact)
        self.assertIn("tree nodes=5", text_compact)
        self.assertIn("blocked=", text_compact)
        self.assertIn("n4<-n5", text_compact)
        self.assertIn("lease_expired=n3", text_compact)
        self.assertIn("attempts_exhausted=n2", text_compact)
        self.assertIn("audit=missing", text_compact)
        self.assertIn("semantic=missing", text_compact)
        self.assertIn("tree reclaim", text_compact)
        self.assertEqual(text_compact.count("下一步:"), 1)
        self.assertLess(len(text_compact), 1000)
        mode = state.read_mode(root)
        self.assertEqual(mode["session_id"], "s")
        self.assertTrue(mode["active"])

    def test_compact_from_other_session_keeps_owner(self):
        root = self.make_root(kind="tree")
        make_tree(root, [node("n1")])
        text = session_text(root, source="compact", session="other")
        self.assertIn("resume --force", text)
        mode = state.read_mode(root)
        self.assertEqual(mode["session_id"], "s")
        self.assertTrue(mode["active"])

    def test_compact_fixture_payload_shape(self):
        import json

        fixture = json.loads(
            (TESTS / "fixtures" / "payloads" / "session_start_compact.json")
            .read_text(encoding="utf-8")
        )
        self.assertEqual(fixture["source"], "compact")
        self.assertIn("prompt_id", fixture)
        self.assertIn("model", fixture)
        root = self.make_root()
        fixture["session_id"] = "s"
        fixture["cwd"] = str(root)
        fixture["transcript_path"] = str(root / "transcript.jsonl")
        out = handlers.handle(fixture, env(root))
        text = context_text(out)
        self.assertIn("spec-loop 活跃", text)
        self.assertIn("下一步:", text)
        self.assertEqual(state.read_mode(root)["session_id"], "s")

    def test_tree_pending_dispatch_when_audit_pass(self):
        root = self.make_root(kind="tree")
        value = make_tree(root, [node("n1")])
        sha = tree_hash(value)
        state.store(root).write(
            state.AUDIT,
            {
                "result": "pass",
                "checks_tree_sha256": sha,
                "semantic": {
                    "result": "PASS",
                    "stale": False,
                    "tree_sha256": sha,
                },
            },
        )
        text = session_text(root)
        self.assertIn("audit=pass", text)
        self.assertIn("semantic=PASS", text)
        self.assertIn("派发 pending", text)
        self.assertIn("n1", text)

    def test_tree_pending_dispatch_before_missing_audit(self):
        # 非终态节点存在时不得建议先跑必然失败的 tree audit。
        root = self.make_root(kind="tree")
        make_tree(root, [node("n1")])
        text = session_text(root)
        self.assertIn("派发 pending", text)
        self.assertIn("n1", text)
        self.assertNotIn("tree audit", text)

    def test_tree_audit_next_action_after_all_done(self):
        root = self.make_root(kind="tree")
        make_tree(root, [node("n1", "done")])
        text = session_text(root)
        self.assertIn("tree audit", text)
        self.assertIn("tree-auditor", text)

    def test_tree_failed_and_blocked_next_actions(self):
        root = self.make_root(kind="tree")
        make_tree(root, [node("n1", "failed"), node("n2", "blocked")])
        text = session_text(root)
        self.assertIn("failed 节点", text)
        self.assertIn("n1", text)
        self.assertNotIn("tree audit", text)
        make_tree(root, [node("n1", "done"), node("n2", "blocked")])
        text = session_text(root)
        self.assertIn("blocked 节点", text)
        self.assertIn("n2", text)
        self.assertNotIn("tree audit", text)

    def test_tree_without_tree_json_guides_init(self):
        root = self.make_root(kind="tree")
        text = session_text(root)
        self.assertIn("tree=none", text)
        self.assertIn("tree init", text)

    def test_corrupt_tree_json_reports_error_without_overwrite_hint(self):
        for raw in ("{bad", "[]", "\"text\""):
            root = self.make_root(kind="tree")
            (state_dir(root) / state.TREE).write_text(raw, encoding="utf-8")
            text = session_text(root)
            self.assertIn("tree=error", text)
            self.assertNotIn("tree=none", text)
            self.assertNotIn("tree init", text)
            self.assertIn("下一步:", text)

    def test_malformed_parseable_state_does_not_crash_session_start(self):
        root = self.make_root(kind="tree")
        make_tree(root, [{"id": "n1", "status": ["bad"]}])
        contract = state.read_contract(root)
        contract["allowed_paths"] = None
        contract["test_commands"] = None
        state.store(root).write(state.CONTRACT, contract)
        text = session_text(root)
        self.assertIn("spec-loop 活跃", text)
        self.assertIn("tree nodes=1", text)
        self.assertIn("下一步:", text)
        self.assertEqual(text.count("下一步:"), 1)

    def test_verify_is_controlled_cli(self):
        self.assertIn("verify", handlers.CLI_COMMANDS)

    def test_tree_status_fields_reuse(self):
        root = self.make_root(kind="tree")
        now = time.time()
        queue = [
            {
                "node_id": "n2",
                "status": "running",
                "agent_id": "w2",
                "claimed_at": now,
                "lease_expires_at": 1.0,
            }
        ]
        make_tree(
            root,
            [node("n1", "pending", attempts=3), node("n2", "running")],
            queue=queue,
        )
        info = tree_mod.status(root)
        self.assertEqual(info["attempts_exhausted"], ["n1"])
        self.assertEqual(info["lease_expired"], ["n2"])


if __name__ == "__main__":
    unittest.main()
