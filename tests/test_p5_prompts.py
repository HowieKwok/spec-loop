"""P5 task-tree 命令与代理正文契约测试。"""

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugin" / "scripts"))

from spec_loop import handlers  # noqa: E402
COMMAND = ROOT / "plugin/commands/task-tree.md"
WORKER = ROOT / "plugin/agents/tree-worker.md"
AUDITOR = ROOT / "plugin/agents/tree-auditor.md"


def read(path):
    return path.read_text(encoding="utf-8")


def split_frontmatter(path):
    """解析简单 frontmatter，避免为测试引入 YAML 依赖。"""
    text = read(path)
    if not text.startswith("---"):
        return {}, text
    parts = text.split("---", 2)
    if len(parts) < 3:
        return {}, text
    fields = {}
    for line in parts[1].splitlines():
        if ":" in line:
            key, value = line.split(":", 1)
            fields[key.strip()] = value.strip()
    return fields, parts[2]


class CommandTest(unittest.TestCase):
    def test_frontmatter_is_manual(self):
        fields, _ = split_frontmatter(COMMAND)
        self.assertIn("/spec-loop:task-tree", fields.get("description", ""))
        self.assertEqual(fields.get("disable-model-invocation"), "true")

    def test_flow_and_state_rules(self):
        _, body = split_frontmatter(COMMAND)
        for needle in (
            "arm --kind tree",
            "resume --force",
            "contract init",
            "contract confirm",
            "tree init",
            "tree audit",
            "tree close",
            "dispatch_queue",
            "AUDIT: PASS|FAIL",
            "不手写",
            "allowed_paths",
            "取得明确确认后再",
            "契约未确认时",
            "契约缺失时",
            "LOCK_TIMEOUT",
            "status=running",
            "claimed_at",
            "tree reclaim",
            "lease_expired",
            "attempts",
            "~/.claude/spec-loop/errors.log",
            "与 gate 会拦截非终态节点",
            "bundle 已拼入节点摘要",
            "重跑 `$SL tree audit`",
            "草案阶段不跑 `tree audit`",
            "全部节点完成后再按第 5 节重跑 audit",
            "两两不重叠",
            "语义审计",
            "重跑 gate",
            "gate 未通过则拒绝关闭",
        ):
            self.assertIn(needle, body)
        self.assertRegex(body, r"(?m)^NODE_STATUS: done\|blocked\|failed$")
        self.assertIsNotNone(handlers.NODE_RE.search("NODE_STATUS: done"))
        self.assertNotIn("P0 骨架占位", body)


class WorkerTest(unittest.TestCase):
    def test_frontmatter_scoped_tools(self):
        fields, _ = split_frontmatter(WORKER)
        self.assertEqual(fields.get("name"), "tree-worker")
        self.assertIn("Edit", fields.get("tools", ""))
        self.assertIn("Write", fields.get("tools", ""))
        self.assertNotIn("Bash", fields.get("tools", ""))

    def test_scope_and_output_contract(self):
        _, body = split_frontmatter(WORKER)
        for needle in (
            "allowed_paths",
            "最后一条非空行",
            "不运行测试",
            "认领状态由主会话核对",
            "无待派发节点",
            "running",
            "不 commit",
        ):
            self.assertIn(needle, body)
        self.assertRegex(body, r"(?m)^NODE_STATUS: done\|blocked\|failed$")
        self.assertNotIn("P0 骨架占位", body)


class AuditorTest(unittest.TestCase):
    def test_frontmatter_is_read_only(self):
        fields, _ = split_frontmatter(AUDITOR)
        self.assertEqual(fields.get("name"), "tree-auditor")
        self.assertEqual(fields.get("tools"), "Read, Grep, Glob")
        self.assertNotIn("Edit", fields.get("tools", ""))
        self.assertNotIn("Write", fields.get("tools", ""))

    def test_audit_dimensions_and_output(self):
        _, body = split_frontmatter(AUDITOR)
        for needle in (
            "只读",
            "covers",
            "allowed_paths",
            "最后一条非空行",
            "⊆ 契约 `allowed_paths`",
            "全树两两互斥",
            "每个节点至少有非空 `covers`",
            "存在 pending/running 节点",
            "按 blocker 记录并判 FAIL",
            "语义审计是 gate 必需项",
        ):
            self.assertIn(needle, body)
        self.assertRegex(body, r"(?m)^AUDIT: PASS\|FAIL$")
        self.assertIsNotNone(handlers.AUDIT_RE.search("AUDIT: PASS"))
        self.assertNotIn("P0 骨架占位", body)


class DocsTest(unittest.TestCase):
    def test_readme_no_longer_marks_task_tree_as_placeholder(self):
        body = read(ROOT / "README.md")
        self.assertNotIn("task-tree` 命令正文仍是占位", body)
        self.assertIn("tree-worker", body)
        self.assertIn("ownership 仍属 best-effort", body)
        self.assertIn("bundle 已拼入节点摘要", body)

    def test_hook_protocol_records_remaining_boundaries(self):
        body = read(ROOT / "plugin/skills/trusted-change/reference/hook-protocol.md")
        self.assertNotIn("完整并行派发、ownership 与语义审计仍未完成", body)
        self.assertIn("ownership 仍属 best-effort", body)
        self.assertIn("bundle 已拼入节点摘要", body)


if __name__ == "__main__":
    unittest.main()
