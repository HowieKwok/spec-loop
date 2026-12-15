"""M3b：ownership 债务、主会话 shell 写入、冲突披露与语义审计绑定。"""

import hashlib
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

from p2b2_support import setup_task  # noqa: E402
from p3_support import base_payload, context_text, env, frozen, is_deny  # noqa: E402
from spec_loop import bundle, gate as gate_mod, handlers, report as report_mod, rules, runtime, state, tree as tree_mod  # noqa: E402
from spec_loop.paths import state_dir  # noqa: E402


def tree_payload(nodes):
    return {"nodes": nodes, "edges": []}


def node(node_id, allowed, status="pending", evidence_ids=None):
    return {
        "id": node_id,
        "parent": None,
        "covers": ["A1", "A2"],
        "allowed_paths": list(allowed),
        "status": status,
        "evidence_ids": list(evidence_ids or []),
    }


def bind(root, node_id, *agents):
    value = state.read_json(root, state.TREE)
    queue = value.setdefault("dispatch_queue", [])
    now = time.time()
    for agent in agents:
        entry = next(
            (
                item
                for item in queue
                if item.get("node_id") == node_id
                and item.get("agent_id") == agent
            ),
            None,
        )
        if entry is None:
            entry = {"node_id": node_id, "agent_id": agent}
            queue.append(entry)
        entry.update(
            {
                "status": "running",
                "claimed_at": now,
                "lease_expires_at": now + 600,
            }
        )
    for item in value["nodes"]:
        if item.get("id") == node_id:
            item["status"] = "running"
    state.store(root).write(state.TREE, value)


def edit_payload(root, tool, path, agent=None, agent_type=None, event="PreToolUse", **extra):
    fields = {
        "tool_name": tool,
        "tool_input": {"file_path": str(root / path)},
    }
    if agent:
        fields["agent_id"] = agent
    if agent_type:
        fields["agent_type"] = agent_type
    fields.update(extra)
    return base_payload(root, event, session="s", **fields)


def shell_payload(root, command, event="PostToolUse", **extra):
    fields = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
    }
    fields.update(extra)
    return base_payload(root, event, session="s", **fields)


def make_tree(root, nodes):
    setup_task(root, kind="tree", allowed=("plugin/**", "a.py"))
    tree_mod.init(root, tree_payload(nodes), session_id="s")


class OwnershipDebtTest(unittest.TestCase):
    def make_root(self, allowed=("a.py",)):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = pathlib.Path(temporary.name)
        setup_task(root, kind="tree", allowed=("plugin/**", "a.py"))
        tree_mod.init(
            root,
            tree_payload([node("n1", allowed)]),
            session_id="s",
        )
        return root

    def test_worker_ownership_keyed_by_node_and_retry_inherits(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = pathlib.Path(temporary.name)
        mode, _, fp = setup_task(
            root, kind="tree", allowed=("plugin/**", "a.py")
        )
        tree_mod.init(
            root,
            tree_payload([node("n1", ["a.py"])]),
            session_id="s",
        )
        bind(root, "n1", "w1")
        pre = edit_payload(
            root, "Edit", "a.py", agent="w1",
            agent_type="spec-loop:tree-worker",
        )
        self.assertEqual(handlers.handle(pre, env(root)), {})
        post = edit_payload(
            root, "Edit", "a.py", agent="w1",
            agent_type="spec-loop:tree-worker",
            event="PostToolUse", **frozen(fp),
        )
        self.assertEqual(handlers.handle(post, env(root)), {})
        ownership = state.read_json(root, "ownership.json")
        self.assertEqual(ownership.get("node:n1"), ["a.py"])
        self.assertNotIn("w1", ownership)

        # 同节点重试的新 worker 继承该节点 ownership。
        bind(root, "n1", "w2")
        retry = edit_payload(
            root, "Edit", "a.py", agent="w2",
            agent_type="spec-loop:tree-worker",
        )
        self.assertEqual(handlers.handle(retry, env(root)), {})

    def test_worker_conflict_and_invalid_ownership_fail_closed(self):
        root = self.make_root()
        bind(root, "n1", "w1")
        pre = edit_payload(
            root, "Edit", "a.py", agent="w1",
            agent_type="spec-loop:tree-worker",
        )
        main_pre = edit_payload(root, "Edit", "a.py")

        for ownership in (
            {"node:n2": ["a.py"]},
            {"main": ["a.py"]},
            {"node:n1": "a.py"},
            "{bad",
        ):
            with self.subTest(ownership=ownership):
                if isinstance(ownership, str):
                    pathlib.Path(
                        state.store(root).path("ownership.json")
                    ).write_text(ownership, encoding="utf-8")
                else:
                    state.store(root).write("ownership.json", ownership)
                out = handlers.handle(pre, env(root))
                self.assertTrue(is_deny(out), out)
                reason = (out.get("hookSpecificOutput") or {}).get(
                    "permissionDecisionReason", ""
                )
                if ownership in ("{bad", {"node:n1": "a.py"}):
                    self.assertIn("ownership", reason)
                # main 不受 worker ownership 状态影响。
                self.assertEqual(handlers.handle(main_pre, env(root)), {})

        state.store(root).write(
            "ownership.json", {"node:n1": ["a.py"], "main": ["a.py"]}
        )
        self.assertEqual(handlers.handle(pre, env(root)), {})

    def test_posthoc_conflict_recorded_and_disclosed(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = pathlib.Path(temporary.name)
        setup_task(root, kind="tree", allowed=("plugin/**", "a.py"))
        tree_mod.init(
            root,
            tree_payload([node("n1", ["a.py"])]),
            session_id="s",
        )
        bind(root, "n1", "w1")
        state.store(root).write("ownership.json", {"main": ["a.py"]})
        post = edit_payload(
            root, "Edit", "a.py", agent="w1",
            agent_type="spec-loop:tree-worker",
            event="PostToolUse", **frozen({"diff_sha256": "fp", "git_head": "head1"}),
        )
        self.assertEqual(handlers.handle(post, env(root)), {})
        self.assertTrue(
            any(item.get("kind") == "edit" for item in state.read_evidence(root))
        )
        ownership = state.read_json(root, "ownership.json")
        self.assertIn("a.py", ownership["node:n1"])
        conflicts = state.store(root).read("ownership_conflicts.json")
        self.assertIsInstance(conflicts, list)
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(conflicts[0]["path"], "a.py")
        self.assertEqual(conflicts[0]["actor"], "node:n1")
        self.assertIn("main", conflicts[0]["owners"])
        summary = state.status_summary(root)
        self.assertEqual(summary["ownership_conflicts"]["count"], 1)
        self.assertIn("a.py", summary["ownership_conflicts"]["paths"])

        state.store(root).write(state.GATE, {"result": "fail"})
        fp = {"diff_sha256": "fp", "git_head": "head1", "files": {}, "entries": []}
        with mock.patch.object(
            report_mod.fingerprint,
            "code_fingerprint",
            lambda _root: dict(fp),
        ):
            result = report_mod.build(root)
        text = pathlib.Path(result["path"]).read_text(encoding="utf-8")
        self.assertIn("ownership 冲突", text)
        self.assertIn("a.py", text)

    def test_main_shell_writes_recorded_when_recognizable(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = pathlib.Path(temporary.name)
        setup_task(root, allowed=("plugin/**",))
        commands = [
            ("echo hi > plugin/a.py", "plugin/a.py"),
            ("echo hi >> plugin/b.py", "plugin/b.py"),
            ("tee plugin/c.py", "plugin/c.py"),
            ("cp src.txt plugin/d.py", "plugin/d.py"),
            ("mv plugin/old.py plugin/e.py", "plugin/e.py"),
            ("sed -i s/a/b/ plugin/f.py", "plugin/f.py"),
        ]
        for command, expected in commands:
            with self.subTest(command=command):
                handlers.handle(
                    shell_payload(root, command, event="PostToolUse"),
                    env(root),
                )
                ownership = state.read_json(root, "ownership.json") or {}
                self.assertIn(expected, ownership.get("main", []))
        handlers.handle(
            shell_payload(
                root, "python -c \"open('plugin/g.py','w')\"",
                event="PostToolUse",
            ),
            env(root),
        )
        ownership = state.read_json(root, "ownership.json") or {}
        self.assertNotIn("plugin/g.py", ownership.get("main", []))
        self.assertNotIn(".claude/state/spec-loop/x", ownership.get("main", []))
        # 失败事件不记录 shell ownership，避免误伤 worker。
        handlers.handle(
            shell_payload(
                root, "echo hi > plugin/failed.py", event="PostToolUseFailure"
            ),
            env(root),
        )
        ownership = state.read_json(root, "ownership.json") or {}
        self.assertNotIn("plugin/failed.py", ownership.get("main", []))

    def test_main_shell_write_and_conflict_through_runtime(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = pathlib.Path(temporary.name)
        _, _, fp = setup_task(root, allowed=("plugin/**",))
        payload = shell_payload(
            root, "echo hi > plugin/runtime.py", event="PostToolUse"
        )
        self.assertEqual(runtime.handle(payload, env(root)), {})
        ownership = state.read_json(root, "ownership.json")
        self.assertIn("plugin/runtime.py", ownership.get("main", []))
        state.store(root).write(
            "ownership.json", {"node:n1": ["plugin/runtime.py"]}
        )
        runtime.handle(
            shell_payload(
                root, "echo hi >> plugin/runtime.py", event="PostToolUse"
            ),
            env(root),
        )
        conflicts = state.store(root).read("ownership_conflicts.json")
        self.assertEqual(len(conflicts), 1)
        self.assertEqual(conflicts[0]["path"], "plugin/runtime.py")
        self.assertEqual(conflicts[0]["actor"], "main")
        self.assertIn("echo hi", conflicts[0]["command"])

    def test_powershell_backslash_shell_write(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = pathlib.Path(temporary.name)
        setup_task(root, allowed=("plugin/**",))
        payload = base_payload(
            root,
            "PostToolUse",
            session="s",
            tool_name="PowerShell",
            tool_input={"command": "echo hi > plugin\\win.py"},
        )
        handlers.handle(payload, env(root))
        ownership = state.read_json(root, "ownership.json") or {}
        self.assertIn("plugin/win.py", ownership.get("main", []))

    def test_shell_write_with_corrupt_ownership_logs_and_conflicts(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = pathlib.Path(temporary.name)
        setup_task(root, allowed=("plugin/**",))
        pathlib.Path(state.store(root).path("ownership.json")).write_text(
            "{bad", encoding="utf-8"
        )
        with mock.patch.object(handlers.common, "record_error") as logged:
            handlers.handle(
                shell_payload(root, "echo hi > plugin/x.py"),
                env(root),
            )
        self.assertTrue(logged.called)
        conflicts = state.store(root).read("ownership_conflicts.json")
        self.assertEqual(conflicts[0]["path"], "plugin/x.py")
        self.assertEqual(conflicts[0]["owners"], ["<invalid>"])
        self.assertEqual(conflicts[0]["actor"], "main")

    def test_written_paths_edge_cases(self):
        self.assertEqual(
            rules.written_paths("echo hi>plugin/nospace.py"),
            ["plugin/nospace.py"],
        )
        self.assertEqual(rules.written_paths('grep "a > b" plugin/a.py'), [])
        self.assertEqual(
            rules.written_paths("cp src dst 2>/dev/null"),
            ["dst"],
        )
        self.assertEqual(
            rules.written_paths("cp src dst 2>&1"),
            ["dst"],
        )
        self.assertEqual(
            rules.written_paths("cp -t plugin/dir plugin/src.py"),
            ["plugin/dir/src.py"],
        )
        self.assertEqual(
            rules.written_paths("cp plugin/src.py plugin/dir/"),
            ["plugin/dir/src.py"],
        )
        self.assertIn(
            "plugin/f.py",
            rules.written_paths(
                "sed -i --expression=s/a/b/ plugin/f.py"
            ),
        )
        for sed_cmd, expected in (
            ("sed --in-place s/a/b/ plugin/x.py", "plugin/x.py"),
            ("sed -Ei s/a/b/ plugin/y.py", "plugin/y.py"),
            ("sed -ri s/a/b/ plugin/z.py", "plugin/z.py"),
            ("sed -i -e's/a/b/' plugin/w.py", "plugin/w.py"),
        ):
            with self.subTest(sed_cmd=sed_cmd):
                self.assertIn(expected, rules.written_paths(sed_cmd))
        # heredoc 正文、注释与反引号内容不当作顶层写入。
        heredoc = "cat > plugin/a.py <<'EOF'\ncp old plugin/b.py\nEOF\n"
        self.assertEqual(rules.written_paths(heredoc), ["plugin/a.py"])
        self.assertEqual(
            rules.written_paths("echo hi > plugin/a.py # cp old plugin/c.py"),
            ["plugin/a.py"],
        )
        self.assertEqual(
            rules.written_paths(
                "echo `echo hi > plugin/bt.py` > plugin/out.py"
            ),
            ["plugin/out.py"],
        )
        self.assertEqual(
            rules.written_paths("cd plugin && sed -i s/a/b/ f.py"),
            ["plugin/f.py"],
        )
        self.assertEqual(
            rules.written_paths("cd $DIR && sed -i s/a/b/ f.py"),
            [],
        )
        self.assertEqual(
            rules.written_paths(
                "echo hi > plugin\\win.py", tool_name="PowerShell"
            ),
            ["plugin/win.py"],
        )
        self.assertEqual(
            rules.written_paths("echo hi >& plugin/amp.py"),
            ["plugin/amp.py"],
        )
        self.assertEqual(rules.written_paths("echo hi >&2"), [])
        self.assertEqual(
            rules.written_paths("cat <<< 'x' > plugin/here.py"),
            ["plugin/here.py"],
        )
        self.assertEqual(
            rules.written_paths(
                "cat > plugin/a.py <<\\EOF\ncp old plugin/b.py\nEOF\n"
            ),
            ["plugin/a.py"],
        )
        self.assertIn(
            "plugin/pw.py",
            rules.written_paths(
                "1 << 2\necho hi > plugin/pw.py",
                tool_name="PowerShell",
            ),
        )
        self.assertIn(
            "plugin/g.py", rules.written_paths("sed -i -f script.sed plugin/g.py")
        )
        self.assertIn(
            "plugin/h.py",
            rules.written_paths("sed -i --file=script.sed plugin/h.py"),
        )
        self.assertEqual(
            rules.written_paths(
                "(cd plugin && sed -i s/a/b/ f.py); echo hi > g.py"
            ),
            ["plugin/f.py", "g.py"],
        )
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            (root / "plugin" / "dir").mkdir(parents=True)
            (root / "plugin" / "a.py").write_text("a", encoding="utf-8")
            (root / "plugin" / "b.py").write_text("b", encoding="utf-8")
            self.assertEqual(
                rules.written_paths(
                    "cp plugin/src.py plugin/dir", root=str(root)
                ),
                ["plugin/dir/src.py"],
            )
            absolute = str(root / "plugin" / "dir").replace("\\", "/")
            self.assertEqual(
                rules.written_paths(
                    "cp plugin/src.py %s" % absolute, root=str(root)
                ),
                [absolute + "/src.py"],
            )
            self.assertEqual(
                rules.written_paths(
                    "sed -i s/x/y/ plugin/*.py", root=str(root)
                ),
                ["plugin/a.py", "plugin/b.py"],
            )
            self.assertEqual(
                rules.written_paths(
                    "sed -i s/x/y/ plugin/*.txt", root=str(root)
                ),
                [],
            )
            self.assertEqual(
                rules.written_paths(
                    "cd plugin && sed -i s/x/y/ *.py", root=str(root)
                ),
                ["plugin/a.py", "plugin/b.py"],
            )
            (root / "plugin" / "src" / "sub").mkdir(parents=True)
            (root / "plugin" / "src" / "a.py").write_text("a", encoding="utf-8")
            (root / "plugin" / "src" / "sub" / "b.py").write_text(
                "b", encoding="utf-8"
            )
            self.assertEqual(
                rules.written_paths(
                    "cp -r plugin/src plugin/dst", root=str(root)
                ),
                ["plugin/dst/a.py", "plugin/dst/sub/b.py"],
            )
            self.assertEqual(
                rules.written_paths(
                    "cp -r plugin/src plugin/dir", root=str(root)
                ),
                ["plugin/dir/src/a.py", "plugin/dir/src/sub/b.py"],
            )
        self.assertEqual(
            rules.written_paths("cd /tmp && cd plugin && sed -i s/a/b/ f.py"),
            [],
        )
        self.assertEqual(
            rules.written_paths("cd plugin && cd .. && echo hi > g.py"),
            ["g.py"],
        )
        self.assertEqual(
            rules.written_paths("echo $(date)#x > plugin/out.py"),
            ["plugin/out.py"],
        )
        self.assertEqual(
            rules.written_paths("echo `date`#x > plugin/out.py"),
            ["plugin/out.py"],
        )
        self.assertEqual(rules.written_paths("echo hi > ~/x"), [])
        self.assertEqual(rules.written_paths("echo hi 2>& 1"), [])
        self.assertEqual(
            rules.written_paths("echo 'path\\' > plugin/ok.py"),
            ["plugin/ok.py"],
        )

    def test_freeze_ownership_only_skips_fingerprint_and_response(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = pathlib.Path(temporary.name)
        setup_task(root, allowed=("plugin/**",))
        payload = shell_payload(
            root, "echo hi > plugin/queued.py", event="PostToolUse"
        )
        payload["tool_response"] = {"stdout": "X" * 5000, "stderr": "Y"}
        with mock.patch.object(
            handlers.fingerprint,
            "code_fingerprint",
            side_effect=AssertionError("fingerprint should be skipped"),
        ):
            prepared = handlers.freeze(payload, env(root))
        self.assertTrue(prepared.get("_spec_loop_skip_fingerprint"))
        self.assertNotIn("tool_response", prepared)
        self.assertLessEqual(
            len(prepared["tool_input"]["command"]), 8192
        )
        self.assertEqual(
            prepared.get("_spec_loop_shell_paths"), ["plugin/queued.py"]
        )

    def test_long_command_paths_resolved_before_truncation(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = pathlib.Path(temporary.name)
        setup_task(root, allowed=("plugin/**",))
        command = "echo " + "X" * 9000 + " > plugin/late.py"
        payload = shell_payload(root, command, event="PostToolUse")
        with mock.patch.object(
            handlers.fingerprint,
            "code_fingerprint",
            side_effect=AssertionError("fingerprint should be skipped"),
        ):
            prepared = handlers.freeze(payload, env(root))
        self.assertLessEqual(len(prepared["tool_input"]["command"]), 8192)
        self.assertIn("plugin/late.py", prepared["_spec_loop_shell_paths"])
        handlers.handle(prepared, env(root))
        ownership = state.read_json(root, "ownership.json") or {}
        self.assertIn("plugin/late.py", ownership.get("main", []))

    def test_corrupt_conflict_file_is_backed_up(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = pathlib.Path(temporary.name)
        setup_task(root, allowed=("plugin/**",))
        conflict_path = state_dir(root) / state.OWNERSHIP_CONFLICTS
        conflict_path.write_text("{bad", encoding="utf-8")
        handlers._record_conflict(
            root, "plugin/a.py", {"main"}, "main", command="Bash", event_time=1
        )
        backups = list(state_dir(root).glob("ownership_conflicts.json.corrupt.*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), "{bad")
        items = json.loads(conflict_path.read_text(encoding="utf-8"))
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["path"], "plugin/a.py")
        # 相同冲突去重，不无限追加。
        handlers._record_conflict(
            root, "plugin/a.py", {"main"}, "main", command="Bash", event_time=2
        )
        self.assertEqual(
            len(json.loads(conflict_path.read_text(encoding="utf-8"))), 1
        )
        # 损坏文件改名后写入失败时恢复原文件，并按调用方 env 记录错误日志。
        conflict_path.write_text("{bad2", encoding="utf-8")
        custom_env = {"SPEC_LOOP_HOME": str(root / "home")}
        with mock.patch.object(
            state.Store, "write", side_effect=RuntimeError("disk")
        ), mock.patch.object(handlers.common, "record_error") as logged:
            handlers._record_conflict(
                root,
                "plugin/b.py",
                {"main"},
                "main",
                command="Bash",
                event_time=3,
                env=custom_env,
            )
        self.assertEqual(
            conflict_path.read_text(encoding="utf-8"), "{bad2"
        )
        self.assertTrue(any(call.args[0] == custom_env for call in logged.call_args_list))
        # report 对非列表 owners 降级显示，不抛异常。
        state.store(root).write(state.GATE, {"result": "fail"})
        state.store(root).write(
            state.OWNERSHIP_CONFLICTS,
            [{"path": "x.py", "owners": "main", "actor": "node:n1"}],
        )
        fp = {"diff_sha256": "fp", "git_head": "head1", "files": {}, "entries": []}
        with mock.patch.object(
            report_mod.fingerprint,
            "code_fingerprint",
            lambda _root: dict(fp),
        ):
            result = report_mod.build(root)
        text = pathlib.Path(result["path"]).read_text(encoding="utf-8")
        self.assertIn("owner=main", text)

    def test_reclaim_purges_node_ownership(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = pathlib.Path(temporary.name)
        setup_task(root, kind="tree", allowed=("plugin/**", "a.py"))
        tree_mod.init(
            root,
            tree_payload([node("n1", ["a.py"])]),
            session_id="s",
        )
        bind(root, "n1", "w1")
        value = state.read_json(root, state.TREE)
        value["nodes"][0]["lease_expires_at"] = 1.0
        value["dispatch_queue"][0]["lease_expires_at"] = 1.0
        state.store(root).write(state.TREE, value)
        state.store(root).write(
            "ownership.json",
            {"node:n1": ["a.py"], "w1": ["a.py"], "main": ["b.py"]},
        )
        result = tree_mod.reclaim(root, session_id="s")
        self.assertEqual(result["reclaimed"], ["n1"])
        ownership = state.read_json(root, "ownership.json")
        self.assertNotIn("node:n1", ownership)
        self.assertNotIn("w1", ownership)
        self.assertIn("main", ownership)

    def test_claim_retry_inherits_node_ownership(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = pathlib.Path(temporary.name)
        setup_task(root, kind="tree", allowed=("plugin/**", "a.py"))
        tree_mod.init(
            root,
            tree_payload([node("n1", ["a.py"])]),
            session_id="s",
        )
        with state.store(root).locked("state", timeout=2.0):
            first = tree_mod.claim(root, "w1")
        self.assertEqual(first["id"], "n1")
        state.store(root).write("ownership.json", {"node:n1": ["a.py"]})
        value = state.read_json(root, state.TREE)
        value["nodes"][0]["lease_expires_at"] = 1.0
        value["dispatch_queue"][0]["lease_expires_at"] = 1.0
        state.store(root).write(state.TREE, value)
        with state.store(root).locked("state", timeout=2.0):
            retry = tree_mod.claim(root, "w2")
        self.assertEqual(retry["id"], "n1")
        ownership = state.read_json(root, "ownership.json")
        self.assertEqual(ownership.get("node:n1"), ["a.py"])

    def test_claim_auto_reclaim_preserves_multiple_node_ownerships(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = pathlib.Path(temporary.name)
        setup_task(root, kind="tree", allowed=("plugin/**", "a.py", "b.py"))
        tree_mod.init(
            root,
            tree_payload([node("n1", ["a.py"]), node("n2", ["b.py"])]),
            session_id="s",
        )
        with state.store(root).locked("state", timeout=2.0):
            first = tree_mod.claim(root, "w1")
            second = tree_mod.claim(root, "w2")
        self.assertEqual(sorted([first["id"], second["id"]]), ["n1", "n2"])
        value = state.read_json(root, state.TREE)
        for item in value["nodes"]:
            item["lease_expires_at"] = 1.0
        for item in value["dispatch_queue"]:
            item["lease_expires_at"] = 1.0
        state.store(root).write(state.TREE, value)
        state.store(root).write(
            "ownership.json",
            {"node:n1": ["a.py"], "node:n2": ["b.py"]},
        )
        with state.store(root).locked("state", timeout=2.0):
            retry = tree_mod.claim(root, "w3")
        self.assertIn(retry["id"], ("n1", "n2"))
        ownership = state.read_json(root, "ownership.json")
        self.assertEqual(ownership.get("node:n1"), ["a.py"])
        self.assertEqual(ownership.get("node:n2"), ["b.py"])


class SemanticBindingTest(unittest.TestCase):
    def make_tree_task(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = pathlib.Path(temporary.name)
        mode, contract, fp = setup_task(
            root, kind="tree", allowed=("plugin/**",)
        )
        tree_mod.init(
            root,
            tree_payload(
                [
                    node(
                        "n1",
                        ["plugin/n1/**"],
                        status="done",
                        evidence_ids=["e1"],
                    )
                ]
            ),
            session_id="s",
        )
        audit = tree_mod.audit(root, session_id="s")
        self.assertEqual(audit["result"], "pass", audit)
        tree_sha = hashlib.sha256(
            state.canonical(state.read_json(root, state.TREE)).encode("utf-8")
        ).hexdigest()
        state.store(root).write(
            state.AUDIT_BINDING,
            {
                "agent_id": "auditor-1",
                "tree_sha256": tree_sha,
                "contract_hash": contract["hash"],
            },
        )
        return root, contract, fp

    def run_gate(self, root, fp):
        with mock.patch.object(
            gate_mod.fingerprint,
            "code_fingerprint",
            lambda _root: dict(fp),
        ):
            return gate_mod.run(root, session_id="s")

    def test_merge_audit_records_contract_hash_and_agent(self):
        root, contract, fp = self.make_tree_task()
        merged = tree_mod.merge_audit(root, "auditor-1", "PASS", "AUDIT: PASS")
        semantic = merged["semantic"]
        self.assertEqual(semantic["contract_hash"], contract["hash"])
        self.assertEqual(semantic["agent_id"], "auditor-1")
        result = self.run_gate(root, fp)
        checks = {c["id"]: c for c in result["checks"]}
        self.assertEqual(checks["tree"]["status"], "pass", result)

    def test_gate_rejects_missing_or_mismatched_semantic_contract_hash(self):
        root, contract, fp = self.make_tree_task()
        tree_mod.merge_audit(root, "auditor-1", "PASS", "AUDIT: PASS")
        audit = state.read_json(root, state.AUDIT)
        del audit["semantic"]["contract_hash"]
        state.store(root).write(state.AUDIT, audit)
        result = self.run_gate(root, fp)
        checks = {c["id"]: c for c in result["checks"]}
        self.assertEqual(checks["tree"]["status"], "fail")
        self.assertIn("contract_hash", checks["tree"]["detail"])

        audit = state.read_json(root, state.AUDIT)
        audit["semantic"]["contract_hash"] = "other-hash"
        state.store(root).write(state.AUDIT, audit)
        result = self.run_gate(root, fp)
        checks = {c["id"]: c for c in result["checks"]}
        self.assertEqual(checks["tree"]["status"], "fail")
        self.assertIn("contract_hash", checks["tree"]["detail"])

    def test_legacy_semantic_without_contract_hash_stales_status_and_report(self):
        root, contract, fp = self.make_tree_task()
        tree_mod.merge_audit(root, "auditor-1", "PASS", "AUDIT: PASS")
        audit = state.read_json(root, state.AUDIT)
        del audit["semantic"]["contract_hash"]
        state.store(root).write(state.AUDIT, audit)

        info = tree_mod.status(root)
        self.assertTrue(info["semantic_stale"])
        out = handlers.handle(
            base_payload(root, "SessionStart", source="startup", session="s"),
            env(root),
        )
        text = context_text(out)
        self.assertIn("tree-auditor", text)

        def sha_json(value):
            return hashlib.sha256(
                state.canonical(value).encode("utf-8")
            ).hexdigest()

        review = state.read_json(root, state.REVIEW)
        tree_value = state.read_json(root, state.TREE)
        audit = state.read_json(root, state.AUDIT)
        bundle_sha = hashlib.sha256(
            (state_dir(root) / "review-bundle.md").read_bytes()
        ).hexdigest()
        state.store(root).write(
            state.GATE,
            {
                "result": "pass",
                "kind": "tree",
                "task_id": contract["task_id"],
                "contract_hash": contract["hash"],
                "diff_sha256": fp["diff_sha256"],
                "git_head": fp["git_head"],
                "review_bundle_sha256": bundle_sha,
                "review_sha256": sha_json(review),
                "tree_sha256": sha_json(tree_value),
                "audit_sha256": sha_json(audit),
            },
        )
        with mock.patch.object(
            state.fingerprint,
            "code_fingerprint",
            lambda _root: dict(fp),
        ):
            summary = state.status_summary(root)
        self.assertNotIn(summary["stage"], ("gate", "report"))
        with mock.patch.object(
            report_mod.fingerprint,
            "code_fingerprint",
            lambda _root: dict(fp),
        ):
            result = report_mod.build(root)
        self.assertTrue(result["gate_stale"])
        self.assertEqual(result["gate_result"], "fail")
        report_text = pathlib.Path(result["path"]).read_text(encoding="utf-8")
        self.assertIn("semantic contract_hash", report_text)

    def test_audit_binding_freezes_contract_hash(self):
        root, contract, fp = self.make_tree_task()
        out = handlers.handle(
            base_payload(
                root,
                "SubagentStart",
                session="s",
                agent_id="auditor-2",
                agent_type="spec-loop:tree-auditor",
            ),
            env(root),
        )
        self.assertEqual(out.get("hookSpecificOutput", {}).get("hookEventName"), "SubagentStart")
        binding = state.read_json(root, state.AUDIT_BINDING)
        self.assertEqual(binding["agent_id"], "auditor-2")
        self.assertEqual(binding["contract_hash"], contract["hash"])

        # 审计期间契约变化：merge 必须标 stale/FAIL，不得绑定旧 PASS 到新契约。
        tree_sha = binding["tree_sha256"]
        state.store(root).write(
            state.AUDIT_BINDING,
            {
                "agent_id": "auditor-3",
                "tree_sha256": tree_sha,
                "contract_hash": contract["hash"],
            },
        )
        changed = state.read_contract(root)
        changed["goal"] = "changed during audit"
        changed["confirmed_hash"] = state.contract_hash(changed)
        state.write_contract(root, changed)
        merged = tree_mod.merge_audit(root, "auditor-3", "PASS", "AUDIT: PASS")
        self.assertEqual(merged["semantic"]["result"], "FAIL")
        self.assertTrue(merged["semantic"]["stale"])
        self.assertIn("contract changed", merged["semantic"]["message"])
        self.assertEqual(merged["semantic"]["contract_hash"], contract["hash"])
        result = self.run_gate(root, fp)
        checks = {c["id"]: c for c in result["checks"]}
        self.assertEqual(checks["tree"]["status"], "fail")

    def test_tree_summary_marks_contract_stale(self):
        root, contract, fp = self.make_tree_task()
        tree_mod.merge_audit(root, "auditor-1", "PASS", "AUDIT: PASS")
        tree_value = state.read_json(root, state.TREE)
        audit_value = state.read_json(root, state.AUDIT)
        summary = bundle._tree_summary(tree_value, audit_value, "other-contract")
        self.assertIn("stale=True", summary)
        missing_semantic = {
            "result": "pass",
            "checks_tree_sha256": audit_value["checks_tree_sha256"],
        }
        summary = bundle._tree_summary(
            tree_value, missing_semantic, contract["hash"]
        )
        self.assertIn("stale=True", summary)

    def test_merge_audit_without_contract_binding_fails_closed(self):
        root, contract, fp = self.make_tree_task()
        tree_mod.merge_audit(root, "auditor-1", "PASS", "AUDIT: PASS")
        binding = state.read_json(root, state.AUDIT_BINDING)
        del binding["contract_hash"]
        state.store(root).write(state.AUDIT_BINDING, binding)
        merged = tree_mod.merge_audit(root, "auditor-1", "PASS", "AUDIT: PASS")
        self.assertEqual(merged["semantic"]["result"], "FAIL")
        self.assertTrue(merged["semantic"]["stale"])
        self.assertIn("no contract baseline", merged["semantic"]["message"])
        self.assertIsNone(merged["semantic"]["contract_hash"])
        result = self.run_gate(root, fp)
        checks = {c["id"]: c for c in result["checks"]}
        self.assertEqual(checks["tree"]["status"], "fail")


if __name__ == "__main__":
    unittest.main()
