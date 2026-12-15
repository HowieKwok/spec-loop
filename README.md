# spec-loop

契约先行、证据门禁的 Claude Code 代码改动插件。

## 当前状态

版本 `0.1.0`，开发预览。

已实现：

- 插件与市场骨架，安装时只复制 `plugin/` 目录。
- Hook 运行时：无状态项目 shell 快速 no-op、UTF-8/fail-open、锁与队列、`errors.log`、只读 git。
- CLI：`arm`、`contract`、`evidence`、`bundle`、`review`、`gate`、`report`、`tree`。
- 审查包与独立审查结果落盘。
- 交付门禁：契约、HEAD、范围、测试证据、审查哈希、树审计。
- Hook 矩阵：`SessionStart`、`SubagentStart`、`PreToolUse`、`PostToolUse`、`PostToolUseFailure`、`SubagentStop`、`Stop`。
- `trusted-change` 技能正文与四份 reference、`adversarial-reviewer` 审查契约、`/spec-loop:preflight` 命令正文、`task-tree` 命令与 `tree-worker`/`tree-auditor` 代理正文。
- task-tree 信任闭环：`tree close` 重跑 gate；树 gate 要求同树语义审计 PASS 且绑定当前契约哈希；确定性校验节点路径 ⊆ 契约与全树两两互斥；worker 写入必须绑定 running 节点。

尚未完成：

- tree 的并行派发与 ownership 仍属 best-effort（ownership 以 `node:<id>` 为 key，可识别主会话 shell 写入记录到 `main`，冲突记录到 `ownership_conflicts.json` 并在 status/report 披露；未知脚本写入不追踪）；bundle 已拼入节点摘要与 covers 覆盖。
- 不要在生产项目依赖当前版本。

## 目标流程

契约 → 红证据 → 范围内实现 → 独立对抗审查 → 证据交付。插件级 Hook 负责范围、证据、审查与 Stop 门禁；模型负责判断，不负责自证。具体操作见 `plugin/skills/trusted-change/SKILL.md`；状态只通过 CLI 写入。

## 复杂长任务边界

- `task-tree` 是**用户手动命令**：只有输入 `/spec-loop:task-tree` 才进入。
- 用户输入这个命令，就是声明“这是复杂长任务”；模型不得因为任务看起来大、文件多或耗时而自动进入。
- 简单任务继续走 `trusted-change` 快速通道；单节点、无并行收益的树会被劝退。
- `preflight` 同样只手动触发，不写状态。

## 安装（本地开发）

```bash
claude plugin marketplace add "D:/Code/项目代码/spec-loop"
claude plugin install spec-loop@spec-loop
claude plugin list
```

安装后必须 `uninstall` 再 `install`，仅重复 `install` 不会刷新本地缓存；随后重载或新开会话。插件安装只复制 `plugin/` 目录；`tests/`、`docs/`、`.git` 留在仓库根。

```bash
claude plugin uninstall spec-loop@spec-loop
claude plugin install spec-loop@spec-loop
```

## CLI

```bash
spec-loop arm --goal "任务目标" --session <id>
spec-loop contract init --file contract.draft.json
spec-loop contract confirm --yes
spec-loop contract show
spec-loop status --json
spec-loop doctor
spec-loop off
spec-loop resume --force
spec-loop clean --yes --remove-exclude
spec-loop evidence list --json
spec-loop evidence record --kind check --outcome pass --summary "人工核对通过"
spec-loop bundle build --context src/app.py
spec-loop review record --file review.txt
spec-loop review reset --yes --reason "用户确认重新审查"
spec-loop gate
spec-loop gate show
spec-loop verify
spec-loop report build
spec-loop tree init --file tree.json
spec-loop tree status
spec-loop tree audit
spec-loop tree reclaim
spec-loop tree close
```

`arm` 要求 git 工作树与 HEAD；脏树需 `--allow-dirty`；新建任务并在已有活跃任务时需 `--takeover`（归档旧任务）。`resume --force` 只切换 owner 会话，保留 contract/evidence/review/gate/tree/audit，不归档、不新建 task；同会话 resume 为 no-op，inactive 任务拒绝。resume 不修复已变化的 HEAD/指纹，gate 仍按当前状态判断。树任务有 live worker 时默认拒绝，探测与 owner 切换在同一 state 锁内；需先停旧会话或显式 `--allow-live-workers`。live 阻断只对 `kind=tree` 生效。`kind=tree` 但尚无 `tree.json` 时跳过 reclaim；reclaim 抛 OSError/其他异常时仍输出 `resumed=true` 与 `reclaim.error`，退出码 1，重跑 `tree reclaim`。contract/tree JSON 损坏时 resume 抛错，不把它当作缺失；损坏校验先于 owner/`--force` 校验，失败时 mode 与任务产物不变。`contract init` 只写草稿，`confirm --yes` 才确认。`clean --yes` 才删除状态，活跃任务需 `--force`。`gate` 写 `gate.json` 并以 1 表示未通过；`gate show` 只读全部检查项；`verify` 与 gate 同判定但只读，不写 `gate.json`、不改 revision，pass 退出 0、fail 退出 1、未激活或非 owner 退出 2。`report build` 需要先有 `gate.json`。`tree init --dry-run` 只校验结构，不写状态；正式 `tree init` 要求活跃 `kind=tree` 任务。`tree close` 在状态锁内重跑 gate，未通过即拒绝；树 gate 要求 `audit.semantic` 为同树 PASS，缺失、FAIL 或 stale 都阻断。`tree reclaim` 回收租约过期的 running 节点并清除旧绑定；显式非法或非有限租约按已过期处理，缺失租约回退 entry 租约与 `claimed_at`；`attempts` 上限为 3，超限节点标记 blocked。放弃树任务用 `off`/`clean`，不要用 close 绕过门禁。

`status --json` 的 `phase` 只表示契约阶段（`init`/`red`）；`stage` 表示流程阶段（`contract`/`change`/`review`/`gate`/`report`）。无契约时 `stage` 为 `null`。SessionStart 使用跳过全量指纹扫描的轻量摘要（`fingerprint_checked=false`），`test_command` 给出契约首条测试命令。`status --json` 还暴露 `ownership_conflicts`（计数与冲突路径）供核对。

`evidence record --kind check --outcome pass|fail|unknown --summary TEXT` 为 `static`/`manual` 记录当前指纹下的检查证据；空 summary、未激活或契约未确认会拒绝，`fail`/`unknown` 永不算通过。gate 与 report 都只认最新一条 check 证据，后续 fail/unknown 会覆盖更早的 pass。`review reset --yes --reason TEXT` 仅允许当前契约的 `escalated`/`failed` 审查，每个契约最多 1 次；记录 actor/time/reason/previous_status/previous_round/previous_context_round，归零 round/context_round，删除旧 `review-text.md` 与旧文本指针并置为 `reset`（备份删除失败写 `errors.log`，恢复失败抛含备份名的 `ReviewError`，残留 `.bak` 随归档），之后必须重新 `bundle build` 生成 round=1 的 pending 审查。`escalated` 始终阻断 `bundle build`，改契约哈希后旧审查既不能 reset 也不能重建，需 `arm --takeover` 新建任务。新 bundle 含递增 `review generation`，旧审查文本不可复用。

语义审计 `merge_audit` 写入 `agent_id` 与 `AUDIT_BINDING` 冻结的 `contract_hash`；绑定缺少 `contract_hash`（含锁超时无绑定）或审计期间契约变化都 fail-closed 标 stale/FAIL；树 gate、report、status 新鲜度与 bundle 树摘要都要求 `semantic.contract_hash` 等于当前契约哈希，缺失或不匹配会失败/stale 并提示重跑 tree-auditor。worker ownership 以 `node:<id>` 为 key（同节点重试与 claim 自动回收重试继承，`main` 独立）；`PostToolUse` 发现路径已被其他 actor 拥有时不阻断但记录冲突（去重并保留最近 200 条），`status` 披露计数与路径、`report` 披露路径与 actor/owner；主会话 shell 仅在 `PostToolUse` 成功事件且可静态识别时记录到 `main`（剥离 heredoc/注释/反引号/`$(...)`，`<<<`/PowerShell 不作 heredoc，引号感知与 fd/`>&file` 重定向，`tee`/`cp`/`mv` 含 `-t`、目录目标 basename 展开与已有目录/盘符绝对目录判定、目录 `cp -r`/`mv` 递归展开（去重后总写入路径单事件上限 200 条，`mv` 源+目标分别计数，超限截断并写 `SHELL_PATHS_TRUNCATED` 错误日志；`ownership.json` 累计可随历史增长），`sed -i` 含组合短选项/`--in-place`/`-e`/`-f`/`--expression`，项目内通配符展开（不重复拼接 cwd），跨段 `cd`（`..` 回根、未知 cwd 保持跳过）与括号子 shell 恢复，PowerShell 反斜杠归一化；未知脚本写入不追踪；ownership-only 事件在 freeze 用完整命令预计算路径、不保留输出、不跑指纹、展示 command 截断 8 KiB，损坏冲突备份带时间戳并写错误日志）；`ownership.json` 存在但非普通文件（目录、符号链接含悬空）、损坏、非对象或 owner 值非列表时对 worker fail-closed，文件不存在仍视为无 ownership，main 不受影响。

`trusted-change` 的 CLI 回退链依次探测 PATH、`CLAUDE_PLUGIN_ROOT`、安装缓存最新版本与 `installed_plugins.json` 的 `installPath`。`contract init --stdin-json` 只对单引号定界符（`<<'JSON'`）的 heredoc 正文按数据对待：只有主会话的单条受控 CLI 调用可跳过禁止路径字面量扫描；启动器路径必须落在项目 `plugin/scripts`、`CLAUDE_PLUGIN_ROOT`、安装缓存或 `installPath`，子代理不享受豁免；未加引号/双引号定界符、尾随 `;`、`&&`、管道、重定向、注释或引号内的伪 heredoc 仍按普通 shell 拒绝。

## Hook 矩阵

- `SessionStart`：绑定/刷新会话，注入紧凑恢复摘要（kind/task、stage、gate/review、证据计数，树任务含节点计数、blocked、lease_expired、attempts_exhausted、audit/semantic 与唯一下一步）；`source=compact` 与 `startup` 一致且不改 owner；其他会话提示 `resume --force` 续跑或 `arm --takeover` 新建；`source=clear` 在非锁超时且确认 owner 后失活。
- `SubagentStart`：reviewer 注入轮次、bundle 与 bundle sha；worker 认领节点；auditor 注入树路径与被审计树 sha。
- `PreToolUse`：契约确认、编辑范围、状态目录与 `.git` 保护、冻结测试文件、只读代理写入拒绝；worker 必须绑定 running 节点且路径同时在节点与契约范围内；Bash/PowerShell 的 git 写命令与受保护路径 shell 写入拒绝。主会话的单条受控 CLI 状态操作可豁免 heredoc 字面量扫描。
- `PostToolUse`：记录 edit 证据、ownership（worker 以 `node:<id>` 为 key）、可识别的主会话 shell 写入、事后 ownership 冲突与契约精确测试证据；事件时间与节点归属在 freeze 时冻结；测试输出保留头尾各 512 KiB；处理器始终返回 `{}`。
- `PostToolUseFailure`：shell 事件记录测试失败证据、不记录 shell ownership；Write/Edit 失败事件不写 edit 证据、ownership 或冲突且不入队；处理器始终返回 `{}`。
- `SubagentStop`：落盘 `VERDICT` / `NODE_STATUS` / `AUDIT`，缺失最多阻断一次；handler 前后两次排空共享总预算 4s（Stop 6s）。
- `Stop`：在状态锁内运行 gate；hook timeout 40s；失败阻断一次，第二次放行并标记 `needs_user_decision`；指纹或状态变化后重新阻断。

Hook 命令统一为 `sh "${CLAUDE_PLUGIN_ROOT}/scripts/spec-loop-hook"`；无 mode 项目走 shell 快速路径，不启动 Python。`docs/verified-behaviour.md` 记录已实测行为与未验证项。

## 安全边界

- Hook 不是沙箱。`PreToolUse` 的 shell/git 守卫是 best-effort；真正兜底是 `Stop` 门禁的指纹与范围审计。
- `CLAUDE_PLUGIN_ROOT` 在技能/命令的 Bash 中不保证存在；`trusted-change` 会回退到安装缓存与 `installed_plugins.json`。
- `contract init --stdin-json` 的 heredoc 正文可能包含 `forbidden_paths` 字面量；只有 `<<'JSON'` 单引号定界符的正文不是 shell 命令。豁免只覆盖主会话单条受控 CLI 调用，且启动器路径需可核验。PATH 上的 `spec-loop` 无法核验归属，仍属 best-effort 边界。
- 启动器路径含空格时，直接 `sh "<路径>"` 调用；不要依赖未加引号的 `$SL` 展开。
- Git Bash 的 `HOME=/c/...` 与反斜杠 `installPath` 会在技能回退与守卫信任集中归一化为 Windows 绝对路径。
- 无 GNU `sort -V` 时按版本数字元组选择最新缓存；只有 Python 不可用时才退回普通 `sort`。
- 状态文件可被同权限进程改写；信任模型是约束诚实代理，不是对抗恶意代理。
- `PostToolUseFailure` 的 payload 通常只有错误文本，没有完整 stdout/stderr；完整输出日志只在 `PostToolUse` 可用。
- Windows 上的 `0700/0600` 是尽力而为，不承诺 ACL。

## 仓库结构

```text
.claude-plugin/marketplace.json     # 市场清单，source: ./plugin
plugin/                             # 插件根（安装时被复制）
  .claude-plugin/plugin.json
  commands/                         # task-tree、preflight（手动命令）
  skills/trusted-change/
  agents/                           # reviewer、worker、auditor
  hooks/hooks.json
  scripts/                          # 启动器 + spec_loop 包
tests/                              # 结构、契约、Hook、E2E 测试
docs/                               # verified-behaviour 等
```

## 开发验证

```bash
python -m unittest discover -s tests -v
claude plugin validate "D:/Code/项目代码/spec-loop" --strict --json
```

当前测试覆盖：manifest、启动器 fail-open、状态存储、跨进程锁、队列、路径/exclude、只读 git、runtime 锁+队列、arm/contract/status/doctor、fingerprint、bundle、review、gate、report、tree 基座与信任闭环、Hook 处理器与 Stop 门禁、技能/代理/命令正文。

## 范围边界

- 不做 MCP 服务、不做多宿主 adapter、不做公共 marketplace 发布。
- 不内置通用编辑、调试、计划类技能；这些由宿主或用户自行提供。
- 不自动提交、不建 worktree；提交与推送由维护者执行。
- task-tree 只做用户显式声明的复杂长任务；模型不得自动进入。

## 提交前

`plugin/scripts/spec-loop` 与 `plugin/scripts/spec-loop-hook` 需要可执行位。若开发机 `core.filemode=false`，首次提交前执行：

```bash
git add --chmod=+x plugin/scripts/spec-loop plugin/scripts/spec-loop-hook
git ls-files -s plugin/scripts
```

提交与推送由维护者执行。

## 文档

- 已验证 Hook 行为：`docs/verified-behaviour.md`
- 性能基准：`docs/performance-baseline.md`

## License

MIT
