"""P4 技能、代理与命令正文契约测试：先红后绿。"""

import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SKILL = ROOT / "plugin/skills/trusted-change/SKILL.md"
REF_DIR = SKILL.parent / "reference"
REFS = ("contract", "review-bundle", "delivery", "hook-protocol")
AGENT = ROOT / "plugin/agents/adversarial-reviewer.md"
PREFLIGHT = ROOT / "plugin/commands/preflight.md"
README = ROOT / "README.md"
CHANGELOG = ROOT / "CHANGELOG.md"


def read(path):
    return path.read_text(encoding="utf-8")


def frontmatter(path):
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
            fields[key.strip()] = value.strip().strip('"').strip("'")
    return fields, parts[2]


class SkillTest(unittest.TestCase):
    def test_frontmatter_and_no_stub(self):
        fields, body = frontmatter(SKILL)
        self.assertEqual(fields.get("name"), "trusted-change")
        self.assertIn("代码改动", fields.get("description", ""))
        self.assertNotIn("P0 骨架占位", body)

    def test_phases_and_cli(self):
        _, body = frontmatter(SKILL)
        for needle in (
            "arm",
            "contract init",
            "contract confirm",
            "bundle build",
            "review record",
            "gate",
            "report build",
            "adversarial-reviewer",
            "REVIEWED_BUNDLE_SHA256",
            "NEED_CONTEXT",
            "allowed_paths",
        ):
            self.assertIn(needle, body)
        for phase in ("阶段 0", "阶段 1", "阶段 2", "阶段 3", "阶段 4"):
            self.assertIn(phase, body)

    def test_references_exist_and_are_linked(self):
        _, body = frontmatter(SKILL)
        for name in REFS:
            path = REF_DIR / ("%s.md" % name)
            self.assertTrue(path.is_file(), "缺少 reference: %s" % name)
            self.assertIn("reference/%s.md" % name, body)
            self.assertGreater(len(read(path).strip()), 0)

    def test_no_handwritten_state(self):
        _, body = frontmatter(SKILL)
        self.assertRegex(body, r"不要手写|不得手写|禁止手写")
        self.assertNotIn(".claude/state/contract.json", body)
        self.assertNotIn(".claude/state/evidence.json", body)

    def test_scope_expansion_options(self):
        _, body = frontmatter(SKILL)
        self.assertIn("改契约", body)
        self.assertIn("手动进树", body)

    def test_low_risk_fast_path(self):
        _, body = frontmatter(SKILL)
        for needle in ("低风险", "review_required=false", "一行验证证据"):
            self.assertIn(needle, body)

    def test_reference_key_content(self):
        review = read(REF_DIR / "review-bundle.md")
        need = review.find("NEED_CONTEXT: path1, path2")
        self.assertGreaterEqual(need, 0)
        hash_pos = review.find("REVIEWED_BUNDLE_SHA256: <bundle_sha256>", need)
        self.assertGreaterEqual(hash_pos, 0)
        self.assertLess(hash_pos, review.find("VERDICT: BLOCK", hash_pos))
        self.assertIn("allowed_paths", read(REF_DIR / "contract.md"))
        self.assertIn("验收对照表", read(REF_DIR / "delivery.md"))
        self.assertIn("Stop 门禁", read(REF_DIR / "hook-protocol.md"))

    def test_need_context_order(self):
        _, body = frontmatter(SKILL)
        self.assertIn("先写 `NEED_CONTEXT`", body)

    def test_static_manual_not_presented_as_workaround(self):
        contract = read(REF_DIR / "contract.md")
        self.assertIn("当前没有生成 `kind=check` 证据", contract)
        self.assertNotIn("或用 `verification_mode=manual`", contract)
        self.assertNotRegex(contract, r"(?<!不要)用 `verification_mode=manual` 绕开")
        self.assertIn("static/manual 目前没有", read(REF_DIR / "hook-protocol.md"))

    def test_hook_activation_accuracy(self):
        hook = read(REF_DIR / "hook-protocol.md")
        self.assertIn("没有 `mode.json` 时，shell 启动器对所有事件直接返回 `{}`", hook)
        self.assertIn("即使 `active=false` 或已过期，也会启动 Python", hook)
        self.assertIn("接管提示", hook)
        self.assertIn("owner 会话匹配时不受空闲过期影响", hook)
        self.assertIn("owner 缺失且未过期", hook)
        self.assertIn("会话不匹配", hook)
        self.assertIn("owner 缺失且已过期", hook)
        self.assertIn("source=clear", hook)
        self.assertRegex(hook, r"(?m)^\| `is_active=true`，owner 缺失且未过期，非锁超时 \|")
        self.assertIn("只返回活跃上下文，不绑定 owner、不写状态", hook)
        self.assertIn("`mode.json` 的 schema 无效时，Hook 视为未激活，Stop 直接返回 `{}`", hook)

    def test_line_budgets(self):
        self.assertLessEqual(len(read(SKILL).splitlines()), 120)
        for name in REFS:
            path = REF_DIR / ("%s.md" % name)
            if path.is_file():
                self.assertLessEqual(len(read(path).splitlines()), 200, name)


class ReviewerTest(unittest.TestCase):
    def test_frontmatter_is_read_only(self):
        fields, _ = frontmatter(AGENT)
        self.assertEqual(fields.get("name"), "adversarial-reviewer")
        self.assertEqual(fields.get("tools"), "Read, Grep, Glob")
        self.assertEqual(fields.get("maxTurns"), "40")
        self.assertNotIn("Bash", fields.get("tools", ""))
        self.assertNotIn("Edit", fields.get("tools", ""))
        self.assertNotIn("Write", fields.get("tools", ""))

    def test_output_contract(self):
        _, body = frontmatter(AGENT)
        for needle in (
            "REVIEWED_BUNDLE_SHA256",
            "VERDICT: PASS|BLOCK",
            "NEED_CONTEXT",
            "file:line",
            "blocker",
            "major",
            "minor",
            "先读",
        ):
            self.assertIn(needle, body)

    def test_missing_bundle_contract(self):
        _, body = frontmatter(AGENT)
        self.assertIn("缺少 bundle 路径或 sha 时只输出 `VERDICT: BLOCK`", body)
        self.assertIn("此时不要输出 `REVIEWED_BUNDLE_SHA256` 行", body)
        self.assertNotIn("NEED_CONTEXT: bundle", body)
        self.assertIn("NEED_CONTEXT 只用于项目内缺失文件，且必须放在 `VERDICT` 之前", body)


class PreflightTest(unittest.TestCase):
    def test_manual_boundary(self):
        fields, body = frontmatter(PREFLIGHT)
        self.assertIn("/spec-loop:preflight", fields.get("description", ""))
        self.assertEqual(fields.get("disable-model-invocation"), "true")
        for needle in ("不写状态", "不进入", "不触发", "结论", "设计债", "影响面", "推进建议"):
            self.assertIn(needle, body)
        self.assertNotRegex(body, r"(?m)^\s*spec-loop\s+(arm|contract|gate)\b")


class DocsTest(unittest.TestCase):
    def test_readme_has_no_phase_numbers(self):
        self.assertNotRegex(read(README), r"\bP[0-9]\b")

    def test_changelog_unreleased_has_no_phase_numbers(self):
        text = read(CHANGELOG)
        match = re.search(r"(?ms)^## Unreleased\s*(.*?)(?=^## |\Z)", text)
        self.assertIsNotNone(match, "CHANGELOG 缺少 Unreleased 段")
        self.assertNotRegex(match.group(1), r"\bP[0-9]\b")


if __name__ == "__main__":
    unittest.main()
