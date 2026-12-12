# Changelog

## 0.1.0 — 2026-12-12

### Added

- P0 插件与市场骨架：`.claude-plugin/marketplace.json`、`plugin/.claude-plugin/plugin.json`。
- 手动命令占位：`/spec-loop:task-tree`、`/spec-loop:preflight`。
- 技能与代理占位：`trusted-change`、`adversarial-reviewer`、`tree-worker`、`tree-auditor`。
- 最小 fail-open Hook 入口：`spec-loop-hook`、`spec_loop_hook.py`。
- 结构测试与 `docs/verified-behaviour.md` 骨架。

### P1 runtime

- Shell 无 mode 快速路径：未激活项目不启动 Python。
- UTF-8/fail-open 分发、`SPEC_LOOP_DISABLE`、errors.log。
- `mode.json` 严格激活判断（active/schema/project_root/session/expiry）。
- 原子状态存储、跨平台有界锁、PostToolUse/Failure 队列与排空预算。
- 状态目录 0700/0600、umask 077。
- 项目根解析（git rev-parse/回退文件系统）、`.git/info/exclude` 标记段、linked worktree commondir 回退。
- 只读 git 白名单：拒绝写子命令与危险选项，设置 `GIT_OPTIONAL_LOCKS=0`。
- 78 个测试（2 个 POSIX 权限测试在 Windows 跳过）。

### P2a CLI

- `spec-loop arm/off/clean/status/doctor`：任务建立、失活、清理、紧凑状态、环境诊断。
- `contract init/confirm/set-red/show`：schema 校验、确认、红证据引用。
- state/mode/contract 写入、hash、test_files 基线、exclude 集成。
- CLI 启动器测试。

### P2b1 bundle/review

- fingerprint：git status -z 路径 + sha256 + HEAD，排除状态目录，重命名记录旧路径。
- `evidence list --json`：证据摘要。
- `bundle build`：需求/契约/diff/未跟踪内容/证据/上下文附录；diff 128KiB、未跟踪 64KiB、附录 32KiB、失败输出 8KiB 上限；超限拒绝；review pending + bundle/diff 哈希。
- `review record`：解析 VERDICT / NEED_CONTEXT / blocker，写 round/context_round/status；2 次 NEED_CONTEXT 后 escalated。
- 143 个测试（2 个 POSIX 权限测试 + 1 个 FIFO 测试在 Windows 跳过）。

### Not yet

- P2b2 gate/report/tree。
- P3 Hook 矩阵与 Stop 门禁。
- P4 trusted-change、P4b preflight、P5 task-tree。
