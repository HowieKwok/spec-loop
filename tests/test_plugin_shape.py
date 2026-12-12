"""P0 插件骨架测试：先红后绿，钉住 manifest、目录与关键入口。"""

import json
import os
import pathlib
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


class PluginShapeTest(unittest.TestCase):
    def test_required_paths_exist(self):
        required = [
            ".claude-plugin/marketplace.json",
            "plugin/.claude-plugin/plugin.json",
            "plugin/hooks/hooks.json",
            "plugin/commands/task-tree.md",
            "plugin/commands/preflight.md",
            "plugin/skills/trusted-change/SKILL.md",
            "plugin/agents/adversarial-reviewer.md",
            "plugin/agents/tree-worker.md",
            "plugin/agents/tree-auditor.md",
            "plugin/scripts/spec-loop-hook",
            "plugin/scripts/spec-loop-hook.cmd",
            "plugin/scripts/spec-loop",
            "plugin/scripts/spec-loop.cmd",
            "plugin/scripts/spec_loop_hook.py",
            "plugin/scripts/spec_loop/__init__.py",
            "README.md",
            "LICENSE",
            "SECURITY.md",
            "CHANGELOG.md",
            ".gitignore",
            ".gitattributes",
            "docs/verified-behaviour.md",
            "tests/probe/plugin/probe_hook.py",
            "tests/probe/sanitize_payloads.py",
            "tests/probe/sanitize_shapes.py",
            "tests/probe/build_review_bundle.py",
            "tests/fixtures/payloads/session_start.json",
            "tests/fixtures/shapes/stop_block.json",
        ]
        missing = [p for p in required if not (ROOT / p).exists()]
        self.assertEqual(missing, [], f"缺少 P0 骨架文件: {missing}")

    def test_plugin_directory_is_self_contained(self):
        plugin = ROOT / "plugin"
        for bad in ("tests", "docs", ".git"):
            self.assertFalse((plugin / bad).exists(), f"plugin/ 不应包含 {bad}")

    def test_hooks_json_shape(self):
        hooks = json.loads((ROOT / "plugin/hooks/hooks.json").read_text(encoding="utf-8"))
        self.assertIsInstance(hooks.get("hooks"), dict)

    def test_marketplace_and_plugin_manifest(self):
        market = json.loads((ROOT / ".claude-plugin/marketplace.json").read_text(encoding="utf-8"))
        self.assertEqual(market["name"], "spec-loop")
        self.assertEqual(market["plugins"][0]["name"], "spec-loop")
        self.assertEqual(market["plugins"][0]["source"], "./plugin")

        plugin = json.loads((ROOT / "plugin/.claude-plugin/plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(plugin["name"], "spec-loop")
        self.assertEqual(plugin["commands"], "./commands/")
        self.assertNotIn("hooks", plugin)

    def test_hook_entry_fails_open(self):
        # P0 入口只要求：任意 stdin 都返回一个 JSON 对象，不抛异常。
        import subprocess
        import sys

        entry = ROOT / "plugin/scripts/spec_loop_hook.py"
        with tempfile.TemporaryDirectory() as d:
            env = dict(os.environ)
            env["SPEC_LOOP_HOME"] = d
            proc = subprocess.run(
                [sys.executable, str(entry), "hook"],
                input="not json",
                text=True,
                capture_output=True,
                timeout=20,
                env=env,
            )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(proc.stdout.strip()), {})


if __name__ == "__main__":
    unittest.main()
