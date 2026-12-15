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

## 已处理（M2c）

- SessionStart 活跃任务注入紧凑恢复摘要：kind/task、stage、gate/review、证据计数、唯一下一步；树任务含节点计数、blocked、lease_expired、attempts_exhausted、audit/semantic。
- `status_summary(scan_fingerprint=False)` 跳过全量工作树指纹扫描；SessionStart 使用轻量口径且不写任务产物，锁超时不写状态。
- 新增只读 `spec-loop verify [--json]`，复用 `gate.evaluate`：pass 0、fail 1、未激活/非 owner 2；不写 `gate.json`、不改 revision；加入 `handlers.CLI_COMMANDS`。
- `source=compact` 用 `claude -p --continue "/compact"` 实测真实 payload（带 `prompt_id`、`model`），加入脱敏 fixture；处理路径与 startup 一致且不改变 owner。
- resume 边界测试收尾：同 owner 损坏 JSON 断言 mode 字节与产物快照不变；跨 owner 未 `--force` 且 JSON 损坏固定报 corrupt 优先并写入文档；并发 claim 线程在锁释放后 join 并断言已结束；产物快照包含 ownership.json 与 fingerprints.json。
- SessionStart 树任务下一步按节点状态优先（租约/重试/阻塞/pending/running/failed/blocked），全部 done 后才是 audit/语义审计；损坏 tree.json 报 `tree=error` 不建议覆盖式 init；畸形但可解析状态不使摘要崩溃。

## 已处理（M3a）

- 新增 `evidence record --kind check --outcome pass|fail|unknown --summary TEXT`：绑定当前 `diff_sha256`/`git_head` 追加 check 证据；空 summary、未激活、契约未确认、非法参数拒绝且不写 evidence。
- `static`/`manual` gate 与 report 都只认最新一条 check 证据：必须是当前指纹下 `pass` 且说明非空；后续 `fail`/`unknown` 覆盖更早 pass，旧指纹/空说明不通过。
- 新增 `review reset --yes --reason TEXT`：仅允许当前契约 `escalated`/`failed`，每契约最多 1 次；记录 actor/time/reason/previous_status/previous_round/previous_context_round，归零 round/context_round，旧 `review-text.md` 先备份后删除（写入失败恢复），清除旧文本指针，状态置 `reset`，必须重新 `bundle build` 才能 `review record`；reset 历史跨 bundle 保留；bundle 含递增 `review generation`，reset 后旧审查文本复用会因 sha 不匹配被拒；SessionStart 对 reset（含树任务）优先提示重建 bundle。
- `escalated` 始终阻断 `bundle build`，且 reset 要求当前契约哈希；升级后改契约的恢复路径是 `arm --takeover` 新建任务；合法 reset 后再改契约可直接重建新 pending。
- 同步 contract/review-bundle/hook-protocol 参考、README、methodology、CHANGELOG 与提示词测试。

## 已处理（M3b）

- worker ownership 以 `node:<id>` 为 key，同节点重试继承；`main` 保持独立；reclaim 清理 `node:<id>` 与旧 agent key，保留 `main`。
- 主会话 shell 可静态识别写入在 `PostToolUse` 成功事件入队并记录到 `main` ownership：Bash 剥离 heredoc（含 `<<-`/`<<\EOF`）、注释、反引号、`$(...)`，`<<<` here-string 与 PowerShell 不作 heredoc；引号感知（单引号内不转义）与 fd/`>&file` 重定向（`2>& 1` 识别），`tee`/`cp`/`mv`（含 `-t`、目录目标 basename 展开、已有目录按项目根/盘符绝对路径判定、目录 `cp -r`/`mv` 递归展开）、`sed -i`（组合短选项/`--in-place`/`-e`/`-f`/`--expression`/紧贴参数），项目内通配符按根目录展开并避免二次拼接 cwd，跨段 `cd`（`..` 回根、未知 cwd 不从相对 `cd` 恢复）与括号子 shell 恢复，`~` 跳过，命令替换后紧邻 `#` 不作注释，PowerShell 反斜杠归一化；`PostToolUseFailure` 不记录；任意脚本/未知命令写入不追踪。ownership-only 队列事件在 freeze 用完整命令预计算路径（展示 command 截断 8 KiB）、不保留 `tool_response`、跳过全量指纹。`tree.claim` 自动回收只清理旧 agent key，保留所有待重试节点的 `node:<id>` ownership；显式 reclaim 清理 `node:<id>` 与旧 agent key。
- `PostToolUse` 编辑与可识别 shell 写入检测其他 actor ownership：不阻断，记录 `ownership_conflicts.json`（按 path/owners/actor/command 去重、保留最近 200 条、损坏备份 `.corrupt.<ts>` 并纳归档、写入失败恢复并按调用方 env 写错误日志；ownership 损坏时记 `<invalid>` 冲突），`status` 披露计数与路径、`report` 披露路径与 actor/owner；shell 冲突记录实际命令（截断 400 字符）；report 容忍非列表 owners。
- `ownership.json` 损坏、非对象或 owner 值非列表时对 worker fail-closed 并给出 ownership 错误提示；`main` 不受影响。
- `merge_audit` 写入 `agent_id` 与 `AUDIT_BINDING` 冻结的 `contract_hash`；绑定缺少 `contract_hash`（含锁超时无绑定）或审计期间契约变化直接标 stale/FAIL；树 gate、report、status 新鲜度与 bundle 树摘要要求 `semantic.contract_hash` 等于当前契约哈希，缺失或不匹配失败/stale 并提示重跑 tree-auditor；tree.status 将契约哈希不匹配计入 semantic_stale。
- 新增 `tests/test_perf_baseline.py` 与 `docs/performance-baseline.md`：覆盖 20 节点×8 路径 checks、接近 256/128/64 KiB bundle、400 项 changed-set 指纹；硬上限与 `MAX_NODES`/`maxTurns` 不变。

## 已处理（P1 边界小修）

- 隔离 test 与 check 证据类型：`gate._latest_test` 与 `report._latest` 只匹配 `kind=test`，`test_commands` 含 `manual` 时不会拿 `kind=check` 证据当作 test 证据；gate `tests` 检查移除已不可达的 `kind=` 分支。
- 失败编辑不写 ownership：`PostToolUseFailure` 的 Write/Edit 不写 edit 证据、不写 `ownership.json`/`ownership_conflicts.json`；`freeze` 对该事件标 `_spec_loop_skip_queue` 不入队；成功 `PostToolUse` 行为不变。
- ownership 非普通文件 fail-closed：`_ownership_read` 用 `lstat` 区分“不存在”与“存在但非普通文件/不可读”，目录与符号链接（含悬空）对 worker PreToolUse 返回 ownership 错误并拒绝写入，main 不受影响。
- `review reset` 可观测：备份删除失败按调用方 env 写 `errors.log`，`review.json` 写入失败且恢复旧 `review-text.md` 也失败时写错误日志并抛含备份名的 `ReviewError`；残留 `review-text.*.bak` 纳入 `state.archive_task` 归档。

## 已处理（P2 边界小修）

- shell 写入路径识别增加上限：`rules.SHELL_PATH_LIMIT = 200`，作用于去重后的总写入路径（`mv` 源与目标各计一条，故 `mv` 目录超过 100 文件即可能截断）；`cp -r`/`mv` 目录递归的 `source_dir_files` 按排序后的目录/文件名遍历，收集到第 201 个文件即停止遍历，`written_paths` 截断到上限并通过可选 `warnings` 出参报告；其他写入路径（重定向/glob/sed）同样受上限约束。
- freeze 的 `_queue_safe` 仅在事件确实入队时按调用方 env 写 `errors.log`（`SHELL_PATHS_TRUNCATED`），直接排水路径 `_record_shell_ownership` 计算路径时同样记录；队列 `_spec_loop_shell_paths` 与 `ownership.json`/冲突只记录截断后的路径；测试命令同时命中写入时保留预计算路径，排水不再重算/重复写日志；超长预计算列表排水时也截断并写日志；未超限行为不变。

## 已处理（P2 minor 收尾）

- 测试命令同时命中主会话 shell 写入时，`_queue_safe` 的测试分支始终携带预计算 `_spec_loop_shell_paths`（含空列表），排水不再重算、不重复写 `SHELL_PATHS_TRUNCATED`。
- `_record_shell_ownership` 在无实际可记录路径时提前返回，不再为不可解析目标（如 `cp -r bigdir $DEST`）写截断日志；超长预计算列表截断日志保留。
- 文档明确 200 条上限为单事件上限，`ownership.json` 累计可随历史增长；测试改为断言排水后新增一条 test 证据（kind/command/outcome），新增测试命令+不可解析写入与直接处理不可解析截断目录用例。

## 已处理（P2 第6条 profile）

- 对真实 git 仓库（20/400 变更文件 × 4/16 KB）profile `fingerprint.code_fingerprint`：20 文件 0.097s（两次 git 子进程约 92%，哈希 0.004s），400 文件 0.188s（git 子进程 59%，哈希 40%）；数据与结论写入 `docs/performance-baseline.md`。
- 结论：暂不引入文件哈希缓存（常规仅省 0.004s，400 文件最多 0.076s，且 mtime/size 缓存有失效风险）；不合并 git 调用（`status --porcelain=v2 --branch` 可省约 0.043s/次，列为后续可选优化）；不提高上限。

## 待处理

### ownership / 性能剩余

- PreToolUse 的 ownership 读取仍是锁外检查，两个 worker 首次并发写同一路径时存在 TOCTOU 窗口；节点路径全树互斥是主保证，ownership 只作第二道防线。
- 任意脚本或未知 shell 命令的写入不追踪 ownership；需要时由主会话改用可识别命令或人工核对。
- 树 20 节点、diff 256 KiB、审查 2 轮等上限未提供分阶段或可配置路径。
