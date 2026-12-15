# Hook 协议参考

插件用 Hook 在工具调用前后做范围、证据与门禁检查。Hook 是 best-effort 守卫，不是安全沙箱；真正兜底是 Stop 门禁的指纹与范围审计。

## 激活

- 状态根在项目内，已被仓库忽略规则与代码层双重过滤。
- shell 快速路径从 `CLAUDE_PROJECT_DIR` 或 `PWD` 向上找 `mode.json`，遇到 `.git` 停止。没有 `mode.json` 时，shell 启动器对所有事件直接返回 `{}`，不启动 Python，不建目录，不写日志。
- `mode.json` 存在时，即使 `active=false` 或已过期，也会启动 Python；分发器再按 `is_active` 决定放行、提示或返回 `{}`。
- `is_active` 要求：`active=true`、schema=1、项目根匹配、`updated_at` 有效、`expires_at` 有效（若存在）。
- owner 会话匹配时不受空闲过期影响；owner 缺失时按 TTL 或 `expires_at` 判断；会话不匹配时返回未激活。
- SessionStart 的结果按状态机区分：

| 条件 | 结果 |
|---|---|
| `source=clear`，owner 缺失或同会话，`active=true`，非锁超时 | 置 `active=false`，返回 `{}` |
| `source=clear`，锁超时 | 返回 `{}`，不改状态；任务保持活跃 |
| `source=clear`，属于其他会话 | 返回 `{}`，任务保持活跃 |
| `is_active=true`，owner 缺失且未过期，非锁超时 | 自动把当前会话绑定为 owner，返回活跃上下文 |
| `is_active=true`，锁超时（`_spec_loop_lock_timeout`），非 clear | 只返回活跃上下文，不绑定 owner、不写状态 |
| `is_active=true`，owner 匹配 | 返回活跃上下文；owner 匹配不受空闲过期影响 |
| `mode.active=true` 但 `is_active=false`（会话不匹配，或 owner 缺失且已过期） | 返回 `resume --force` / `arm --takeover` 提示 |
| `active=false`，或 schema 与 `updated_at` 无效 | 返回 `{}` |

- 新会话在 owner 缺失且未过期、且非锁超时时会自动绑定；锁超时只注入上下文、不绑定。`clear` 锁超时返回 `{}`、不注入、不写状态。会话不匹配或 owner 缺失且已过期时提示续跑或新建：`resume --force` 只换 owner，保留全部任务产物且不归档；`arm --takeover` 才归档旧任务并新建 task。
- 活跃任务的 SessionStart 注入紧凑恢复摘要：`kind`/`task`、`stage`、`gate`/`review` 结果、证据计数，以及唯一「下一步」动作；树任务额外包含节点计数、`blocked`、`lease_expired`、`attempts_exhausted`、`audit`/`semantic` 新鲜度。摘要使用跳过全量工作树指纹扫描的轻量口径，不写任务产物；`source=compact` 与 `startup` 路径一致，不替换 owner；`source=clear` 行为不变。
- `SPEC_LOOP_DISABLE=1`：在读状态前直接 `{}`。

## 状态

- 所有状态写入只经过 `spec-loop` CLI 或 Hook；模型不要手写。
- `resume --force` 只切换 owner 会话并刷新激活时间，保留 contract/evidence/review/gate/tree/audit；同会话 no-op，inactive 任务拒绝。resume 不修复已变化的 HEAD/指纹，gate 仍按当前状态判断。树任务有 live worker 时默认拒绝，探测与 owner 切换在同一 state 锁内；需先停旧会话或显式 `--allow-live-workers`；live 阻断只对 `kind=tree` 生效。resume 后自动 `tree reclaim` 过期节点；无 `tree.json` 时跳过 reclaim；reclaim 抛 OSError/其他异常时 CLI 仍输出 `resumed=true` 与 `reclaim.error`，返回 1 但 owner 切换已生效。contract/tree JSON 损坏时 resume 抛错，不按缺失处理；损坏校验先于 owner/`--force` 校验，失败时 mode 字节与任务产物不变。`arm --takeover` 仍是归档旧任务并新建 task。
- `spec-loop verify [--json]` 复用 gate 的 `evaluate` 只读判定：pass 退出 0，fail 退出 1，未激活或非 owner 退出 2；不写 `gate.json`、不改 revision，也不改变 Stop 门禁行为。
- `evidence record --kind check --outcome pass|fail|unknown --summary TEXT` 绑定当前指纹追加 kind=check 证据；空 summary、未激活、契约未确认或非法 kind/outcome 拒绝且不写 evidence。gate 与 report 非测试模式只认最新一条 check 证据：必须是当前指纹下 `outcome=pass` 且说明非空；后续 `unknown`/`fail` 会覆盖更早 pass，`unknown`/`fail` 永不算通过。
- `review reset --yes --reason TEXT` 仅允许当前契约（`review.contract_hash` 匹配）的 `escalated`/`failed` 审查，每个契约最多 1 次；记录 actor/time/reason/previous_status/previous_round/previous_context_round，将 `round`/`context_round` 归零，旧 `review-text.md` 备份到临时名、写入成功后才删除并清除旧文本指针，状态置为 `reset`；之后必须重新 `bundle build` 才能 `review record`。备份删除失败按调用方 env 写 `errors.log`（残留 `.bak` 随任务归档）；`review.json` 写入失败时恢复旧文本，恢复也失败则写错误日志并抛含备份名的 `ReviewError`。`escalated` 始终阻断 `bundle build`，改契约后旧审查既不能 reset 也不能重建，需 `arm --takeover` 新建任务；合法 reset 后再改契约可直接重建新 pending。bundle 含递增 `review generation`，保证 reset 后新 bundle sha 不同，旧审查文本不可复用。
- 写入是临时文件加原子替换；每项目一把锁。
- `PostToolUse` 与 `PostToolUseFailure` 可入队；带上下文或阻断答案的事件等锁；失败的 Write/Edit 事件（`PostToolUseFailure`）不入队。
- 错误日志在用户级目录，不写项目内。
- `tree close` 在已持有的状态锁内重跑 gate；gate 未通过即拒绝关闭，不提供静默绕过。通过后归档 tree/audit 与新鲜 `gate.json` 快照；复制或删除快照中途失败时回滚并保持可重试；回滚也失败时抛错并提示从归档手工恢复；close 不删除、不移动 `gate.json`，重跑 gate 会更新其内容。放弃树任务用 `off`/`clean`，不要用 close 绕过门禁。
- 树任务的 gate 要求 `audit.semantic` 为同树 PASS：`result=PASS`、`stale=False`、`tree_sha256` 等于当前树哈希，且 `contract_hash` 等于当前契约哈希。`SubagentStart` 的 `AUDIT_BINDING` 冻结 `tree_sha256` 与 `contract_hash`；`merge_audit` 写入 `agent_id` 与绑定时的 `contract_hash`，若绑定缺失 `contract_hash`（含锁超时无绑定/旧夹具）按 fail-closed 标 stale/FAIL（`no contract baseline`），审计期间契约变化同样标 stale/FAIL（`contract changed during audit`）；树变化时 stale，缺失/FAIL/stale/契约哈希不匹配都会阻断 gate 与 close，并提示重跑 tree-auditor；report、status 新鲜度与 bundle 树摘要同样校验语义契约哈希，旧树任务缓存 `gate.json` 不会误通过。
- 确定性 tree checks 强制：每个节点 `covers` 非空；节点路径可证明 ⊆ 契约 `allowed_paths`；全树节点路径两两互斥（含父子、表亲与多根）。
- 树任务的 bundle 拼入节点摘要、covers 与 audit 结果，不占 diff/未跟踪/上下文预算。
- `tree.claim` 只选择 edges 入边源节点全部 done 的 pending 节点；依赖未完成时 SubagentStart 返回“无待派发节点”，并列出 `tree status` 的 `blocked` 节点与阻塞源。源 blocked/failed 时下游不会认领。损坏的 edges（非列表、显式 null、边非对象、缺/空/非字符串 `from` 或 `to`、悬空 `from`/`to`）按全树 fail-closed 处理：任一损坏边都会让所有 pending 节点不可认领，直到修复 tree.json；status 显示 `<invalid edge(s)>`，`blocked` 条目含 `blocked_sources`。损坏边提示为“树数据损坏，修复 tree.json 或升级”。
- `PreToolUse` 编辑时，worker 必须已绑定一个 running 节点，且写入路径同时在节点 `allowed_paths` 与契约 `allowed_paths` 内；未绑定、节点非 running、任务类型不符或越界一律拒绝。租约判定与 reclaim 共用 `tree.lease_deadline`：显式非法或非有限租约视为过期，缺失租约回退 entry 租约与 `claimed_at+LEASE_SECONDS`，旧 claimed_at 超 15 分钟同样拒绝。绑定通过后，worker 不得写其他执行者已在 `ownership.json` 中记录的路径；worker ownership 以 `node:<id>` 为 key，同节点重试继承，`main` 保持独立；自己拥有的路径与主会话编辑仍允许。多 owner 时当前 worker 在集合中即允许；worker 必须有 `agent_id` 才能写入，无 `agent_id` 的 `worker` ownership key 只用于历史记录，PreToolUse 不再放行；worker 无当前绑定时不写 ownership；ownership.json 存在但非普通文件（目录、符号链接含悬空）、损坏、非对象或 owner 值非列表时对 worker fail-closed 并提示 ownership 错误，文件不存在仍视为无 ownership，main 不受影响。ownership 是第二道防线，PreToolUse 读取仍在锁外，并发首次编辑存在短暂窗口；节点范围互斥才是主保证。
- `freeze` 在事件发生时记录 `_spec_loop_event_time` 与 `_spec_loop_node_id`；队列延迟排空不会把证据时间改成排空时间，也不会按排空时的绑定重新归属。
- `SubagentStop` 与 `Stop` 的排空预算是 handler 前后共享的总预算 4s/6s，仍满足 hook timeout 不变式；`Stop` hook timeout 为 40s。终态节点在 claim 窗口内的迟到 edit 证据会幂等回绑到 `evidence_ids`；窗口外或非终态节点忽略。
- `tree.claim` 写 15 分钟租约；`tree reclaim` 回收过期 running 节点并清除旧 agent 绑定与 ownership（含 `node:<id>` 与旧 agent key，保留 `main`）；活跃租约不会被抢。显式非法或非有限租约按已过期处理，缺失租约回退 entry 租约与 `claimed_at+LEASE_SECONDS`；`attempts` 上限为 3，超限节点在 reclaim 或 claim 时标记 `blocked` / `attempts exhausted`；`tree status --json` 暴露 `lease_expired` 与 `attempts_exhausted`。队列目录不可读时写 `DRAIN_BUDGET` 错误日志。
- `PostToolUse` 编辑或可识别的主会话 shell 写入若路径已被其他 actor 拥有，不阻断写入，但把冲突（path/owners/actor/command/evidence_id/time）追加到 `ownership_conflicts.json`，`status` 披露计数与路径、`report` 披露路径与 actor/owner；冲突按 path/owners/actor/command 去重、保留最近 200 条，损坏文件备份为带时间戳 `.corrupt.*` 并纳入任务归档，写入失败会恢复原文件并按调用方 env 写错误日志。`ownership.json` 损坏时主会话 shell/编辑不静默丢弃：写错误日志并记录 `owners=["<invalid>"]` 冲突供 status/report 披露。shell 冲突记录实际命令文本（截断 400 字符）。主会话 shell 仅在 `PostToolUse` 成功事件且可静态识别时计入 `main` ownership：Bash 下先剥离 heredoc 正文（含 `<<-` 与 `<<\EOF` 反斜杠定界符）、注释、反引号与 `$(...)` 内容，`<<<` here-string 与 PowerShell 不按 heredoc 处理；按引号与反斜杠规则切分（单引号内不处理反斜杠转义），支持无空格 `>`、忽略引号内 `>` 与 `2>`/`2>&1`/`2>& 1`/`1>`/`&>` fd 重定向、`>&file` 文件重定向；支持 `tee`、`cp`/`mv`（含 `-t`/`--target-directory`、目录目标按源 basename 展开，已有目录按项目根或盘符绝对路径判定，带 root 时目录源按 `cp -r`/`mv` 递归展开到文件；目录递归上限作用于去重后的总写入路径（`SHELL_PATH_LIMIT=200`；上限按单事件计，`ownership.json` 累计可随历史增长；`mv` 源与目标各计一条，故 `mv` 目录超过 100 文件即可能截断），收集到第 201 个文件即停止遍历（目录与文件名排序保证截断子集确定），最终路径截断到上限；事件确实入队时按调用方 env 写 `SHELL_PATHS_TRUNCATED` 错误日志（测试命令同时命中写入时按预计算截断结果写一次），直接记录 ownership 但无实际可记录路径时不写日志；队列预计算与 ownership/冲突只记录截断后的路径，排水时对超长预计算列表也按上限截断并写日志，测试命令同时命中写入时始终传递预计算路径（含空列表）不重算或重复写日志）、`sed -i`（含 `--in-place`、`-Ei`/`-ri`、`-e`/`-f`/`--expression`/`--file` 及紧贴参数）；项目内通配符（`*`/`?`/`[`）按根目录展开到现有文件，展开结果直接相对项目根、无匹配则不记录字面量；跨段跟踪 `cd` 相对目录（`cd ..` 回到根，未知 cwd 保持 `None` 不被相对 `cd` 恢复）并在括号子 shell 内保存/恢复，遇到 `~`、变量或未知 cwd 时跳过相对路径；命令替换后紧邻的 `#` 不按注释处理；PowerShell 保留反斜杠并在入 ownership 前归一化为 `/`。`PostToolUseFailure` 不记录 shell ownership，也不为失败编辑写 edit 证据、ownership 或冲突（且不入队）；任意脚本或未知命令的写入不追踪，这是明确边界。仅 ownership 的可识别写入事件在 freeze 时用完整命令预计算路径并随队列事件传递（队列展示 command 截断至 8 KiB），不保留 `tool_response` 且跳过全量指纹计算。`tree.claim` 自动回收并立即重试同一节点时保留该 `node:<id>` ownership；显式 `tree reclaim` 才清理。

## Hook 矩阵

| 事件 | 作用 |
|---|---|
| SessionStart | 非锁超时时绑定或刷新会话，注入恢复摘要与唯一「下一步」；`clear` 在非锁超时且 owner 缺失或同会话时失活；`clear` 锁超时返回 `{}`、不改状态；`compact` 与 `startup` 一致且不改 owner |
| SubagentStart | reviewer 注入轮次、bundle 路径与 sha；worker 认领节点；auditor 注入树路径与树 sha |
| PreToolUse（编辑） | 契约确认、范围与禁止路径、状态目录与 `.git` 保护、冻结测试文件、只读代理写入拒绝 |
| PreToolUse（shell） | 拒绝 git 写命令；只读代理只允许只读 shell；状态与禁止路径只允许只读命令；主会话单条受控 CLI 调用例外 |
| PostToolUse（编辑） | 记录 edit 证据、ownership 与事后冲突披露；指纹 |
| PostToolUse（shell） | 记录测试证据与可识别的主会话 shell 写入 ownership/冲突；pass/fail/unknown、命令、指纹、日志 |
| PostToolUseFailure（编辑） | 不写 edit 证据、ownership 或冲突，不入队 |
| PostToolUseFailure（shell） | 记录测试失败证据；不记录 shell ownership |
| SubagentStop | 落盘 `VERDICT`、`NODE_STATUS`、`AUDIT`；缺失最多阻断一次 |
| Stop | 在状态锁内跑 gate；失败阻断一次，第二次放行并标 `needs_user_decision` |

## 输出形状

- 纯放行：`{}`。
- 编辑拒绝：`{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"..."}}`。
- 上下文注入：`{"hookSpecificOutput":{"hookEventName":"<Event>","additionalContext":"..."}}`。
- Stop 或 SubagentStop 阻断：`{"decision":"block","reason":"..."}`。

不要混写形状；`deny` 与 `block` 的 reason 控制在 400 字符内。

## 范围与证据

- `allowed_paths` 限制写；读可以超出范围。
- `forbidden_paths` 优先于 allowed。
- 测试文件默认冻结；契约允许才可改。
- 状态目录与 `.git` 不可编辑；shell 写入也拒绝。
- 指纹覆盖状态目录之外的全部变更；范围检查单独限制 `allowed_paths`。
- `PostToolUse` 的 Bash 没有可靠退出码；`exit_code` 可为空，`unknown` 不满足门禁。
- 完整测试日志保留头尾各 512 KiB；evidence 只带摘要与 `output_file`。

## Stop 门禁

顺序通常是：契约确认 → HEAD 未变 → 范围 → 红证据 → 测试文件基线 → 当前指纹下测试通过 → 审查 PASS → 树审计 PASS。

- 任一失败阻断一次；完整结果写 `gate.json`。
- 第二次 Stop 检测到自己的阻断标记后放行，写 `needs_user_decision`；这不是通过。
- `contract`、`review`、`tree` 等门禁状态文件 schema 校验失败会阻断一次。`mode.json` 的 schema 无效时，Hook 视为未激活，Stop 直接返回 `{}`，不运行 gate；这是已知 fail-open 边界。顶层分发异常 fail-open；PreToolUse 处理异常按拒绝；Stop 处理异常按阻断一次（`stop_hook_active` 时放行）。

## 审查与子代理

- reviewer 只读，工具仅 Read/Grep/Glob；必须回显 `REVIEWED_BUNDLE_SHA256`。
- worker 只改节点范围；auditor 只读审计树。
- 子代理 Hook 是否触发、是否带 `agent_id` 取决于宿主；不成立时串行加主会话落盘。
- 缺失 verdict 不是 PASS；由 Stop 门禁兜底。

## 已知边界

- PowerShell 工具在当前环境不可用；matcher 保留但不宣称已验证。
- SessionStart `source=clear` 未在真实 payload 完整验证；`source=compact` 已用 `claude -p --continue "/compact"` 实测，payload 额外带 `prompt_id` 与 `model`，不改变本协议的 `source` 分支。
- PostToolUseFailure 通常只有 error，没有完整 stdout/stderr。
- shell 与 git 守卫可被拼接绕过；不是沙箱。
- 受控 CLI 豁免只认单条简单调用，且只接受单引号定界符 `<<'JSON'` 的 heredoc；伪造启动器路径、未加引号/双引号定界符、注释或引号内的 heredoc 标记、拼接与重定向仍拒绝；PATH 上的 `spec-loop` 无法核验归属。
- 启动器路径与 `HOME` 中的 MSYS `/c/...`、反斜杠 `installPath` 会归一化为 Windows 绝对路径；归一化只影响信任匹配，不改变实际执行的 shell 命令。
- Windows 的 `0700/0600` 是尽力而为，不承诺 ACL。
- static/manual 证据来自 CLI `evidence record --kind check`，不是自动测试；Hook 不自动生成 check 证据。
- tree 的并行派发与 ownership 仍属 best-effort；ownership 以 `node:<id>` 为 key 并记录可识别主会话 shell 写入，但任意脚本/未知命令写入不追踪，PreToolUse 读取仍为锁外检查；bundle 已拼入节点摘要与 covers；worker/auditor 语义审计正文已实现，但真实并行会话未完整实测。
