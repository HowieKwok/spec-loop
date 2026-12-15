# Changelog

## Unreleased

### Added

- `docs/performance-baseline.md` 增加真实 git 仓库全量变更指纹 profile（20/400 文件、4/16 KB）：记录 git status、HEAD、sha256 哈希与全量耗时分解；结论为暂不做哈希缓存、不提高上限，合并 `git status --porcelain=v2 --branch` 列为后续可选优化。
- `trusted-change` 技能正文与四份 reference：契约、审查包、交付与 Hook 协议。
- `adversarial-reviewer` 只读审查契约：bundle 优先、`REVIEWED_BUNDLE_SHA256` 回显、`VERDICT` 与 `NEED_CONTEXT` 输出。
- `/spec-loop:preflight` 命令正文：手动触发、只评审方案、不写状态。
- 技能、代理与命令正文契约测试，锁住 frontmatter、关键段落与 README 无阶段编号。
- task-tree 命令与 tree-worker/tree-auditor 代理正文：树草案、初始化/审计、并行派发、`NODE_STATUS`/`AUDIT` 契约与整树交付规则。
- `spec-loop resume --force`：只切换 owner 会话，保留 contract/evidence/review/gate/tree/audit，不归档、不新建 task；树任务 resume 后自动回收过期节点。存在 live worker 时默认拒绝，需先停旧会话或显式 `--allow-live-workers`。
- `spec-loop verify [--json]`：只读复用 gate 判定，pass 退出 0、fail 退出 1、未激活或非 owner 退出 2；不写 `gate.json`、不改 revision；加入受控 CLI 白名单。
- SessionStart 活跃任务恢复摘要：kind/task、stage、gate/review、证据计数与唯一下一步；树任务含节点计数、blocked、lease_expired、attempts_exhausted、audit/semantic；`source=compact` 与 `startup` 一致且不改 owner。
- 新增 `session_start_compact.json` 脱敏 fixture 与 `docs/verified-behaviour.md` 的 compact 实测记录（`claude -p --continue "/compact"`，payload 带 `prompt_id`、`model`）。
- 新增 `spec-loop evidence record --kind check --outcome pass|fail|unknown --summary TEXT`：为 static/manual 记录绑定当前指纹的检查证据，空 summary/未激活/契约未确认/非法参数拒绝。
- 新增 `spec-loop review reset --yes --reason TEXT`：仅允许当前契约 escalated/failed 审查，每契约最多 1 次，记录 actor/time/reason/previous_status 并置 `reset`；reset 历史跨 bundle 保留，必须重建 bundle 才能再 `review record`。
- worker ownership 改为以 `node:<id>` 为 key（同节点重试继承，`main` 独立）；主会话 shell 可静态识别写入（重定向/`tee`/`cp`/`mv`/`sed -i`）记录到 `main`； reclaim 清理 node key 并保留 main。
- `PostToolUse` 对已被其他 actor 拥有的路径记录 `ownership_conflicts.json` 冲突（不阻断），`status`/`report` 披露；`ownership.json` 损坏或 owner 值非列表时对 worker fail-closed 并给出 ownership 提示。
- 树语义审计 `merge_audit` 写入 `AUDIT_BINDING` 冻结的 `contract_hash` 与 `agent_id`；绑定缺失 `contract_hash`（含锁超时无绑定）或审计期间契约变化直接标 stale/FAIL；gate 要求 `semantic.contract_hash` 匹配当前契约，缺失或不匹配失败并提示重跑 tree-auditor；report、status 新鲜度、bundle 树摘要与 tree.status `semantic_stale` 同步校验，旧树任务缓存 gate 不会误通过。
- 修复主会话 shell ownership 链路：`_queue_safe` 在 freeze 用完整命令预计算写入路径并随队列事件传递（展示 command 截断至 8 KiB，ownership-only 事件不保留 `tool_response`、跳过全量指纹）；`PostToolUse` 成功事件才记录 `main` ownership，冲突记录实际命令；解析器剥离 heredoc（含 `<<-`/`<<\EOF`）/注释/反引号/`$(...)`，区分 `<<<` here-string 与 PowerShell，单引号内不处理反斜杠转义，支持无空格、fd（含 `2>& 1`）与 `>&file` 重定向、`cp`/`mv -t`、目录目标 basename 展开与已有目录/盘符绝对目录判定、`sed` 组合短选项/`--in-place`/`-e`/`-f`/`--expression`、项目内通配符展开（不回拼 cwd）、`~` 跳过、跨段 `cd`（`..` 回根、未知 cwd 保持跳过）与括号子 shell 恢复、命令替换后紧邻 `#` 不作注释、PowerShell 反斜杠路径；`tree.claim` 自动回收只清理旧 agent key 并保留所有待重试节点的 `node:<id>` ownership（显式 reclaim 才清理）；带 root 时 `cp -r`/`mv` 目录源递归展开到文件；冲突记录按 path/owners/actor/command 去重/上限 200，损坏备份带时间戳并纳归档，写入失败恢复并按 env 写错误日志；ownership 损坏时主会话写入记 `<invalid>` 冲突不静默丢弃；bundle 树摘要对 semantic 缺失/非 dict 标 stale。
- 新增性能基准测试与 `docs/performance-baseline.md`：20 节点×8 路径、接近 256/128/64 KiB bundle、400 项 changed-set 指纹；硬上限保持不变。

### Fixed

- shell 路径截断边界收尾：测试命令同时命中主会话写入时始终传递预计算 `_spec_loop_shell_paths`（含空列表）避免排水重算/重复日志；直接处理目标不可解析的截断目录（如 `cp -r bigdir $DEST`）无实际路径时不写截断日志；明确 200 条为单事件上限（`ownership.json` 累计可增长）；补强测试证据新增断言与边界用例。
- 主会话 shell 写入路径识别的 `cp -r`/`mv` 目录递归增加去重后总写入路径 200 条上限（`SHELL_PATH_LIMIT`；`mv` 源与目标各计一条，目录超过 100 文件即可能截断）：目录/文件名排序后遍历，收集到第 201 个文件即停止；`written_paths` 截断到上限并报告截断；仅在事件确实入队/记录 ownership 时按调用方 env 写 `SHELL_PATHS_TRUNCATED` 错误日志；队列 `_spec_loop_shell_paths` 与 ownership/冲突只记录截断后的路径，超长预计算列表同样截断，测试命令同时命中写入时不重复写日志。
- gate/report 的 test 证据查找只匹配 `kind=test`，避免 `verification_mode=test` 且 `test_commands` 含 `manual` 时用 `kind=check` 证据冒充 test 证据。
- `PostToolUseFailure` 的 Write/Edit 不再写 edit 证据、ownership 或冲突，且不入队；成功 `PostToolUse` 编辑行为不变。
- `ownership.json` 存在但为目录或符号链接（含悬空）时对 worker PreToolUse fail-closed，不再误当作“无 ownership”放行；文件不存在仍视为无 ownership。
- `review reset` 备份删除失败与旧文本恢复失败按调用方 env 写 `errors.log`；恢复失败抛含备份名的 `ReviewError`；残留 `review-text.*.bak` 随任务归档。
- `trusted-change` CLI 回退链增加安装缓存与 `installed_plugins.json` 兜底；`CLAUDE_PLUGIN_ROOT` 不可用时不再直接停机。
- PreToolUse shell 守卫把 `contract init --stdin-json` heredoc 中的 `forbidden_paths` 字面量误判为命令文本；现只豁免主会话单条受控 CLI 调用，且只接受单引号定界符 `<<'JSON'`；启动器路径需落在项目、插件根、缓存或安装清单内；未加引号/双引号定界符、尾随拼接、重定向、注释或引号内伪 heredoc 仍拒绝。
- 修正 Hook 协议中 `source=clear` 与锁超时的歧义：clear 锁超时返回 `{}`、不改状态；锁超时活跃上下文仅适用于非 clear。
- Windows Git Bash 的 `HOME=/c/...` 与反斜杠 `installPath` 在技能回退与守卫信任集中归一化，避免合法 CLI heredoc 被 fail-closed 拒绝。
- 无 GNU `sort -V` 时按版本数字元组选择最新缓存，避免字典序把 `0.9.0` 排在 `0.10.0` 之后。
- `trusted-change` 回退链的 `installPath` 分支补 `py -3`，并在缓存探测前设置 `PYTHONUTF8=1`，覆盖只有 `py` 启动器与非 UTF-8 代码页的 Windows。
- `status --json` 新增 `stage`，表示 `contract`/`change`/`review`/`gate`/`report` 流程阶段；`phase` 仍只表示契约阶段。
- `stage` 的 gate 有效性校验 `task_id`、`contract_hash`、`diff_sha256`、`git_head` 与磁盘 `review-bundle.md` 哈希；工作树、HEAD 或审查包变化后旧 gate 不再显示为有效。
- `status --json` 的 `stage` 修正三处边界：重新 `contract init` 未确认时回到 `contract`；缺 `review_required` 键时与 gate/report 一样视为未要求审查；`review.json` 变化后即使 bundle 未变，也不再显示 `gate`/`report`。
- `tree.finish` 同步 `dispatch_queue` 终态与 `finished_at`；`tree close` 归档 `gate.json` 快照，避免 Stop Hook 覆盖后丢失整树门禁证据。
- 树任务 bundle 拼入节点摘要、covers 与 audit 结果；字段转义不可注入，并标记 audit 是否过期；auditor 对 pending/running 节点判 FAIL。
- `claim` 重新认领时清除 `finished_at` 与旧证据；`finish` 只绑定本次认领后的证据，且只更新绑定该 agent 或 `agent_id` 为空的队列条目；`close` 先复制全部快照再删除，任一复制失败保持原状态可重试。
- bundle 变更文件清单使用可读状态标签（新增/修改/删除/重命名等），未知状态保留原码。
- `PreToolUse` 增加 worker ownership 冲突检测：不得编辑其他执行者已拥有的路径，主会话不受限；按 owner 集合判断，无 `agent_id` 的 worker 不与 `main` 合并，ownership.json 损坏 fail-closed。
- 状态标签抽为公共 `labels.status_label`；report 的 Diff 审计复用同一标签，与 bundle 一致。
- `tree.claim` 按 edges 依赖就绪选择节点，源节点未全部 done 时不再认领下游；`tree status` 与 Hook 会列出被依赖阻塞的节点与阻塞源；损坏的边（含悬空/空串 `from`/`to`）按全树 fail-closed 处理并带结构化 `invalid` 标志，`tree status` 人类输出显示 blocked，Hook 区分损坏/升级/等待；审计无基线或树变化的原因前缀移到落盘消息开头。
- `tree close` 删除或状态切换失败时从归档副本恢复，恢复失败会抛错并提示手工恢复；audit 保留 `checks_tree_sha256`，无 binding 时以它为语义审计基线；`status`、gate 与 bundle 统一按 checks/semantic 哈希判断过期。
- `tree close` 在状态锁内重跑 gate，未通过即拒绝；树 gate 强制同树语义审计 PASS，缺失、FAIL 或 stale 均阻断。
- `tree.audit` 保留旧 semantic，树变化时标 stale 且不清除；`merge_audit` 结果按确定性 checks 与语义结果重算。
- 确定性 tree checks 强制每个节点 `covers` 非空、节点路径可证明 ⊆ 契约 `allowed_paths`、全树节点路径两两互斥（含父子、表亲与多根）。
- worker 写入必须绑定 running 节点，且路径同时在节点与契约范围内；未认领或无待派发节点时禁止编辑。
- `first_pending` 绑定分支改用 `STATUSES`，不再硬编码状态白名单。
- 审查包证据区增加 `current_diff_sha256` 与每条证据的 `fp=` 前缀，审查者可直接对照当前指纹。
- `review record` 把审查者原文写入 `review-text.md` 并记录 sha256；`arm --takeover` 随任务归档。
- SubagentStart 锁超时时 worker 不再收到可工作节点；上下文明确未认领、不要编辑、输出 blocked。
- `tree status` 的 semantic stale 同时比较当前树哈希；worker 绑定拒绝 bool/非有限 `claimed_at`。
- `merge_audit` 的 findings 去重；hook-protocol 与 methodology 补充 no-agent_id worker 与子集容器限制。
- 新增表亲路径重叠、锁超时 worker、审查原文、semantic stale 与 claimed_at 边界用例。
- `freeze` 在事件发生时记录 `_spec_loop_event_time` 与 `_spec_loop_node_id`；队列延迟排空不再改时间或重归属。
- `SubagentStop`/`Stop` 排空预算提高到 4s/6s，仍满足 hook timeout 不变式。
- 终态节点在 claim 窗口内的迟到 edit 证据幂等回绑到 `evidence_ids`；窗口外忽略。
- `tree.claim` 写 15 分钟租约；新增 `tree reclaim` 回收过期 running 节点并清除旧 agent 绑定与 ownership。
- `attempts` 上限为 3，超限节点标记 blocked/attempts exhausted；`tree status --json` 暴露 `lease_expired` 与 `attempts_exhausted`。
- SessionStart 跨会话提示改为 `resume --force` 续跑或 `arm --takeover` 新建；`arm --takeover` 仍归档并新建 task。
- 同 owner resume 也会 reclaim 过期树节点；resume 成功但 reclaim 失败时返回 1 并显式报告 `reclaim.error`。
- live worker 探测移入 resume 的 state 锁内，避免探测与 owner 切换之间的 claim 竞态。
- `kind=tree` 尚无 `tree.json` 时跳过 reclaim；reclaim 抛 OSError/其他异常时仍保留 `resumed=true` 与 `reclaim.error` 输出。
- 共享 `tree.live_workers` 判定；contract/tree JSON 损坏时 resume 抛 `ResumeError`；live 阻断只对 `kind=tree` 生效；同 owner no-op 也校验损坏 JSON。
- `Stop`/`SubagentStop`/`PostToolUse`/`PostToolUseFailure` 的 handler 前后两次排空共享同一总预算；`Stop` hook timeout 从 30s 上调到 40s，并把 handler 余量纳入不变式测试。
- 租约判定统一为 `tree.lease_deadline`：显式非法或非有限租约按已过期回收，缺失租约回退 entry 租约与 `claimed_at+LEASE_SECONDS`；worker PreToolUse 复用同一判定，消除 running 节点卡死。
- worker 无当前绑定时不再写 `ownership.json`；`tree reclaim` 对 attempts 达上限的节点直接标 `blocked`；队列目录不可读时写入 `DRAIN_BUDGET` 错误日志。
- 新增 NaN/Infinity/null 租约矩阵、显式非法租约不回退、旧 claimed_at worker 拒绝、reclaim attempts、ownership 与 DRAIN 日志回归用例。
- `status_summary` 支持 `scan_fingerprint=False`；新增 `test_command` 与 `fingerprint_checked` 字段，SessionStart 不再触发全量工作树指纹扫描。
- resume 损坏 JSON 错误优先级固定为 corrupt 优先于 owner/`--force`，文档与测试同步；同 owner 损坏用例断言 mode 字节与产物快照不变；并发 claim 线程在锁释放后 join 并断言已结束。
- SessionStart 树任务下一步先按节点状态（租约过期、重试耗尽、依赖阻塞、pending、running、failed、blocked）给出动作，等全部节点 done 后再检查 audit/semantic；损坏的 `tree.json` 输出 `tree=error`，不再建议覆盖式 `tree init`。
- `status_summary` 与 `tree.status` 对不可哈希或非字符串节点状态、`allowed_paths`/`test_commands` 显式 null 做容错；摘要异常时 SessionStart 降级为安全提示，不阻断会话。
- SessionStart 下一步对 `review=reset` 提示先 `bundle build` 再启动新审查；contract/review-bundle/hook-protocol 参考移除 static/manual 无证据入口的过时说明。
- 非测试模式 gate 与 report 改为只认最新一条 check 证据，后续 fail/unknown 不再被更早 pass 掩盖；重新记录 pass 才恢复。
- `escalated` 始终阻断 `bundle build`，且 reset 要求 `review.contract_hash` 匹配当前契约；改契约后旧审查不能 reset/重建，需 `arm --takeover` 新建任务。reset 记录 previous_round/previous_context_round 并归零轮次预算，旧 `review-text.md` 先备份、写入失败自动恢复；bundle 引入递增 `review generation`，reset 后旧审查文本不可复用。SessionStart 对 reset（含树任务）优先提示重建 bundle。

### Tests

- 锁定 Hook 协议总结句、矩阵行与 Stop 门禁句为整行正则。
- CLI 回退链新增可执行测试：缓存多版本、`CLAUDE_CONFIG_DIR` 缓存、`installed_plugins.json` 的 `installPath` 与缺键回落，并实际启动选中的启动器。
- 锁超时用例区分活跃上下文与接管提示，并断言 `revision`/`updated_at` 未变。
- 补齐 `forbidden_paths` 编辑与相对路径 shell 写入的负向用例。
- 新增 MSYS `HOME=/c/...`、反斜杠 `installPath` 与无 `sort -V` 的回归用例。
- 新增只有 `py -3` 启动器的清单回退用例，以及 `stage` 各阶段的展示用例。
- 新增工作树/HEAD 变化后 `stage` 退回 review 的回归用例，并覆盖指纹计算失败时的保守回退；既有 `stage` 用例补齐 gate 指纹与审查包字段。
- 补记上一任务：新增仅磁盘 `review-bundle.md` 变化时 `stage` 退回 review 的回归断言。
- 新增 task-tree 命令与 tree-worker/tree-auditor 代理正文契约测试。
- 补充 `dispatch_queue` 终态与 `tree close` gate 快照的回归断言。
- 新增树摘要转义/过期/坏字段、证据窗口、close 各复制失败点与 auditor 未完成节点断言的回归用例。
- 新增 bundle 状态标签与未知状态回退断言。
- 新增 report Diff 审计状态标签断言。
- 新增 worker ownership 冲突、自己路径、主会话优先、多 owner、无 agent_id、损坏状态与 PostToolUse 集成断言。
- 新增依赖就绪认领、阻塞源可见性、损坏边 fail-closed、status blocked 输出、仅 checks 单边过期与审计原因前缀断言；Hook 侧覆盖十种损坏边形态，CLI 锁定 waiting_for，多节点用例锁定全树阻塞。
- 新增 close 删除回滚与内容一致、依赖环/边缺失/多根重叠、merge_audit checks 保留与 legacy audit 回退断言。
- 新增 `stage` 回归用例：同草案重新 init 回到 `contract`、缺 `review_required` 键语义一致、`review.json` 变化后 gate 过期退回 `review`。
- 新增 M1 树信任闭环用例：close 拒绝无 gate、真实 gate + semantic PASS 后 close、semantic 保留/过期、空 covers、节点越出契约、父子/表亲路径互斥、worker 绑定/越界拒绝、绑定 pending/done 的依赖门禁。
- 新增 M2a 连续性用例：freeze 事件时间/节点归属、迟到证据回绑与窗口、租约/回收、活跃租约不抢、attempts 上限、CLI reclaim、排空预算。
- 新增 M2b resume 用例：跨 owner force 校验、同 owner no-op、ownerless 绑定、inactive 拒绝、产物字节不变、无 archive、过期树节点回收、CLI 退出码与 SessionStart 提示。
- 新增 M2c 用例：SessionStart change/tree 摘要、下一步映射、锁超时不写状态、compact 与 startup 一致且不改 owner、compact 真实 payload fixture；`verify` pass/fail/unarmed/非 owner、与 gate checks 一致、不写 `gate.json`/不改 revision、树缺审计失败。
- 新增 M3a 用例：`evidence record` 指纹绑定/空说明/非法参数/未激活拒绝、static/manual gate 接受矩阵与最新 check 优先、report 最新 check 过期判定；`review reset` 成功记录、缺 `--yes`/空 reason/非 escalated|failed/未确认拒绝/每契约上限、reset 后 `review record` 拒绝、新 bundle 保留历史、契约变更后仍需显式 reset、SessionStart reset 提示。
- 新增 M3b 用例：node ownership 继承与冲突、主会话 shell 可识别写入与未知命令边界（含 runtime 队列链路与失败事件）、无空格重定向/引号误报/`-t`/`--expression`、reclaim 清理、冲突文件损坏备份与 status/report 披露、损坏 ownership fail-closed；语义审计 contract_hash 写入、gate 缺失/不匹配拒绝、旧树 status/report stale；性能基准与硬上限不变。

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

### P3 Hook 矩阵

- `hooks.json` 注册 SessionStart、SubagentStart/Stop、PreToolUse、PostToolUse/Failure、Stop；命令统一走 `sh "${CLAUDE_PLUGIN_ROOT}/scripts/spec-loop-hook"`。
- `handlers.py`：SessionStart 绑定/提示/失活；SubagentStart reviewer/worker/auditor 注入；PreToolUse 编辑范围、状态/.git、冻结测试文件、契约确认、只读代理与 git 写命令拒绝；PostToolUse 记录 edit/test 证据、ownership 与头尾 512KiB 日志；SubagentStop 落盘 VERDICT/NODE_STATUS/AUDIT；Stop 在锁内跑 gate，失败阻断一次，第二次放行并标 `needs_user_decision`。
- runtime：SessionStart 其他会话提示、队列前冻结指纹、锁超时按事件降级。
- P3-0 探针：四种 Hook 命令形态、完整 agent_type matcher、resume source、NotebookEdit 字段；PowerShell 与 clear/compact 未验证。
- 生产插件真实 E2E：临时仓库 + 已启用插件，Write/Bash 证据、ownership、Stop gate pass、errors.log 为空。
- 250 个测试（2 个 POSIX 权限测试 + 1 个 FIFO 测试在 Windows 跳过）。

### Not yet

- P4 trusted-change、P4b preflight、P5 task-tree 完整流程。
