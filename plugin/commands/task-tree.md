---
description: 仅在用户输入 /spec-loop:task-tree 时执行：把复杂长任务拆成可并行节点并做树级审计。
argument-hint: "[复杂长任务目标]"
disable-model-invocation: true
---

# /spec-loop:task-tree 任务树

用户已手动输入本命令。把复杂长任务拆成可独立验收、可并行执行的节点，并在整树范围做审计与门禁。状态只走 `spec-loop` CLI，不要手写 `tree.json`、`audit.json` 或任何状态文件。

## 何时使用

- 使用：目标包含 ≥2 个可并行或强依赖的子任务，单节点可独立测试，整树需要范围隔离。
- 不使用：单文件小改、无法拆分验收、只读评审；后者用 `/spec-loop:preflight` 或普通 `trusted-change`。

## 1. 建树任务与契约

- 每条 Bash 调用内先按 `trusted-change` 定义 `SL`：优先 PATH 上的 `spec-loop`，否则用插件或安装缓存启动器；变量不跨调用保留，启动器含空格时直接 `sh "<启动器>"`。CLI 不可达时停止，不要手写状态。
- 若已有活跃任务：先说明并征得用户明确同意。属于本会话时确认是继续还是新建；属于其他会话时，确认无并发写入后，续跑现有任务用 `$SL resume --force`（存在 live worker 时先停旧会话，或显式加 `--allow-live-workers`），新建树才用 `$SL arm --takeover --kind tree --goal "<整树目标>"` 并说明会归档旧任务。没有活跃任务时用 `$SL arm --kind tree --goal "<整树目标>"`。
- 工作树脏时 `arm` 会拒绝；确需保留既有改动时加 `--allow-dirty`，并把改动写进契约基线说明。
- 先向用户展示契约草案（acceptance、allowed_paths、test_commands）与树草案，取得明确确认后再 `$SL contract init --stdin-json`、`$SL contract confirm --yes` 与 `tree init`。`acceptance` 是整树验收；`allowed_paths` 必须覆盖所有节点的 `allowed_paths`；节点的 `covers` 引用 acceptance id。
- 契约未确认时 Hook 拒绝 worker 编辑，gate 的 contract 检查会失败；契约缺失时 `tree audit` 也会失败。

## 2. 树草案

先给用户展示草案并得到确认，再写状态。节点字段：

- `id`：稳定短标识。
- `parent`：父节点 id；根节点省略。
- `covers`：对应的契约验收 id。
- `allowed_paths`：该节点允许修改的项目内路径；必须由确定性检查证明 ⊆ 契约 `allowed_paths`；任意两个节点路径不得重叠。
- 可选 `status`（默认 pending）、`attempts`、`evidence_ids`。

边 `edges` 用 `{from, to}` 表示依赖。`dispatch_queue` 的每个元素是 `{node_id, status: "pending"}`，按数组顺序派发；`edges` 只表达依赖，调度者必须保证被依赖节点先完成。`batch_baseline` 记录批次基线。

约束：节点 ≤20、深度 ≤3、每个父节点子节点 ≤8；每个节点 `covers` 非空，且所有节点 `covers` 的并集必须覆盖契约全部验收；所有节点路径两两不重叠（含父子、表亲与多根）；依赖无环；`allowed_paths` 不得落在状态目录或 `.git`。

确定性检查覆盖 schema、节点 id/parent、数量/深度、依赖环、路径格式、节点路径 ⊆ 契约、forbidden 重叠、全树路径两两互斥与 covers 并集。节点路径 ⊆ 契约的证明只支持字面路径容器与 `prefix/**` 容器；其他 glob 容器会被保守拒绝，需要改写契约或节点路径。done 证据只在 `tree audit` 与 gate 检查，`tree init`/`--dry-run` 不校验。

## 3. 初始化与审计

1. 首选 `$SL tree init --stdin-json <<'JSON' ... JSON`；草案文件已存在于允许路径时可用 `--file`。先用 `--dry-run` 自检。
2. 初始化被拒时按 findings 修草案，不要绕过。
3. 草案阶段不跑 `tree audit`；全部节点完成后再按第 5 节重跑 audit（要求全部 done）与语义审计。

## 4. 派发 worker

- 按 `dispatch_queue` 顺序并行启动 `spec-loop:tree-worker`；非锁超时时 SubagentStart 会自动认领 pending 节点并注入节点与 `allowed_paths`。CLI 只认领 edges 入边源节点全部 done 的节点；依赖未完成时返回“无待派发节点”。
- 每批 worker 启动后、下一批派发前，只读 `tree.json` 的 `dispatch_queue`，核对刚派发节点已变为 `status=running` 且 `agent_id`、`claimed_at` 非空；最后一批派发后也要核对。节点仍是 pending 或没有绑定时，说明认领失败，停止后续派发并人工处理。
- 检查 `~/.claude/spec-loop/errors.log` 在本次派发时间段内是否新增 `LOCK_TIMEOUT`；只看新增记录，不要被历史或其他项目的记录误判。
- 认领会写 15 分钟租约。`tree status --json` 的 `lease_expired` 列出过期 running 节点；先 `$SL tree reclaim` 回收，再重新派发。回收会清除旧 agent 绑定与 ownership。
- `attempts` 上限为 3。节点达到上限会被标记 `blocked` / `attempts exhausted`；`tree status --json` 的 `attempts_exhausted` 可见，不要继续重试，改树或升级。
- 不要手工改树状态或给 worker 指定越界路径。同一路径已被其他 worker 或主会话修改时，worker 编辑会被拒绝；停止并升级。
- worker 只有文件编辑与只读工具，没有 Bash，不运行测试命令；done 节点的证据来自 Hook 自动记录的编辑证据，SubagentStop 会把它绑定到节点。
- worker 末行必须是：

```text
NODE_STATUS: done|blocked|failed
```

- `blocked`/`failed` 源节点会让下游无法认领；先读 `tree status` 的 `blocked` 列表，按原因重试、改树或升级，不要死等。

## 5. 整树交付

1. 所有节点 done 后，主会话执行契约 `test_commands`，补齐整树测试证据。`tree audit` 与 gate 会拦截非终态节点，但交付前仍要逐节点读 `tree.json` 确认 `status=done`。若 `lease_expired` 非空，先 `$SL tree reclaim` 并重新派发，再进入交付。
2. 重跑 `$SL tree audit`，让确定性检查与 done 证据对应最终树；再启动 `spec-loop:tree-auditor` 做语义审计。审计者只读，末行 `AUDIT: PASS|FAIL`；FAIL 时修树并重新 audit/复审，不要 `tree close`。
3. 在 `kind=tree` 时完成 bundle、独立审查、gate 与 report；gate 的 tree 检查要求 audit 的树哈希与当前树一致，并要求 `audit.semantic` 为同树 PASS、`stale=False`；report 会读取节点状态。
4. `$SL tree close` 会在持有状态锁时重跑 gate；gate 未通过则拒绝关闭。通过后归档新鲜 gate/tree/audit，并把任务 kind 改回 change。放弃树任务用 `$SL off` 或 `$SL clean --yes --force`，不要用 close 绕过门禁。
5. 给用户的四段交付说明必须列出节点状态、covers 覆盖、越界与未验证项。

## 硬规则

- 状态只走 CLI；不手写 `tree.json`、`audit.json`、`mode.json`。
- 节点只改自身 `allowed_paths`，且必须在契约范围内；需要越界时暂停并征求用户。
- 存在 pending/running/failed/blocked 节点时 `tree audit` 与 gate 会失败；不得关闭或宣称完成，仍需人工核对 `tree.json`。
- 租约过期用 `tree reclaim` 回收；attempts 达上限即升级，不要绕过门禁。
- 不 commit、不 push；提交由用户手动完成。
- 树任务的 bundle 已拼入节点摘要与 covers；reviewer 仍看不到未变更调用方与运行时行为，交付说明要列出人工核对项。
