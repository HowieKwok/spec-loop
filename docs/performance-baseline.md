# 性能基准

日期：2026-12-15。环境：Windows 11 Pro，Python 3.11.9，本地磁盘。
命令：

```bash
python -m unittest discover -s tests -p "test_perf_baseline.py" -q
```

| 场景 | 实测耗时 | 测试阈值 | 说明 |
|---|---|---|---|
| 20 节点 × 8 路径 `tree.checks` | ~0.018s | < 2.0s | 160 条节点路径，覆盖全树互斥、路径子集与覆盖检查 |
| 接近硬上限的 bundle（diff ~250 KiB、未跟踪 ~120 KiB、上下文 ~60 KiB；上限 256/128/64 KiB） | ~0.017s | < 5.0s | 保留 diff/未跟踪/上下文哨兵内容，无静默截断；超过硬上限仍拒绝 |
| 400 项 changed-set 指纹（连续两次） | ~0.308s | < 3.0s | 两次 `diff_sha256` 一致，覆盖全量文件哈希与排序序列化 |

固定上限保持不变：`MAX_NODES=20`、`MAX_DEPTH=3`、`MAX_CHILDREN=8`、`bundle` 默认 128/64/32 KiB 与硬上限 256/128/64 KiB、审查 2 轮、每次契约 `review reset` 1 次、reviewer `maxTurns=40`。

这些阈值用于捕获数量级退化，不是严格的性能承诺；在完成更完整的测量前不提高上限，也不提供分阶段/可配置路径。

## 全量变更指纹 profile（真实 git 仓库）

既有 400 项基准 mock 了 `head` 并直接传入 `entries`，只覆盖 sha256 路径。以下为真实 git 仓库（`git init` + 已跟踪文件全部修改）下 `fingerprint.code_fingerprint` 的实测分解，多次运行取最小耗时；环境同上（Windows 11 Pro，Python 3.11.9，本地磁盘）。

| 场景 | `git status` | `rev-parse HEAD` | 文件 sha256 | 全量 `code_fingerprint` |
|---|---|---|---|---|
| 20 文件 × 4 KB | 0.046s | 0.043s | 0.004s | 0.097s |
| 400 文件 × 4 KB | 0.067s | 0.043s | 0.076s | 0.188s |
| 400 文件 × 16 KB | 0.117s | 0.042s | 0.082s | 0.234s |

- 常规规模（20 文件）固定开销是两次 git 子进程（约 0.089s，占 92%），哈希仅 0.004s。
- 400 文件时两次 git 子进程约 0.110s（59%），sha256 约 0.076s（40%）；单文件从 4 KB 增至 16 KB，哈希仅多约 0.005s。
- 补测 `git status --porcelain=v2 --branch -z -uall` 单次调用同时返回完整 `# branch.oid` 与变更项，耗时与 v1 相同（20 文件 0.045s，400 文件 0.068s）；合并 HEAD 查询可省约 0.043s/次（20 文件约 -45%，400 文件约 -23%）。
- 每次编辑的 `PostToolUse` freeze 调用一次全量指纹，队列排水与 gate/report 使用冻结值或各自单次调用；0.1–0.23s 远低于 `PostToolUse` 20s / `Stop` 40s 的 hook timeout。

### 结论（P2 第 6 条）

- 暂不引入文件哈希缓存：常规任务的哈希开销仅 0.004s；400 文件时最多省约 0.076s，且按 mtime/size 缓存存在同尺寸同时间戳修改失效的正确性风险，收益不足以抵消复杂度。
- 暂不合并 git 调用：`status --porcelain=v2 --branch` 可省约 0.043s/次，列为后续可选优化；当前不改 `changed_entries` 解析与测试。
- 不提高任何硬上限；既有基准阈值保持不变。
