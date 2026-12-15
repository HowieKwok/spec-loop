"""P2 边界：cp -r/mv 目录递归展开上限与截断日志。"""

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
from p3_support import base_payload, env as hook_env  # noqa: E402
from spec_loop import handlers, rules, state  # noqa: E402
from spec_loop.paths import state_dir  # noqa: E402


def make_files(root, rel="plugin/src", count=205):
    directory = root / rel
    directory.mkdir(parents=True, exist_ok=True)
    for i in range(count):
        (directory / ("f%03d.txt" % i)).write_text("x", encoding="utf-8")
    return directory


class ShellPathLimitRulesTest(unittest.TestCase):
    def test_under_limit_and_exact_boundary_no_warning(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_files(root, count=3)
            warnings = []
            paths = rules.written_paths(
                "cp -r plugin/src plugin/dst",
                root=str(root),
                limit=3,
                warnings=warnings,
            )
            self.assertEqual(
                paths,
                [
                    "plugin/dst/f000.txt",
                    "plugin/dst/f001.txt",
                    "plugin/dst/f002.txt",
                ],
            )
            self.assertEqual(warnings, [])

    def test_directory_expansion_truncated_at_default_limit(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_files(root, count=205)
            self.assertEqual(rules.SHELL_PATH_LIMIT, 200)
            warnings = []
            paths = rules.written_paths(
                "cp -r plugin/src plugin/dst",
                root=str(root),
                warnings=warnings,
            )
            self.assertEqual(len(paths), 200)
            self.assertEqual(len(set(paths)), 200)
            self.assertEqual(
                paths,
                ["plugin/dst/f%03d.txt" % i for i in range(200)],
            )
            self.assertEqual(len(warnings), 1)
            self.assertIn("truncated", warnings[0])
            self.assertIn("200", warnings[0])

            # 上限恰好等于文件数时不截断。
            warnings = []
            paths = rules.written_paths(
                "cp -r plugin/src plugin/dst",
                root=str(root),
                limit=205,
                warnings=warnings,
            )
            self.assertEqual(len(paths), 205)
            self.assertEqual(warnings, [])

            # mv 同时记录源与目标路径，仍受同一上限约束。
            warnings = []
            paths = rules.written_paths(
                "mv plugin/src plugin/dst",
                root=str(root),
                limit=7,
                warnings=warnings,
            )
            self.assertEqual(len(paths), 7)
            self.assertEqual(len(set(paths)), 7)
            self.assertTrue(warnings)

            # 其他写入路径同样受上限约束。
            warnings = []
            paths = rules.written_paths(
                "echo x > a.txt && echo y > b.txt && echo z > c.txt",
                root=str(root),
                limit=2,
                warnings=warnings,
            )
            self.assertEqual(paths, ["a.txt", "b.txt"])
            self.assertTrue(warnings)

    def test_mv_directory_counts_source_and_dest_paths(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            make_files(root, count=150)
            warnings = []
            paths = rules.written_paths(
                "mv plugin/src plugin/dst",
                root=str(root),
                warnings=warnings,
            )
            self.assertEqual(len(paths), 200)
            self.assertEqual(len(set(paths)), 200)
            self.assertEqual(len(warnings), 1)

            # 100 文件 mv 恰好 200 条路径（源+目标），不截断。
            small = root / "plugin" / "small"
            small.mkdir(parents=True)
            for i in range(100):
                (small / ("g%03d.txt" % i)).write_text("x", encoding="utf-8")
            warnings = []
            paths = rules.written_paths(
                "mv plugin/small plugin/out",
                root=str(root),
                warnings=warnings,
            )
            self.assertEqual(len(paths), 200)
            self.assertEqual(warnings, [])
            self.assertIn("plugin/out/g000.txt", paths)
            self.assertIn("plugin/small/g000.txt", paths)

    def test_source_dir_walk_stops_after_limit(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            (root / "plugin" / "src").mkdir(parents=True)
            visited = []

            def fake_walk(path):
                visited.append("first")
                yield str(path), [], ["f%03d.txt" % i for i in range(201)]
                visited.append("second")
                yield str(path), [], ["never.txt"]

            warnings = []
            with mock.patch.object(rules.os, "walk", fake_walk):
                paths = rules.written_paths(
                    "cp -r plugin/src plugin/dst",
                    root=str(root),
                    limit=200,
                    warnings=warnings,
                )
            self.assertEqual(visited, ["first"])
            self.assertEqual(len(paths), 200)
            self.assertTrue(warnings)


class ShellPathLimitHandlersTest(unittest.TestCase):
    def make_root(self, **kwargs):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = pathlib.Path(temporary.name)
        setup_task(root, **kwargs)
        return root

    def payload(self, root, command):
        return base_payload(
            root,
            "PostToolUse",
            session="s",
            tool_name="Bash",
            tool_input={"command": command},
        )

    def test_freeze_and_drain_truncates_queue_and_ownership_with_single_log(self):
        root = self.make_root()
        make_files(root, count=205)
        command = "cp -r plugin/src plugin/dst"
        prepared = handlers.freeze(self.payload(root, command), hook_env(root))
        self.assertFalse(prepared.get("_spec_loop_skip_queue"))
        paths = prepared.get("_spec_loop_shell_paths")
        self.assertEqual(len(paths), 200)
        log_path = root / "home" / "errors.log"
        log = log_path.read_text(encoding="utf-8")
        self.assertIn("SHELL_PATHS_TRUNCATED", log)
        self.assertEqual(log.count("SHELL_PATHS_TRUNCATED"), 1)

        handlers.handle(prepared, hook_env(root))
        ownership = state.read_json(root, "ownership.json")
        self.assertEqual(len(ownership.get("main", [])), 200)
        # 使用冻结时预计算路径排水，不再重复写截断日志。
        self.assertEqual(
            log_path.read_text(encoding="utf-8").count("SHELL_PATHS_TRUNCATED"),
            1,
        )

    def test_direct_post_tool_use_truncates_and_logs(self):
        root = self.make_root()
        make_files(root, count=205)
        handlers.handle(
            self.payload(root, "cp -r plugin/src plugin/dst"),
            hook_env(root),
        )
        ownership = state.read_json(root, "ownership.json")
        self.assertEqual(len(ownership.get("main", [])), 200)
        log = (root / "home" / "errors.log").read_text(encoding="utf-8")
        self.assertIn("SHELL_PATHS_TRUNCATED", log)

    def test_under_limit_has_no_truncation_log(self):
        root = self.make_root()
        make_files(root, count=3)
        prepared = handlers.freeze(
            self.payload(root, "cp -r plugin/src plugin/dst"),
            hook_env(root),
        )
        self.assertEqual(len(prepared.get("_spec_loop_shell_paths")), 3)
        handlers.handle(prepared, hook_env(root))
        ownership = state.read_json(root, "ownership.json")
        self.assertEqual(len(ownership.get("main", [])), 3)
        self.assertFalse((root / "home" / "errors.log").exists())

    def test_test_command_with_shell_write_logs_truncation_once(self):
        command = "cp -r plugin/src plugin/dst"
        root = self.make_root(test_commands=(command,))
        make_files(root, count=205)
        before = len(state.read_evidence(root))
        prepared = handlers.freeze(self.payload(root, command), hook_env(root))
        self.assertFalse(prepared.get("_spec_loop_skip_queue"))
        self.assertEqual(len(prepared.get("_spec_loop_shell_paths")), 200)
        handlers.handle(prepared, hook_env(root))
        log_path = root / "home" / "errors.log"
        self.assertEqual(
            log_path.read_text(encoding="utf-8").count("SHELL_PATHS_TRUNCATED"),
            1,
        )
        ownership = state.read_json(root, "ownership.json")
        self.assertEqual(len(ownership.get("main", [])), 200)
        items = state.read_evidence(root)
        self.assertEqual(len(items), before + 1)
        self.assertEqual(items[-1].get("kind"), "test")
        self.assertEqual(items[-1].get("command"), command)
        self.assertEqual(items[-1].get("outcome"), "pass")

    def test_test_command_with_unparseable_write_logs_truncation_once(self):
        command = "cp -r plugin/src $DEST"
        root = self.make_root(test_commands=(command,))
        make_files(root, count=205)
        before = len(state.read_evidence(root))
        prepared = handlers.freeze(self.payload(root, command), hook_env(root))
        self.assertFalse(prepared.get("_spec_loop_skip_queue"))
        self.assertEqual(prepared.get("_spec_loop_shell_paths"), [])
        log_path = root / "home" / "errors.log"
        self.assertEqual(
            log_path.read_text(encoding="utf-8").count("SHELL_PATHS_TRUNCATED"),
            1,
        )
        handlers.handle(prepared, hook_env(root))
        self.assertEqual(
            log_path.read_text(encoding="utf-8").count("SHELL_PATHS_TRUNCATED"),
            1,
        )
        self.assertFalse((state_dir(root) / "ownership.json").exists())
        items = state.read_evidence(root)
        self.assertEqual(len(items), before + 1)
        self.assertEqual(items[-1].get("kind"), "test")

    def test_direct_unparseable_truncated_write_no_log_no_ownership(self):
        root = self.make_root()
        make_files(root, count=205)
        handlers.handle(
            self.payload(root, "cp -r plugin/src $DEST"),
            hook_env(root),
        )
        self.assertFalse((state_dir(root) / "ownership.json").exists())
        self.assertFalse((root / "home" / "errors.log").exists())

    def test_skipped_event_does_not_log_truncation(self):
        root = self.make_root()
        make_files(root, count=205)
        contract = state.read_json(root, state.CONTRACT)
        contract["confirmed_at"] = None
        state.store(root).write(state.CONTRACT, contract)
        prepared = handlers.freeze(
            self.payload(root, "cp -r plugin/src plugin/dst"),
            hook_env(root),
        )
        self.assertTrue(prepared.get("_spec_loop_skip_queue"))
        self.assertFalse((root / "home" / "errors.log").exists())

    def test_oversized_precomputed_paths_truncated_and_logged(self):
        root = self.make_root()
        paths = ["plugin/dst/f%03d.txt" % i for i in range(250)]
        payload = base_payload(
            root,
            "PostToolUse",
            session="s",
            tool_name="Bash",
            tool_input={"command": "cp -r plugin/src plugin/dst"},
            _spec_loop_shell_paths=paths,
        )
        handlers.handle(payload, hook_env(root))
        ownership = state.read_json(root, "ownership.json")
        self.assertEqual(len(ownership.get("main", [])), 200)
        log = (root / "home" / "errors.log").read_text(encoding="utf-8")
        self.assertIn("SHELL_PATHS_TRUNCATED", log)


if __name__ == "__main__":
    unittest.main()
