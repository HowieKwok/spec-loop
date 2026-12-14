# 已知债务

## 已处理（M1）

- `first_pending` 绑定分支改用 `STATUSES`，不再硬编码状态白名单。
- 补绑定 `pending` 且入边源未 `done` 的认领拒绝用例。
- 补绑定 `done` 且入边源未 `done` 的认领拒绝用例。
- 更新 `docs/methodology.md` 的树门禁、节点互斥、语义审计与 close 描述。

## 已处理（M1 审查遗留）

- bundle 证据区显示当前指纹与每条证据指纹前缀。
- SubagentStart 锁超时不再给 worker 注入可工作节点。
- 审查原文落盘 `review-text.md` 并随任务归档。
- `tree status` 的 semantic stale 比较当前树哈希；`claimed_at` 拒绝 bool/非有限值。
- hook-protocol 与 methodology 补充 worker/agent_id 与子集容器限制；表亲重叠用例；findings 去重。

## 已处理（M2a）

- 事件时间与节点归属在 freeze 冻结，队列延迟不再改时间或重归属。
- SubagentStop/Stop 排空预算提高到 4s/6s。
- 终态节点在 claim 窗口内的迟到 edit 证据幂等回绑。
- running 节点租约、`tree reclaim`、attempts 上限 3，status 暴露 `lease_expired`/`attempts_exhausted`。

## 已处理（M2a 审查遗留）

- `Stop`/`SubagentStop`/`PostToolUse`/`PostToolUseFailure` 两次排空共享总预算；`Stop` hook timeout 上调到 40s，不变式测试计入 handler 余量。
- 非法或非有限租约按已过期回收；缺失租约回退 entry 租约与 `claimed_at+LEASE_SECONDS`；worker PreToolUse 与 reclaim 共用同一判定。
- worker 无当前绑定不写 ownership；reclaim 对 attempts 达上限的节点直接标 blocked；队列目录不可读写入 DRAIN 日志。
- 补 freeze → reclaim → re-claim → finish → runtime.process 排空用例。

## 已处理（M2b）

- 新增 `resume --force`：只切换 owner 会话，保留全部任务产物，不归档、不新建 task。
- 同 owner no-op、ownerless 自动绑定、inactive 拒绝、跨 owner 无 force 拒绝。
- 树任务 resume 后自动 reclaim 过期 running 节点并清理旧 agent ownership；live worker 默认阻断，需显式 `--allow-live-workers`。
- live 探测与 owner 切换同锁；无 tree.json 跳过 reclaim；reclaim 异常保留部分成功输出；损坏 JSON 抛 ResumeError；live 阻断仅树任务，同 owner no-op 也校验 JSON。
- SessionStart 跨会话提示改为 resume 续跑或 arm --takeover 新建。

## 待处理

### ownership

- 主会话通过 shell 写入的路径不记录 ownership；worker 可能覆盖主会话经 shell 改过的路径。
- PreToolUse 的 ownership 读取是锁外检查，两个 worker 首次并发写同一路径时存在 TOCTOU 窗口；节点路径全树互斥是主保证，ownership 只作第二道防线。
- `ownership.json` 损坏或 owner 值非列表时的提示与测试仍可补强。

### 长任务连续性（M2c）

- SessionStart 只注入一行提示，未包含 stage、树状态与下一步；compact 未实测。

### 规模与工具（M3）

- 树 20 节点、diff 256 KiB、审查 2 轮等上限未提供分阶段或可配置路径。
- review escalated 后没有显式 reset 命令。
- static/manual 验证模式没有 `kind=check` 证据入口。
- 每次编辑重算全量变更指纹；长任务性能未基准化。
- 语义审计尚未绑定契约哈希与 auditor 身份。
