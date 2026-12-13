# Verified Hook Behaviour

本文件只记录**实际观测到**的 Claude Code Hook 行为。没有跑过探针的项目写“待验证”，不把推测写成结论。

## 环境

| 项 | 值 |
|---|---|
| Claude Code | 2.1.332 |
| 验证日期 | 2026-12-12（P0）、2026-12-13（P3-0） |
| OS | Windows 11 Pro |
| Python | 3.11.9 |
| 探针 | `tests/probe/plugin`、`tests/probe/p3_plugin`；临时项目在 `%TEMP%\spec-loop-p3-*` |
| 运行方式 | `claude -p ... --plugin-dir tests/probe/p3_plugin --permission-mode bypassPermissions` |

## 已验证

### 事件与字段

- `SessionStart` 触发；payload 含 `session_id`、`transcript_path`、`cwd`、`hook_event_name`、`source`；`source` 为 `startup` 或 `resume`（`--resume` 实测），resume 还带 `seconds_since_last_response`、`context_tokens`、`prompt_cache_likely_expired`、`estimated_cache_write_usd`。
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
- `claude plugin validate --strict` 通过；只有非阻断的 `ICON_MISSING` 警告。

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

## 待验证

| 项 | 说明 |
|---|---|
| `CLAUDE_PLUGIN_ROOT` 在技能/命令的 Bash 中是否展开 | Hook 命令已验证展开；技能/命令的 Bash 环境未验证。P1 用用户级 launcher 兜底。 |
| `SessionStart source=clear/compact` | 只实测了 startup/resume；clear/compact 没有等价的 `-p` 触发方式。 |
| 交互式 TUI 的 Hook 信任与通知显示 | 只用 `-p` 测过。 |
| `PowerShell` 工具 | 当前 Claude Code 环境返回 NO-POWERSHELL；matcher 保留但不宣称已验证。 |
| `PostToolUseFailure` 在非 Bash 工具上的行为 | 只测了 Bash。 |
| `SubagentStop` 第二次 block 后子代理是否继续产生新消息 | 探针显示会再次触发 block，但最终消息未变；真实实现只阻断一次。 |
| Microsoft Store 别名实机 | `.cmd` 代码跳过 `WindowsApps`，但未在真 Store 别名环境实测；无 Python 场景已用 `PATH=System32` 验证。 |

## P0/P3 探针方法

1. `tests/probe/plugin/` 是 P0 临时探针插件，只注册写日志的 Hook，不随插件发布。
2. `tests/probe/p3_plugin/` 是 P3-0 探针插件：四种启动器命令形态、完整/后缀/无 matcher、NotebookEdit/PowerShell matcher；`p3_hook.py` 按 `PROBE_LOG.<form>` 记录 payload。
3. `tests/probe/plugin/probe_hook.py` 把 payload、`PROBE_MODE` 与实际 `out` 追加到 `PROBE_LOG`。
4. `tests/probe/sanitize_payloads.py` 把原始日志脱敏成 `tests/fixtures/payloads/*.json`；`sanitize_shapes.py` 生成 `tests/fixtures/shapes/*.json`。
5. 运行示例：

```bash
PROBE_LOG=/tmp/probe.jsonl PROBE_MODE=context claude -p "If you see a codeword, repeat it." \
  --plugin-dir "D:/Code/项目代码/spec-loop/tests/probe/plugin" \
  --permission-mode bypassPermissions --max-turns 4
```

模式：`context`（SessionStart/SubagentStart 注入）、`deny`/`denywrite`（PreToolUse deny）、`stopblock`（Stop block）、`substopblock`（SubagentStop block）。

5. 临时项目与原始日志不进入仓库。

## 已知限制

- P1 runtime 已接入锁/队列/no-op/errors.log；P3 才接真实事件处理器与 Stop 门禁。
- 本文件只覆盖 `claude -p` 与 `--plugin-dir` 的本地实测，不覆盖所有交互模式。
