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
