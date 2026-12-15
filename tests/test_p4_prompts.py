"""P4 技能、代理与命令正文契约测试：先红后绿。"""

import json
import os
import pathlib
import re
import shutil
import subprocess
import tempfile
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


def msys_path(path):
    """把 Windows 盘符路径转成 Git Bash 的 /c/... 形式；非盘符原样返回。"""
    text = pathlib.Path(path).as_posix()
    match = re.match(r"^([A-Za-z]):/(.*)$", text)
    if match:
        return "/%s/%s" % (match.group(1).lower(), match.group(2))
    return text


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

    def assert_line(self, text, line):
        """整行锚定，避免 assertIn 被子串或换行变体蒙混。"""
        self.assertRegex(text, r"(?m)^%s$" % re.escape(line))

    def test_cli_fallback_probes_install_cache(self):
        _, body = frontmatter(SKILL)
        for needle in (
            "plugins/cache/spec-loop/spec-loop",
            "sort -V",
            "installed_plugins.json",
            "installPath",
            "CLAUDE_PLUGIN_ROOT",
            "PYTHONUTF8=1",
        ):
            self.assertIn(needle, body)
        # UTF-8 必须在任何 Python 探测之前生效。
        self.assertLess(body.find("export PYTHONUTF8=1"), body.find("python -c"))

    def skill_script(self):
        _, body = frontmatter(SKILL)
        match = re.search(r"```sh\n(.*?)```", body, re.S)
        self.assertIsNotNone(match, "SKILL.md 缺少 CLI 入口 sh 代码块")
        # 追加实际执行，验证选中的启动器可运行，而不只打印字符串。
        return match.group(1) + "\nprintf '%s\\n' \"$SL\"\n$SL probe\n"

    def skill_env(self, home, python_name="python"):
        """隔离 PATH 与 HOME，确保命中缓存/清单分支而不是本机 CLI。"""
        bin_dir = home / "bin"
        bin_dir.mkdir(exist_ok=True)
        for name in ("ls", "sort", "tail"):
            found = shutil.which(name)
            if not found:
                self.skipTest("缺少 coreutils: %s" % name)
            shutil.copy(found, bin_dir / pathlib.Path(found).name)
        python = shutil.which("python") or shutil.which("python3")
        if not python:
            self.skipTest("缺少 python")
        wrapper = bin_dir / python_name
        wrapper.write_text(
            '#!/bin/sh\nexec "%s" "$@"\n' % python.replace("\\", "/"),
            encoding="utf-8",
        )
        wrapper.chmod(0o755)
        env = dict(os.environ)
        env.pop("CLAUDE_PLUGIN_ROOT", None)
        env.pop("CLAUDE_CONFIG_DIR", None)
        env["HOME"] = home.as_posix()
        env["PATH"] = bin_dir.as_posix()
        return env

    def run_skill(self, env):
        return subprocess.run(
            ["sh", "-c", self.skill_script()],
            capture_output=True,
            text=True,
            timeout=30,
            env=env,
        )

    @unittest.skipUnless(shutil.which("sh"), "sh not available")
    def test_cli_fallback_selects_latest_cache_version(self):
        with tempfile.TemporaryDirectory() as d:
            home = pathlib.Path(d)
            for version in ("0.0.9", "0.1.0"):
                target = (
                    home
                    / ".claude"
                    / "plugins"
                    / "cache"
                    / "spec-loop"
                    / "spec-loop"
                    / version
                    / "scripts"
                )
                target.mkdir(parents=True)
                (target / "spec-loop").write_text(
                    "#!/bin/sh\necho LAUNCHED\n", encoding="utf-8"
                )
            proc = self.run_skill(self.skill_env(home))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("0.1.0/scripts/spec-loop", proc.stdout)
            self.assertIn("LAUNCHED", proc.stdout)
            self.assertTrue(proc.stdout.startswith("sh "), proc.stdout)

    @unittest.skipUnless(shutil.which("sh"), "sh not available")
    def test_cli_fallback_uses_installed_plugins_json(self):
        with tempfile.TemporaryDirectory() as d:
            home = pathlib.Path(d)
            install = home / "PluginCache" / "spec-loop"
            scripts = install / "scripts"
            scripts.mkdir(parents=True)
            (scripts / "spec-loop").write_text(
                "#!/bin/sh\necho LAUNCHED\n", encoding="utf-8"
            )
            plugins = home / ".claude" / "plugins"
            plugins.mkdir(parents=True)
            (plugins / "installed_plugins.json").write_text(
                json.dumps(
                    {
                        "version": 2,
                        "plugins": {
                            "spec-loop@spec-loop": [
                                {"installPath": str(install), "version": "0.1.0"}
                            ]
                        },
                    }
                ),
                encoding="utf-8",
            )
            proc = self.run_skill(self.skill_env(home))
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("PluginCache/spec-loop/scripts/spec-loop", proc.stdout)
            self.assertIn("LAUNCHED", proc.stdout)
            self.assertTrue(proc.stdout.startswith("sh "), proc.stdout)

            # 清单存在但缺键时按不可达处理，不静默猜测路径。
            (plugins / "installed_plugins.json").write_text(
                '{"plugins": {}}', encoding="utf-8"
            )
            proc = self.run_skill(self.skill_env(home))
            self.assertEqual(proc.returncode, 1)
            self.assertIn("不可达", proc.stderr)

    @unittest.skipUnless(shutil.which("sh"), "sh not available")
    def test_cli_fallback_uses_py_launcher_manifest(self):
        """只有 py -3 启动器时，installPath 分支仍应可用。"""
        with tempfile.TemporaryDirectory() as d:
            home = pathlib.Path(d)
            install = home / "PluginCache" / "spec-loop"
            scripts = install / "scripts"
            scripts.mkdir(parents=True)
            (scripts / "spec-loop").write_text(
                "#!/bin/sh\necho LAUNCHED\n", encoding="utf-8"
            )
            plugins = home / ".claude" / "plugins"
            plugins.mkdir(parents=True)
            (plugins / "installed_plugins.json").write_text(
                json.dumps(
                    {
                        "plugins": {
                            "spec-loop@spec-loop": [{"installPath": str(install)}]
                        }
                    }
                ),
                encoding="utf-8",
            )
            environment = self.skill_env(home, python_name="py")
            # PATH 只有 py；模拟 Windows py 启动器吞掉 -3 参数。
            real = shutil.which("python") or shutil.which("python3")
            wrapper = home / "bin" / "py"
            wrapper.write_text(
                '#!/bin/sh\n[ "$1" = "-3" ] || exit 2\nshift\nexec "%s" "$@"\n'
                % real.replace("\\", "/"),
                encoding="utf-8",
            )
            wrapper.chmod(0o755)
            proc = self.run_skill(environment)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("PluginCache/spec-loop/scripts/spec-loop", proc.stdout)
            self.assertIn("LAUNCHED", proc.stdout)

    @unittest.skipUnless(shutil.which("sh"), "sh not available")
    def test_cli_fallback_uses_config_dir_cache(self):
        with tempfile.TemporaryDirectory() as d:
            home = pathlib.Path(d)
            config = home / "config"
            target = (
                config
                / "plugins"
                / "cache"
                / "spec-loop"
                / "spec-loop"
                / "0.3.0"
                / "scripts"
            )
            target.mkdir(parents=True)
            (target / "spec-loop").write_text(
                "#!/bin/sh\necho LAUNCHED\n", encoding="utf-8"
            )
            environment = self.skill_env(home)
            environment["CLAUDE_CONFIG_DIR"] = config.as_posix()
            proc = self.run_skill(environment)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("0.3.0/scripts/spec-loop", proc.stdout)
            self.assertIn("LAUNCHED", proc.stdout)

    @unittest.skipUnless(shutil.which("sh"), "sh not available")
    def test_cli_fallback_uses_msys_home_manifest(self):
        with tempfile.TemporaryDirectory() as d:
            home = pathlib.Path(d)
            install = home / "PluginCache" / "spec-loop"
            scripts = install / "scripts"
            scripts.mkdir(parents=True)
            (scripts / "spec-loop").write_text(
                "#!/bin/sh\necho LAUNCHED\n", encoding="utf-8"
            )
            plugins = home / ".claude" / "plugins"
            plugins.mkdir(parents=True)
            (plugins / "installed_plugins.json").write_text(
                json.dumps(
                    {
                        "plugins": {
                            "spec-loop@spec-loop": [
                                {"installPath": str(install)}
                            ]
                        }
                    }
                ),
                encoding="utf-8",
            )
            environment = self.skill_env(home)
            environment["HOME"] = msys_path(home)
            proc = self.run_skill(environment)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("PluginCache/spec-loop/scripts/spec-loop", proc.stdout)
            self.assertIn("LAUNCHED", proc.stdout)

    @unittest.skipUnless(shutil.which("sh"), "sh not available")
    def test_cli_fallback_version_sort_without_v(self):
        for python_name in ("python", "python3"):
            with self.subTest(python=python_name):
                with tempfile.TemporaryDirectory() as d:
                    home = pathlib.Path(d)
                    for version in ("0.9.0", "0.10.0"):
                        target = (
                            home
                            / ".claude"
                            / "plugins"
                            / "cache"
                            / "spec-loop"
                            / "spec-loop"
                            / version
                            / "scripts"
                        )
                        target.mkdir(parents=True)
                        (target / "spec-loop").write_text(
                            "#!/bin/sh\necho LAUNCHED\n", encoding="utf-8"
                        )
                    environment = self.skill_env(home, python_name=python_name)
                    # 模拟没有 GNU sort -V、且回退是字典序的平台。
                    wrapper = home / "bin" / "sort"
                    wrapper.write_text(
                        "#!/bin/sh\n"
                        'for a in "$@"; do if [ "$a" = "-V" ]; then exit 1; fi; done\n'
                        "py=python3\n"
                        "command -v python3 >/dev/null 2>&1 || py=python\n"
                        "exec \"$py\" -c 'import sys; "
                        'print("\\n".join(sorted(sys.stdin.read().splitlines())))'
                        "'\n",
                        encoding="utf-8",
                    )
                    wrapper.chmod(0o755)
                    proc = self.run_skill(environment)
                    self.assertEqual(proc.returncode, 0, proc.stderr)
                    self.assertIn("0.10.0/scripts/spec-loop", proc.stdout)
                    self.assertIn("LAUNCHED", proc.stdout)

    def test_reference_key_content(self):
        review = read(REF_DIR / "review-bundle.md")
        need = review.find("NEED_CONTEXT: path1, path2")
        self.assertGreaterEqual(need, 0)
        hash_pos = review.find("REVIEWED_BUNDLE_SHA256: <bundle_sha256>", need)
        self.assertGreaterEqual(hash_pos, 0)
        self.assertLess(hash_pos, review.find("VERDICT: BLOCK", hash_pos))
        self.assertIn("allowed_paths", read(REF_DIR / "contract.md"))
        self.assertIn("验收对照表", read(REF_DIR / "delivery.md"))
        self.assert_line(
            read(REF_DIR / "hook-protocol.md"),
            "插件用 Hook 在工具调用前后做范围、证据与门禁检查。"
            "Hook 是 best-effort 守卫，不是安全沙箱；"
            "真正兜底是 Stop 门禁的指纹与范围审计。",
        )

    def test_need_context_order(self):
        _, body = frontmatter(SKILL)
        self.assertIn("先写 `NEED_CONTEXT`", body)

    def test_static_manual_check_entry_documented(self):
        contract = read(REF_DIR / "contract.md")
        self.assertIn("evidence record --kind check", contract)
        self.assertNotIn("或用 `verification_mode=manual`", contract)
        self.assertNotRegex(contract, r"(?<!不要)用 `verification_mode=manual` 绕开")
        hook = read(REF_DIR / "hook-protocol.md")
        self.assertIn("evidence record --kind check", hook)
        self.assertIn("review reset --yes --reason", hook)

    def test_hook_activation_accuracy(self):
        hook = read(REF_DIR / "hook-protocol.md")
        self.assertIn("没有 `mode.json` 时，shell 启动器对所有事件直接返回 `{}`", hook)
        self.assertIn("即使 `active=false` 或已过期，也会启动 Python", hook)
        self.assertIn("resume --force", hook)
        self.assertIn("arm --takeover", hook)
        self.assertIn("owner 会话匹配时不受空闲过期影响", hook)
        self.assertIn("owner 缺失且未过期", hook)
        self.assertIn("会话不匹配", hook)
        self.assertIn("owner 缺失且已过期", hook)
        self.assertIn("source=clear", hook)
        # 状态机关键行整行锚定，防止措辞漂移或子串误命中。
        self.assert_line(
            hook,
            "| `source=clear`，owner 缺失或同会话，`active=true`，非锁超时 | 置 `active=false`，返回 `{}` |",
        )
        self.assert_line(
            hook,
            "| `source=clear`，锁超时 | 返回 `{}`，不改状态；任务保持活跃 |",
        )
        self.assert_line(
            hook,
            "| `is_active=true`，owner 缺失且未过期，非锁超时 | 自动把当前会话绑定为 owner，返回活跃上下文 |",
        )
        self.assert_line(
            hook,
            "| `is_active=true`，锁超时（`_spec_loop_lock_timeout`），非 clear | "
            "只返回活跃上下文，不绑定 owner、不写状态 |",
        )
        # Hook 矩阵与 Stop 门禁句整行锚定。
        self.assert_line(
            hook,
            "| SessionStart | 非锁超时时绑定或刷新会话，注入恢复摘要与唯一「下一步」；"
            "`clear` 在非锁超时且 owner 缺失或同会话时失活；"
            "`clear` 锁超时返回 `{}`、不改状态；"
            "`compact` 与 `startup` 一致且不改 owner |",
        )
        self.assert_line(
            hook,
            "| Stop | 在状态锁内跑 gate；失败阻断一次，第二次放行并标 `needs_user_decision` |",
        )
        self.assert_line(
            hook,
            "- 第二次 Stop 检测到自己的阻断标记后放行，写 `needs_user_decision`；这不是通过。",
        )
        self.assert_line(
            hook,
            "- `contract`、`review`、`tree` 等门禁状态文件 schema 校验失败会阻断一次。"
            "`mode.json` 的 schema 无效时，Hook 视为未激活，Stop 直接返回 `{}`，不运行 gate；"
            "这是已知 fail-open 边界。顶层分发异常 fail-open；PreToolUse 处理异常按拒绝；"
            "Stop 处理异常按阻断一次（`stop_hook_active` 时放行）。",
        )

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
