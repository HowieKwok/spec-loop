# spec-loop

契约先行、证据门禁的 Claude Code 代码改动插件。

**状态：0.1.0 P1 运行时。** 已有插件/市场骨架、Shell 无 mode 快速路径、UTF-8/fail-open 分发、mode/session no-op、原子状态存储、跨平台锁与 PostToolUse 队列、errors.log、kill switch、只读 git 白名单。`hooks.json` 仍为空，事件注册在 P3；`trusted-change`、`preflight`、`task-tree` 仍是占位，P2–P5 才实现 CLI、门禁与任务树。不要在生产项目依赖当前版本。

## 目标流程

契约 → 红证据 → 范围内实现 → 独立对抗审查 → 证据交付。插件级 Hook 负责范围、证据、审查与 Stop 门禁；模型负责判断，不负责自证。

## 复杂长任务边界

- `task-tree` 是**用户手动命令**，不是技能：只有输入 `/spec-loop:task-tree` 才进入。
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
tests/                              # 结构/契约测试
docs/                               # verified-behaviour 等
```

## 开发验证

```bash
python -m unittest discover -s tests -v
claude plugin validate "D:/Code/项目代码/spec-loop" --strict --json
```

当前测试钉住 P0 骨架与 P1 运行时：manifest、目录、启动器 fail-open、状态存储、跨进程锁、队列、路径/exclude、只读 git 白名单、运行时锁+队列集成。

## 不做什么

- 不迁移 `plain-speak`、`bug`、`executing-plans`、`brainstorming`、`precise-edit`。
- 不复制 Fluxen 的 rules、CLAUDE.md、handoff、架构门禁脚本与项目路径。
- 不做 MCP 服务、不做多宿主 adapter、不做公共 marketplace 发布。
- 不自动提交、不建 worktree；git 写操作由用户手动完成。

## 提交前

`plugin/scripts/spec-loop` 与 `plugin/scripts/spec-loop-hook` 需要可执行位。当前开发机 `core.filemode=false`，首次提交前由你执行：

```bash
git add --chmod=+x plugin/scripts/spec-loop plugin/scripts/spec-loop-hook
git ls-files -s plugin/scripts
```

AI 不执行 git 写操作。

## 文档

- 已验证 Hook 行为：`docs/verified-behaviour.md`

## License

MIT
