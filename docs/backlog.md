# 已知债务

## task-tree

### 1. 绑定分支状态白名单硬编码

- 位置：`plugin/scripts/spec_loop/tree.py` 的 `first_pending` 绑定分支。
- 现状：`pending`/`done`/`blocked`/`failed` 白名单硬编码，与 `STATUSES` 重复定义。
- 风险：`STATUSES` 新增合法状态时，已绑定节点会被静默拒绝，且没有结构化原因。
- 建议：用 `STATUSES` 排除 `running`，保持单一事实源。

### 2. 绑定 pending 且有效边源未 done 的用例缺失

- 现状：已有“绑定 pending + 悬空边”和“绑定 pending + 依赖满足可认领”用例。
- 风险：`_dependencies_done` 对有效边但源节点未 done 的判断回归时无法发现。
- 建议：补源节点 pending、绑定节点 pending 时 `claim` 返回 `None` 的断言。

### 3. done 重试的依赖门禁测试盲区

- 现状：`done` 重试用例没有入边，“依赖仍须满足”的注释未被实际验证。
- 风险：done 节点在源未完成时被重新认领的回归无法发现。
- 建议：构造 done 节点且其入边源未 done，断言 `claim` 返回 `None`。

### 4. docs/methodology.md 过时描述

- 现状：仍称“确定性门禁可能只校验审计与节点证据的一致性”。
- 风险：与 gate 已重跑 checks、拦截非终态节点的实现不一致，可能误导维护者。
- 建议：更新该方法论文档对应段落与检查清单。
