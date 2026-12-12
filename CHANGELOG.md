# Changelog

## 0.1.0 — 2026-12-12

### Added

- P0 插件与市场骨架：`.claude-plugin/marketplace.json`、`plugin/.claude-plugin/plugin.json`。
- 手动命令占位：`/spec-loop:task-tree`、`/spec-loop:preflight`。
- 技能与代理占位：`trusted-change`、`adversarial-reviewer`、`tree-worker`、`tree-auditor`。
- 最小 fail-open Hook 入口：`spec-loop-hook`、`spec_loop_hook.py`。
- 结构测试与 `docs/verified-behaviour.md` 骨架。

### Not yet

- P1 运行时（锁、队列、errors.log、状态隔离）。
- P2 CLI（arm/contract/bundle/gate/tree/doctor）。
- P3 Hook 矩阵与 Stop 门禁。
- P4 trusted-change、P4b preflight、P5 task-tree。
