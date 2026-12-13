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

### P2b2 gate/report/tree

- `gate` / `gate show`：契约 hash/confirmed_hash、HEAD、allowed/forbidden 范围、红证据顺序、测试文件基线、当前指纹测试证据、review bundle/diff 哈希、tree audit 与新鲜度；写 `gate.json`，失败退出 1。
- `report build`：结论、验收对照、Diff 审计、测试完整性与盲区；等级只用实测/静态/人工/未通过门禁，不虚构逐项实现位置。
- `tree init/status/audit/close`：确定性结构、深度/宽度/节点数、依赖环、兄弟范围重叠、验收覆盖、done 证据；完整 worker/auditor/并行派发仍在 P5。
- mode：`updated_at` 必填且必须有限，`write_mode` 同步刷新 `expires_at`；归档 task_id 为 `.`/`..` 时回退安全值。
- scope：`*` 不跨路径段、`**` 跨段、无通配路径按目录子树匹配；兄弟重叠保守判断。
- `review record` 要求审查文本回显 `REVIEWED_BUNDLE_SHA256`，防止旧审查文本重放到新 bundle。
- 204 个测试（2 个 POSIX 权限测试 + 1 个 FIFO 测试在 Windows 跳过）。

### Not yet

- P3 Hook 矩阵与 Stop 门禁。
- P4 trusted-change、P4b preflight、P5 task-tree 完整流程。
