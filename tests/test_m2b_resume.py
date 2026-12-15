"""M2b：保留状态的 resume 与 owner 会话切换。"""

import io
import json
import pathlib
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
TESTS = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "plugin" / "scripts"))
sys.path.insert(0, str(TESTS))

from p2b2_support import setup_task  # noqa: E402
from p3_support import base_payload, context_text, env  # noqa: E402
from spec_loop import cli, handlers, runtime, state, tree as tree_mod  # noqa: E402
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
    "ownership_conflicts.json",
    "fingerprints.json",
)


def tree_payload():
    return {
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


def own_by(root, session):
    mode = state.read_mode(root)
    mode["session_id"] = session
    state.write_mode(root, mode)


def snapshot(root):
    out = {}
    for name in PRODUCTS:
        path = state_dir(root) / name
        if path.is_file():
            out[name] = path.read_bytes()
    return out


def cli_call(root, argv):
    out = io.StringIO()
    err = io.StringIO()
    with mock.patch.object(cli.gitread, "toplevel", lambda _cwd: root):
        code = cli.main(
            ["--cwd", str(root)] + argv,
            env={"CLAUDE_CODE_SESSION_ID": "new"},
            stdout=out,
            stderr=err,
        )
    return code, out.getvalue(), err.getvalue()


class ResumeTest(unittest.TestCase):
    def make_task(self, kind="tree"):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = pathlib.Path(temporary.name)
        setup_task(root, kind=kind)
        if kind == "tree":
            tree_mod.init(root, tree_payload(), session_id="s")
        state.store(root).write(state.GATE, {"result": "pass"})
        state.store(root).write(state.AUDIT, {"result": "pass"})
        state.write_text(root, state.REPORT, "# report\n")
        return root

    def test_resume_force_preserves_products(self):
        root = self.make_task()
        own_by(root, "old")
        mode = state.read_mode(root)
        before_updated = mode["updated_at"]
        before_expires = mode["expires_at"]
        before = snapshot(root)
        result = state.resume_task(root, "new", force=True)
        self.assertTrue(result["resumed"])
        self.assertEqual(result["previous_session"], "old")
        after = state.read_mode(root)
        self.assertEqual(after["session_id"], "new")
        self.assertTrue(after["active"])
        self.assertEqual(after["task_id"], mode["task_id"])
        self.assertEqual(after["baseline_head"], mode["baseline_head"])
        self.assertGreaterEqual(after["updated_at"], before_updated)
        self.assertGreater(after["expires_at"], before_expires)
        self.assertEqual(snapshot(root), before)
        self.assertFalse((state_dir(root) / "archive").exists())

    def test_resume_requires_force_for_other_owner(self):
        root = self.make_task()
        own_by(root, "old")
        before = snapshot(root)
        mode_bytes = (state_dir(root) / state.MODE).read_bytes()
        with self.assertRaises(state.ResumeError):
            state.resume_task(root, "new")
        self.assertEqual((state_dir(root) / state.MODE).read_bytes(), mode_bytes)
        self.assertEqual(snapshot(root), before)

    def test_resume_same_owner_is_noop(self):
        root = self.make_task()
        mode_bytes = (state_dir(root) / state.MODE).read_bytes()
        result = state.resume_task(root, "s")
        self.assertFalse(result["resumed"])
        self.assertEqual((state_dir(root) / state.MODE).read_bytes(), mode_bytes)

    def test_resume_ownerless_binds_without_force(self):
        root = self.make_task()
        own_by(root, None)
        result = state.resume_task(root, "new")
        self.assertTrue(result["resumed"])
        self.assertEqual(state.read_mode(root)["session_id"], "new")

    def test_resume_inactive_rejected(self):
        root = self.make_task()
        mode = state.read_mode(root)
        mode["active"] = False
        state.write_mode(root, mode)
        mode_bytes = (state_dir(root) / state.MODE).read_bytes()
        with self.assertRaises(state.ResumeError):
            state.resume_task(root, "new", force=True)
        self.assertEqual((state_dir(root) / state.MODE).read_bytes(), mode_bytes)

    def test_cli_resume_reclaims_expired_tree_node(self):
        root = self.make_task()
        tree_mod.claim(root, "w1")
        value = state.read_json(root, state.TREE)
        value["nodes"][0]["lease_expires_at"] = 1.0
        value["dispatch_queue"][0]["lease_expires_at"] = 1.0
        state.store(root).write(state.TREE, value)
        state.store(root).write("ownership.json", {"w1": ["plugin/n1/x.py"]})
        own_by(root, "old")
        code, out, err = cli_call(
            root, ["resume", "--force", "--session", "new", "--json"]
        )
        self.assertEqual(code, 0, err)
        result = json.loads(out)
        self.assertTrue(result["resumed"])
        self.assertEqual(result["session_id"], "new")
        self.assertEqual(result["reclaim"]["reclaimed"], ["n1"])
        value = state.read_json(root, state.TREE)
        self.assertEqual(value["nodes"][0]["status"], "pending")
        self.assertNotIn("w1", state.read_json(root, "ownership.json") or {})
        self.assertFalse((state_dir(root) / "archive").exists())

    def test_cli_resume_does_not_reclaim_live_lease(self):
        root = self.make_task()
        tree_mod.claim(root, "w1")
        own_by(root, "old")
        code, out, err = cli_call(
            root,
            [
                "resume",
                "--force",
                "--allow-live-workers",
                "--session",
                "new",
                "--json",
            ],
        )
        self.assertEqual(code, 0, err)
        result = json.loads(out)
        self.assertEqual(result["reclaim"]["reclaimed"], [])
        value = state.read_json(root, state.TREE)
        self.assertEqual(value["nodes"][0]["status"], "running")
        self.assertEqual(value["dispatch_queue"][0]["agent_id"], "w1")

    def test_cli_resume_live_lease_requires_allow(self):
        root = self.make_task()
        tree_mod.claim(root, "w1")
        own_by(root, "old")
        code, _, err = cli_call(
            root, ["resume", "--force", "--session", "new", "--json"]
        )
        self.assertEqual(code, 2, err)
        self.assertIn("live workers", err)
        self.assertEqual(state.read_mode(root)["session_id"], "old")
        value = state.read_json(root, state.TREE)
        self.assertEqual(value["nodes"][0]["status"], "running")

    def test_cli_resume_same_owner_reclaims_expired_tree(self):
        root = self.make_task()
        tree_mod.claim(root, "w1")
        value = state.read_json(root, state.TREE)
        value["nodes"][0]["lease_expires_at"] = 1.0
        value["dispatch_queue"][0]["lease_expires_at"] = 1.0
        state.store(root).write(state.TREE, value)
        code, out, err = cli_call(
            root, ["resume", "--session", "s", "--json"]
        )
        self.assertEqual(code, 0, err)
        result = json.loads(out)
        self.assertFalse(result["resumed"])
        self.assertEqual(result["reclaim"]["reclaimed"], ["n1"])
        value = state.read_json(root, state.TREE)
        self.assertEqual(value["nodes"][0]["status"], "pending")

    def test_cli_resume_reclaim_failure_reports_partial(self):
        root = self.make_task()
        own_by(root, "old")
        with mock.patch.object(
            cli.tree_mod,
            "reclaim",
            side_effect=tree_mod.TreeError("boom"),
        ):
            code, out, err = cli_call(
                root, ["resume", "--force", "--session", "new", "--json"]
            )
        self.assertEqual(code, 1, err)
        result = json.loads(out)
        self.assertTrue(result["resumed"])
        self.assertEqual(result["session_id"], "new")
        self.assertIn("boom", result["reclaim"]["error"])

    def test_cli_resume_reclaim_oserror_reports_partial(self):
        root = self.make_task()
        own_by(root, "old")
        with mock.patch.object(
            cli.tree_mod,
            "reclaim",
            side_effect=OSError("boom"),
        ):
            code, out, err = cli_call(
                root, ["resume", "--force", "--session", "new", "--json"]
            )
        self.assertEqual(code, 1, err)
        result = json.loads(out)
        self.assertTrue(result["resumed"])
        self.assertEqual(result["session_id"], "new")
        self.assertIn("OSError", result["reclaim"]["error"])
        self.assertIn("boom", result["reclaim"]["error"])

    def test_cli_resume_tree_without_tree_json_skips_reclaim(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = pathlib.Path(temporary.name)
        setup_task(root, kind="tree")
        own_by(root, "old")
        code, out, err = cli_call(
            root, ["resume", "--force", "--session", "new", "--json"]
        )
        self.assertEqual(code, 0, err)
        result = json.loads(out)
        self.assertTrue(result["resumed"])
        self.assertEqual(
            result["reclaim"]["skipped"], "tree.json not found"
        )
        self.assertEqual(result["reclaim"]["reclaimed"], [])

    def test_cli_resume_preserves_products(self):
        root = self.make_task()
        own_by(root, "old")
        before = snapshot(root)
        code, _, err = cli_call(
            root, ["resume", "--force", "--session", "new", "--json"]
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(snapshot(root), before)
        self.assertFalse((state_dir(root) / "archive").exists())

    def test_cli_resume_ownerless_binds(self):
        root = self.make_task(kind="change")
        own_by(root, None)
        code, out, err = cli_call(
            root, ["resume", "--session", "new", "--json"]
        )
        self.assertEqual(code, 0, err)
        result = json.loads(out)
        self.assertTrue(result["resumed"])
        self.assertEqual(state.read_mode(root)["session_id"], "new")

    def test_resume_live_guard_runs_inside_lock(self):
        root = self.make_task()
        own_by(root, "old")
        seen = []

        def guard():
            with state.store(root).locked("state", timeout=0.05) as got:
                seen.append(got)
            return ["n1"]

        with self.assertRaises(state.ResumeError):
            state.resume_task(root, "new", force=True, live_guard=guard)
        self.assertEqual(seen, [False])
        self.assertEqual(state.read_mode(root)["session_id"], "old")

    def test_resume_corrupt_contract_rejected(self):
        root = self.make_task()
        own_by(root, "old")
        (state_dir(root) / state.CONTRACT).write_text("{bad", encoding="utf-8")
        mode_bytes = (state_dir(root) / state.MODE).read_bytes()
        before = snapshot(root)
        with self.assertRaises(state.ResumeError) as caught:
            state.resume_task(root, "new", force=True)
        self.assertIn("contract.json is corrupt", str(caught.exception))
        self.assertEqual(state.read_mode(root)["session_id"], "old")
        self.assertEqual((state_dir(root) / state.MODE).read_bytes(), mode_bytes)
        self.assertEqual(snapshot(root), before)

    def test_resume_corrupt_tree_rejected(self):
        root = self.make_task()
        own_by(root, "old")
        (state_dir(root) / state.TREE).write_text("{bad", encoding="utf-8")
        mode_bytes = (state_dir(root) / state.MODE).read_bytes()
        before = snapshot(root)
        with self.assertRaises(state.ResumeError) as caught:
            state.resume_task(root, "new", force=True)
        self.assertIn("tree.json is corrupt", str(caught.exception))
        self.assertEqual(state.read_mode(root)["session_id"], "old")
        self.assertEqual((state_dir(root) / state.MODE).read_bytes(), mode_bytes)
        self.assertEqual(snapshot(root), before)

    def test_resume_cross_owner_corrupt_contract_reports_corruption_first(self):
        # 损坏 JSON 的校验先于 owner/--force 校验：即使未带 --force 也报 corrupt。
        root = self.make_task()
        own_by(root, "old")
        (state_dir(root) / state.CONTRACT).write_text("{bad", encoding="utf-8")
        mode_bytes = (state_dir(root) / state.MODE).read_bytes()
        before = snapshot(root)
        with self.assertRaises(state.ResumeError) as caught:
            state.resume_task(root, "new")
        message = str(caught.exception)
        self.assertIn("contract.json is corrupt", message)
        self.assertNotIn("force", message)
        self.assertEqual((state_dir(root) / state.MODE).read_bytes(), mode_bytes)
        self.assertEqual(snapshot(root), before)

    def test_resume_cross_owner_corrupt_tree_reports_corruption_first(self):
        root = self.make_task()
        own_by(root, "old")
        (state_dir(root) / state.TREE).write_text("{bad", encoding="utf-8")
        mode_bytes = (state_dir(root) / state.MODE).read_bytes()
        before = snapshot(root)
        with self.assertRaises(state.ResumeError) as caught:
            state.resume_task(root, "new")
        message = str(caught.exception)
        self.assertIn("tree.json is corrupt", message)
        self.assertNotIn("force", message)
        self.assertEqual((state_dir(root) / state.MODE).read_bytes(), mode_bytes)
        self.assertEqual(snapshot(root), before)

    def test_resume_same_owner_corrupt_tree_rejected(self):
        root = self.make_task()
        (state_dir(root) / state.TREE).write_text("{bad", encoding="utf-8")
        mode_bytes = (state_dir(root) / state.MODE).read_bytes()
        before = snapshot(root)
        with self.assertRaises(state.ResumeError):
            state.resume_task(root, "s")
        self.assertEqual(state.read_mode(root)["session_id"], "s")
        self.assertEqual((state_dir(root) / state.MODE).read_bytes(), mode_bytes)
        self.assertEqual(snapshot(root), before)

    def test_resume_same_owner_corrupt_contract_rejected(self):
        root = self.make_task()
        (state_dir(root) / state.CONTRACT).write_text("{bad", encoding="utf-8")
        mode_bytes = (state_dir(root) / state.MODE).read_bytes()
        before = snapshot(root)
        with self.assertRaises(state.ResumeError):
            state.resume_task(root, "s")
        self.assertEqual(state.read_mode(root)["session_id"], "s")
        self.assertEqual((state_dir(root) / state.MODE).read_bytes(), mode_bytes)
        self.assertEqual(snapshot(root), before)

    def test_resume_live_guard_only_for_tree(self):
        root = self.make_task(kind="change")
        mode = state.read_mode(root)
        now = time.time()
        state.store(root).write(
            state.TREE,
            {
                "task_id": mode["task_id"],
                "nodes": [
                    {
                        "id": "n1",
                        "parent": None,
                        "covers": ["A1"],
                        "allowed_paths": ["plugin/n1/**"],
                        "status": "running",
                    }
                ],
                "dispatch_queue": [
                    {
                        "node_id": "n1",
                        "status": "running",
                        "agent_id": "w1",
                        "claimed_at": now,
                        "lease_expires_at": now + 100,
                    }
                ],
            },
        )
        own_by(root, "old")
        seen = []

        def guard():
            seen.append(True)
            return ["n1"]

        result = state.resume_task(
            root, "new", force=True, live_guard=guard
        )
        self.assertTrue(result["resumed"])
        self.assertEqual(seen, [])

    def test_cli_resume_same_owner_without_tree_json_skips_reclaim(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = pathlib.Path(temporary.name)
        setup_task(root, kind="tree")
        code, out, err = cli_call(
            root, ["resume", "--session", "s", "--json"]
        )
        self.assertEqual(code, 0, err)
        result = json.loads(out)
        self.assertFalse(result["resumed"])
        self.assertEqual(
            result["reclaim"]["skipped"], "tree.json not found"
        )

    def test_resume_guard_blocks_real_claim_attempt(self):
        root = self.make_task()
        tree_mod.claim(root, "w1")
        value = state.read_json(root, state.TREE)
        value["nodes"].append(
            {
                "id": "n2",
                "parent": None,
                "covers": ["A1"],
                "allowed_paths": ["plugin/n2/**"],
                "status": "pending",
                "attempts": 0,
                "evidence_ids": [],
            }
        )
        value["dispatch_queue"].append(
            {"node_id": "n2", "status": "pending"}
        )
        state.store(root).write(state.TREE, value)
        own_by(root, "old")
        results = []
        spawned = []

        def guard():
            def attempt():
                results.append(
                    runtime.process(
                        base_payload(
                            root,
                            "SubagentStart",
                            session="old",
                            agent_id="w2",
                            agent_type="spec-loop:tree-worker",
                        ),
                        env(root),
                        handler=lambda item: handlers.handle(item, env(root)),
                    )
                )

            thread = threading.Thread(target=attempt, daemon=True)
            spawned.append(thread)
            thread.start()
            thread.join(timeout=2)
            return ["n1"]

        with mock.patch.dict(runtime.WAITS, {"SubagentStart": 0.05}):
            with self.assertRaises(state.ResumeError):
                state.resume_task(
                    root, "new", force=True, live_guard=guard
                )
        # 锁释放后确认线程最终结束，避免慢机依赖 join(2) 的偶发结果。
        self.assertEqual(len(spawned), 1)
        spawned[0].join(timeout=10)
        self.assertFalse(spawned[0].is_alive())
        self.assertTrue(results)
        self.assertIn("锁超时", context_text(results[0]))
        value = state.read_json(root, state.TREE)
        n2 = next(node for node in value["nodes"] if node["id"] == "n2")
        self.assertEqual(n2["status"], "pending")
        self.assertFalse(
            any(
                item.get("agent_id") == "w2"
                for item in value["dispatch_queue"]
            )
        )

    def test_tree_live_workers_helper(self):
        root = self.make_task()
        tree_mod.claim(root, "w1")
        self.assertEqual(tree_mod.live_workers(root), ["n1"])
        value = state.read_json(root, state.TREE)
        value["nodes"][0]["lease_expires_at"] = 1.0
        value["dispatch_queue"][0]["lease_expires_at"] = 1.0
        state.store(root).write(state.TREE, value)
        self.assertEqual(tree_mod.live_workers(root), [])

    def test_cli_resume_change_task_has_no_reclaim(self):
        root = self.make_task(kind="change")
        own_by(root, "old")
        code, out, err = cli_call(
            root, ["resume", "--force", "--session", "new", "--json"]
        )
        self.assertEqual(code, 0, err)
        result = json.loads(out)
        self.assertTrue(result["resumed"])
        self.assertIsNone(result["reclaim"])
        self.assertEqual(state.read_mode(root)["session_id"], "new")

    def test_cli_resume_without_force_exits_2(self):
        root = self.make_task()
        own_by(root, "old")
        code, _, err = cli_call(
            root, ["resume", "--session", "new", "--json"]
        )
        self.assertEqual(code, 2, err)
        self.assertIn("force", err)
        self.assertEqual(state.read_mode(root)["session_id"], "old")

    def test_cli_resume_inactive_exits_2(self):
        root = self.make_task()
        mode = state.read_mode(root)
        mode["active"] = False
        state.write_mode(root, mode)
        code, _, err = cli_call(
            root, ["resume", "--force", "--session", "new", "--json"]
        )
        self.assertEqual(code, 2, err)
        self.assertIn("not active", err)

    def test_session_start_hint_mentions_resume(self):
        root = self.make_task()
        own_by(root, "old")
        out = handlers.handle(
            base_payload(root, "SessionStart", session="new"), env(root)
        )
        text = context_text(out)
        self.assertIn("resume --force", text)
        self.assertIn("arm --takeover", text)


if __name__ == "__main__":
    unittest.main()
