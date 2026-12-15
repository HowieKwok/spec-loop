# 审查包与审查参考

审查包是独立审查者看到的全部材料。它只放事实与证据，不放执行者的推理、辩解或计划。

## 内容

1. 需求陈述（技能转写，保留关键原句）。
2. 契约全文。
3. 只读 `git diff HEAD`，覆盖已暂存与未暂存改动。
4. 变更文件清单（新增/修改/删除/重命名等可读标签），含未跟踪文件内容，全量不抽样。
5. 测试证据：命令、结果、摘要。
6. 树任务：bundle 拼入节点摘要、covers 覆盖与 audit 结果，reviewer 可直接核对节点终态；树摘要不占 diff/未跟踪/上下文预算。审计行分别列 `checks_tree_sha256`、`semantic_tree_sha256` 与 `current_sha256`，任一与当前树不符即 `stale=True`。
7. 可选的上下文附录，只放 reviewer 请求的未变更文件。

不包含：执行者推理、计划、未证实结论、状态文件、`.git` 内容。

## 预算

| 项 | 默认 | 硬上限 |
|---|---|---|
| diff | 128 KiB | 256 KiB |
| 未跟踪文件合计 | 64 KiB | 128 KiB |
| 上下文附录 | 32 KiB | 64 KiB |
| 失败输出 | 8 KiB/命令 | — |
| 通过输出 | 1 行/命令 | — |

超限时 `bundle build` 拒绝生成，并提示拆分任务或缩小范围；不静默截断，不分片审查。用户可显式放宽 `--max-diff`、`--max-untracked`、`--max-context`，但 `review.json` 会记 `large_bundle=true`，交付报告必须提示风险。

## 构建

```sh
$SL bundle build [--context <项目内相对路径>] [--max-diff <KiB>] [--max-untracked <KiB>] [--max-context <KiB>]
```

输出含 `bundle`、`bundle_sha256`、`diff_sha256`、`review`。`bundle build` 同时把 `review.json` 置为 pending，并写入轮次、bundle 哈希与 diff 哈希。包按路径与时间排序，保证同一状态得到同一哈希。

## 启动审查

- 用 `spec-loop:adversarial-reviewer`，Task prompt 给 bundle 路径、`bundle_sha256`、轮次。
- `SubagentStart` 会注入轮次、bundle 路径与 sha；两条路径都要能用。
- 审查者必须先读 bundle，再定向读改动文件、调用方、测试与不变量；不做全仓扫描。
- 审查者只读；不能写文件、不能跑 shell；完整日志只看 `output_file` 指向的失败段。

## 审查者输出

问题行：

```text
file:line | 场景 | 后果 | 修复建议 | blocker|major|minor
```

- `blocker`：会导致错误行为、数据损坏、安全或兼容问题；必须修。
- `major`：重要缺陷或设计债；不阻断，但进交付报告。
- `minor`：小问题；不阻断，但应记录。

缺上下文：

```text
NEED_CONTEXT: path1, path2
REVIEWED_BUNDLE_SHA256: <bundle_sha256>
VERDICT: BLOCK
```

- 只有确实缺上下文、且 Grep 后仍定位不到时才用。
- 仅 NEED_CONTEXT 时 `blockers=0`，记 `context_round`，不计实质 `round`。
- 有 blocker 时 NEED_CONTEXT 只作附注，仍按实质 BLOCK 计。

哈希与裁决：

```text
REVIEWED_BUNDLE_SHA256: <bundle_sha256>
VERDICT: PASS|BLOCK
```

- `REVIEWED_BUNDLE_SHA256` 必须恰好一行，且与 pending bundle 一致；否则 `review record` 拒绝。
- `VERDICT` 必须是最后一条非空行。
- `PASS` 不能与 blocker 或 NEED_CONTEXT 同时出现。
- 缺上下文、maxTurns 耗尽、项目外文件无法核验：BLOCK，不能猜 PASS。

## 落盘与轮次

- `SubagentStop` 匹配到 reviewer 时会自动解析并写 `review.json`。
- 未自动落盘时，主会话把审查者最后一条消息原文通过 `$SL review record --stdin` 或 `--file` 写入；不要改写。
- 实质 `round` 最多 2 轮；第一次 `NEED_CONTEXT` 可补一次上下文复审，第二次 `NEED_CONTEXT` 即 `escalated`，不再启动。
- 每次修复后重新跑测试、重建 bundle、重新审查；旧 bundle 的审查文本不能复用。
- 审查 `escalated` 或 `failed` 后，用户确认可重开一次：`$SL review reset --yes --reason "原因"`。仅当前契约、每个契约最多 1 次；记录 actor/time/reason/previous_status/previous_round/previous_context_round；reset 将 `round`、`context_round` 归零以重开完整审查预算，旧 `review-text.md` 先移到备份、写入成功后才删除（写入失败自动恢复；删除备份失败写 `errors.log` 且残留 `.bak` 随任务归档；恢复失败时抛含备份名的 `ReviewError` 并写错误日志），并清除旧文本指针、把 `status` 置为 `reset`；之后 `review record` 拒绝，必须重新 `$SL bundle build` 生成 round=1 的新 pending 审查。
- `escalated` 始终阻断 `bundle build`，reset 也要求 `review.contract_hash` 等于当前契约；升级后若改过契约，旧审查既不能 reset 也不能重建，需用 `$SL arm --takeover` 新建任务。合法 reset 之后再改契约可直接重建新 pending（reset 历史保留）。新 bundle 含递增的 `review generation` 内容，即使代码与指纹不变也会改变 `bundle_sha256`，旧审查文本无法复用。

## 审查负面清单

- 空值、边界、异常路径是否覆盖。
- 并发、状态机、重试、幂等、生命周期与关闭顺序。
- 静默吞错、错误被当成成功、失败路径没有证据。
- 硬编码、特判、复制粘贴的局部逻辑、隐藏耦合与设计债。
- 越界改动、无关重构、顺手格式化、测试篡改。
- 兼容性、安全、权限、性能与资源占用。
- 契约未覆盖但改动实际影响到的行为。

## 上下文附录

- `$SL bundle build --context <路径>` 只接受项目内相对路径。
- 拒绝绝对路径、`..`、状态目录与 `.git`。
- 附录标注路径与哈希，不计入 `diff_sha256`；它只补上下文，不改变审查对象。
- 附录合计默认 32 KiB，硬上限 64 KiB。
