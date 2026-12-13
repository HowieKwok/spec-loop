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
- `trusted-change` 技能正文与四份 reference、`adversarial-reviewer` 审查契约、`/spec-loop:preflight` 命令正文。

尚未完成：

- `task-tree` 命令正文仍是占位，完整并行派发、worker/auditor 语义审计与 ownership 归属仍在开发中。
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

安装后重载或新开会话。插件安装只复制 `plugin/` 目录；`tests/`、`docs/`、`.git` 留在仓库根。

## CLI

```bash
spec-loop arm --goal "任务目标" --session <id>
spec-loop contract init --file contract.draft.json
spec-loop contract confirm --yes
spec-loop contract show
spec-loop status --json
spec-loop doctor
spec-loop off
spec-loop clean --yes --remove-exclude
spec-loop evidence list --json
spec-loop bundle build --context src/app.py
spec-loop review record --file review.txt
spec-loop gate
spec-loop gate show
spec-loop report build
spec-loop tree init --file tree.json
spec-loop tree status
spec-loop tree audit
spec-loop tree close
```

`arm` 要求 git 工作树与 HEAD；脏树需 `--allow-dirty`；已有活跃任务需 `--takeover`。`contract init` 只写草稿，`confirm --yes` 才确认。`clean --yes` 才删除状态，活跃任务需 `--force`。`gate` 写 `gate.json` 并以 1 表示未通过；`gate show` 只读全部检查项。`report build` 需要先有 `gate.json`。`tree init --dry-run` 只校验结构，不写状态；正式 `tree init` 要求活跃 `kind=tree` 任务。

## Hook 矩阵

- `SessionStart`：绑定/刷新会话，注入流程提示；其他会话只提示接管；`source=clear` 在确认 owner 后失活。
- `SubagentStart`：reviewer 注入轮次、bundle 与 bundle sha；worker 认领节点；auditor 注入树路径与被审计树 sha。
- `PreToolUse`：契约确认、编辑范围、状态目录与 `.git` 保护、冻结测试文件、只读代理写入拒绝；Bash/PowerShell 的 git 写命令与受保护路径 shell 写入拒绝。
- `PostToolUse`/`PostToolUseFailure`：记录 edit 证据、ownership 与契约精确测试证据；测试输出保留头尾各 512 KiB；处理器始终返回 `{}`。
- `SubagentStop`：落盘 `VERDICT` / `NODE_STATUS` / `AUDIT`，缺失最多阻断一次。
- `Stop`：在状态锁内运行 gate；失败阻断一次，第二次放行并标记 `needs_user_decision`；指纹或状态变化后重新阻断。

Hook 命令统一为 `sh "${CLAUDE_PLUGIN_ROOT}/scripts/spec-loop-hook"`；无 mode 项目走 shell 快速路径，不启动 Python。`docs/verified-behaviour.md` 记录已实测行为与未验证项。

## 安全边界

- Hook 不是沙箱。`PreToolUse` 的 shell/git 守卫是 best-effort；真正兜底是 `Stop` 门禁的指纹与范围审计。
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

当前 270 个测试覆盖：manifest、启动器 fail-open、状态存储、跨进程锁、队列、路径/exclude、只读 git、runtime 锁+队列、arm/contract/status/doctor、fingerprint、bundle、review、gate、report、tree 基座、Hook 处理器与 Stop 门禁、技能/代理/命令正文。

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

## License

MIT
