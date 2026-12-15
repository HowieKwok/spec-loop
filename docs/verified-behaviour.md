# Verified Hook Behaviour

本文件只记录**实际观测到**的 Claude Code Hook 行为。没有跑过探针的项目写“待验证”，不把推测写成结论。

## 环境

| 项 | 值 |
|---|---|
| Claude Code | 2.1.332 |
| 验证日期 | 2026-12-12（初版）、2026-12-13（事件探针与 E2E 收口）、2026-12-14（M2c compact 实测）、2026-12-15（M3a/M3b validate 复验） |
| OS | Windows 11 Pro |
| Python | 3.11.9 |
| 探针 | `tests/probe/plugin`、`tests/probe/p3_plugin`；临时项目在 `%TEMP%\spec-loop-p3-*` |
| 运行方式 | `claude -p ... --plugin-dir tests/probe/p3_plugin --permission-mode bypassPermissions`；compact 用 `claude -p --continue "/compact" --plugin-dir tests/probe/plugin` |

## 已验证

### 事件与字段

- `SessionStart` 触发；payload 含 `session_id`、`transcript_path`、`cwd`、`hook_event_name`、`source`；`source` 为 `startup`、`resume`（`--resume` 实测）或 `compact`（`claude -p --continue "/compact"` 实测）。resume 还带 `seconds_since_last_response`、`context_tokens`、`prompt_cache_likely_expired`、`estimated_cache_write_usd`；compact 还带 `prompt_id`、`model`，不带上述 resume 统计字段。compact 脱敏 fixture 为 `tests/fixtures/payloads/session_start_compact.json`。
- `NotebookEdit` 的 `tool_input` 使用 `notebook_path`、`cell_id`、`new_source`；`PostToolUse.tool_response` 带 `original_file`、`updated_file`、`edit_mode`。
- `SubagentStart` 触发；payload 含 `agent_id`、`agent_type`、`session_id`、`cwd`、`prompt_id`、`transcript_path`；**不含子代理 prompt**。
- `SubagentStop` 触发；payload 含 `agent_id`、`agent_type`、`last_assistant_message`、`stop_hook_active`、`agent_transcript_path`、`session_id`。
- `PreToolUse` 对主会话和子代理的工具调用都触发；子代理工具调用的 payload 额外含 `agent_id`、`agent_type`。
- 子代理的 `Read`、`Write` 都实测触发 `PreToolUse`/`PostToolUse`，并带 `agent_id`；子代理 Write 被 deny 时文件未创建。
- `PostToolUse` 对主会话和子代理的工具调用都触发；payload 含 `tool_name`、`tool_input`、`tool_use_id`、`tool_response`、`duration_ms`。
- `PostToolUseFailure` 对失败的 Bash 触发；payload 含 `error`（如 `Exit code 3`）、`is_interrupt`，**没有 `tool_response`，没有独立退出码字段**。
- `Stop` 触发；payload 含 `stop_hook_active`、`last_assistant_message`；`last_assistant_message` 是主会话最后一条回复。

### 输出形状

以下形状均有脱敏 fixture，测试 `tests/test_hook_shapes.py` 精确断言：

| 形状 | fixture | 观测结果 |
|---|---|---|
| SessionStart additionalContext | `tests/fixtures/shapes/session_start_context.json` | 模型复述 `PROBE-CODEWORD-42` |
| SubagentStart additionalContext | `tests/fixtures/shapes/subagent_start_context.json` | 子代理复述 `SUBAGENT-CODEWORD-7` |
| PreToolUse deny | `tests/fixtures/shapes/pre_tool_use_deny.json` | 主/子代理 Write 被拒绝，文件未创建 |
| Stop block | `tests/fixtures/shapes/stop_block.json` | 会话继续，下一次 Stop `stop_hook_active=true` |
| SubagentStop block | `tests/fixtures/shapes/subagent_stop_block.json` | 子代理继续，下一次 SubagentStop `stop_hook_active=true` |
| 纯放行 | `tests/fixtures/shapes/plain_empty.json` | `{}`，不变更 |

- `PreToolUse` 的 deny 对主会话 Write 和子代理 Write 都生效；子代理的 deny payload 带 `agent_id`、`agent_type`。
- `SubagentStop` 的 block 对子代理生效；一个始终 block 的探针会反复触发，直到 `--max-turns`。真实 Hook 必须检查 `stop_hook_active`，最多阻断一次。
- `Stop` 的 block 同理；第二次 Stop 的 `stop_hook_active` 为 `true`。

### 环境变量

- Hook 进程中的 `CLAUDE_CODE_SESSION_ID` 与 payload `session_id` 一致。
- Hook 进程中有 `CLAUDE_PROJECT_DIR`（会话目录）与 `CLAUDE_PLUGIN_ROOT`（插件目录）。
- Hook 命令 `python "${CLAUDE_PLUGIN_ROOT}/probe_hook.py" ...` 的变量展开生效：探针插件从自身目录运行，日志有 `out`。
- `.cmd` 启动器必须是 ASCII + CRLF；`tests/test_launchers.py` 覆盖有 Python、无 Python（PATH 仅 System32），均输出单个 `{}` 并退出 0。Store 别名分支未在真实别名环境实测；坏输入由 Python 入口测试覆盖。
- 本地安装缓存刷新需要 `uninstall` + `install`；仅重复 `install` 会提示已安装并继续读原位目录。

### 安装

- 本地 marketplace add + `install spec-loop@spec-loop` 成功；安装缓存在 `~/.claude/plugins/cache/spec-loop/spec-loop/0.1.0/`，只含 `plugin/` 内容，不含 `tests/`、`docs/`、`.git`。
- `claude plugin validate . --strict --json`（marketplace）实测 `success=true`、`errors=[]`、`warnings=[]`；插件级 `claude plugin validate plugin --strict --json` 为 `success=true`，仅有非阻断 `ICON_MISSING` 警告（2026-12-13）；M2c 改动后 2026-12-14 复验 marketplace `success=true`、`strict=true`、`errors=[]`、`warnings=[]`；M3a 改动后 2026-12-15 复验 marketplace `success=true`、`strict=true`、`errors=[]`、`warnings=[]`；M3b 改动后 2026-12-15 复验 marketplace `success=true`、`strict=true`、`errors=[]`、`warnings=[]`。

### 受控 CLI 与 shell 守卫（2026-12-13）

- E2E 正例：`SL="sh <缓存启动器>"` 换行后 `$SL status --json <<'JSON'`，正文含 `.claude` 与 `forbidden_paths` 字面量；真实 Hook 放行，命令正常输出。技能回退链为 PATH → `CLAUDE_PLUGIN_ROOT` → 缓存最新版本 → `installed_plugins.json` 的 `installPath`。
- E2E 负例：同一命令在 heredoc 头后尾随 `; echo x > .claude/state/spec-loop/evil`；PreToolUse 拒绝，随后确认 `evil` 未创建。
- 单测覆盖：未加引号/双引号定界符、注释/引号伪 heredoc、多个 `<<`、未闭合终止符、CR/NBSP/U+3000/换页、拼接/管道/重定向、伪造 `scripts/spec-loop`、带 `agent_id` 的子代理。
- 启动器信任集：项目 `plugin/scripts`、`CLAUDE_PLUGIN_ROOT`、安装缓存、`installed_plugins.json` 的 `installPath`；只接受绝对路径；PATH 上的 `spec-loop` 无法核验归属。
- 回退链单测：缓存多版本、`CLAUDE_CONFIG_DIR`、`installPath`、清单缺键、选中的 fake 启动器实际执行。

### 关键结论

- 子代理工具调用会触发插件级 `PreToolUse`/`PostToolUse`，并带 `agent_id`，所以按 `agent_id` 做归属可行；`SubagentStart` 不带 prompt，不能靠 prompt 绑定节点，FIFO/队列仍是绑定方式。
- `SubagentStart` 可以注入上下文，审查者/worker 的说明可直接注入；但仍应在 Task prompt 里带路径作为后备。
- `PostToolUseFailure` 的 `error` 可以用于展示，但不能当结构化退出码；门禁仍按 fail 事件判断。
- `Stop`/`SubagentStop` 的 block 必须配合 `stop_hook_active`，否则会循环。
- `SubagentStart`/`SubagentStop` 的 matcher 匹配完整 `agent_type`：`p3-probe:probe-agent` 命中，`probe-agent` 不命中；不带 matcher 也命中。因此正式矩阵使用完整 `spec-loop:...` 名称。
- Hook 命令形态实测：`python "${CLAUDE_PLUGIN_ROOT}/p3_hook.py"`、`sh "${CLAUDE_PLUGIN_ROOT}/launcher.sh"`、直接执行 `launcher.sh`、`cmd /c launcher.cmd` 四种都执行；启动器在无 mode 项目直接回 `{}` 且不启动 Python，active mode 才启动 Python。
- 子代理 Hook 进程的 `CLAUDE_CODE_SESSION_ID` 与 payload `session_id` 一致。
- 生产插件真实 E2E（2026-12-13）：临时仓库 + 已启用插件；`claude -p` 用 Write 写 `allowed.txt`、Bash 跑 `python -V`；`evidence.jsonl` 记录 edit 与 test pass，`ownership.json` 记 `main`，Stop 后 `gate.json` result=pass，`errors.log` 为空。
- `PostToolUseFailure` 的 payload 只有 `error`，没有 stdout/stderr；因此 failure 证据的完整日志是 payload 里的错误文本（若有 tool_response 再合并），不是命令的完整输出。完整输出日志只在 `PostToolUse` 可用。
- 会话绑定：`arm` 时若 `CLAUDE_CODE_SESSION_ID` 与后续 Hook 会话不同，非 SessionStart Hook 会 no-op；未绑定会话时应让 `mode.session_id` 为空，由 SessionStart 绑定。
- Windows 路径修复（2026-12-13）：MSYS `/c/...` 与反斜杠 `installPath` 在技能与守卫中归一化；无 GNU `sort -V` 时按版本数字元组选择最新缓存。

## 待验证

| 项 | 说明 |
|---|---|
| `CLAUDE_PLUGIN_ROOT` 在技能/命令的 Bash 中是否展开 | Hook 命令已验证展开；技能/命令的 Bash 环境不保证存在。技能现回退到安装缓存与 `installed_plugins.json`，缓存/清单分支有单测；真实技能 Bash 未逐一实测。 |
| 只有 `py -3` 启动器的 Windows + 非 UTF-8 代码页 | `installPath` 分支的 `py -3` 与缓存探测前的 `PYTHONUTF8=1` 有单测；真实 ANSI 代码页与仅 `py` 的交互环境未实机验证。 |
| `SessionStart source=clear` | 真实 payload 只实测了 startup/resume/compact；clear 没有等价的 `-p` 触发方式。clear + 锁超时状态机已有单测。 |
| Windows Git Bash 的 `HOME=/c/...` 技能回退 | 已由单测/脚本实测覆盖：`HOME` 为 `/c/...` 时缓存与清单分支可用；真实交互会话仍属 E2E 范围。 |
| 交互式 TUI 的 Hook 信任与通知显示 | 只用 `-p` 测过。 |
| `PowerShell` 工具 | 当前 Claude Code 环境返回 NO-POWERSHELL；matcher 保留但不宣称已验证。 |
| `PostToolUseFailure` 在非 Bash 工具上的行为 | 只测了 Bash。 |
| `SubagentStop` 第二次 block 后子代理是否继续产生新消息 | 探针显示会再次触发 block，但最终消息未变；真实实现只阻断一次。 |
| Microsoft Store 别名实机 | `.cmd` 代码跳过 `WindowsApps`，但未在真 Store 别名环境实测；无 Python 场景已用 `PATH=System32` 验证。 |

## 探针方法（历史记录）

1. `tests/probe/plugin/` 是早期临时探针插件，只注册写日志的 Hook，不随插件发布。
2. `tests/probe/p3_plugin/` 是事件探针插件：四种启动器命令形态、完整/后缀/无 matcher、NotebookEdit/PowerShell matcher；`p3_hook.py` 按 `PROBE_LOG.<form>` 记录 payload。
3. `tests/probe/plugin/probe_hook.py` 把 payload、`PROBE_MODE` 与实际 `out` 追加到 `PROBE_LOG`。
4. `tests/probe/sanitize_payloads.py` 把原始日志脱敏成 `tests/fixtures/payloads/*.json`；`sanitize_shapes.py` 生成 `tests/fixtures/shapes/*.json`。
5. 运行示例：

```bash
PROBE_LOG=/tmp/probe.jsonl PROBE_MODE=context claude -p "If you see a codeword, repeat it." \
  --plugin-dir "D:/Code/项目代码/spec-loop/tests/probe/plugin" \
  --permission-mode bypassPermissions --max-turns 4
```

模式：`context`（SessionStart/SubagentStart 注入）、`deny`/`denywrite`（PreToolUse deny）、`stopblock`（Stop block）、`substopblock`（SubagentStop block）。

6. 临时项目与原始日志不进入仓库。

## Windows 风险修复（2026-12-13）

| 风险 | 修复 | 验证 |
|---|---|---|
| `HOME=/c/...` 与反斜杠 `installPath` 未归一化 | 守卫与清单 Python 侧把 MSYS `/c/...` 归一化为 `C:/...`；`installPath` 统一转 `/`；技能缓存路径依赖 Git Bash 原样解析 | 单测：`HOME=/c/...` 缓存、`HOME=/c/...` + 反斜杠 `installPath`、技能脚本在 `/c/...` HOME 下执行 |
| `sort -V` 退化字典序 | 首选 GNU `sort -V`；不可用时用 Python 按版本数字元组选最大；最后才退回普通 `sort` | 单测：伪造 `sort` 拒绝 `-V`，缓存含 `0.9.0`/`0.10.0`，选中 `0.10.0` |

边界仍保留：PATH 上的 `spec-loop` 无法核验归属；Python 不可用时版本选择退回普通 `sort`；数字元组排序面向 `0.1.0` 这类版本，不承诺复杂预发布语义。

## 已知限制

- runtime、Stop 门禁与 `trusted-change` 技能均已接入；本文件只覆盖 `claude -p` 与 `--plugin-dir` 的本地实测，不覆盖所有交互模式。
