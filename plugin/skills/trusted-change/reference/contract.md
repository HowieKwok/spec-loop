# 契约参考

契约是本次改动的唯一权威说明：目标、验收、范围、测试与审查要求都写在这里。状态由 `spec-loop` CLI 原子写入，模型不要手写。

## 字段

| 字段 | 必填 | 说明 |
|---|---|---|
| `goal` | 是 | 一句话目标，写清要什么、不要什么 |
| `acceptance` | 是 | 2–5 条验收项；每条 `{id, type, given, expect}` |
| `must_not_break` | 否 | 既有行为、公开契约、兼容与性能约束 |
| `allowed_paths` | 是 | 项目内相对路径或 glob；不能为空，不能是项目根、`**`、状态目录或 `.git` |
| `forbidden_paths` | 否 | 即使命中 allowed 也拒绝的路径 |
| `test_commands` | 视模式 | 单条简单命令；含管道、`;`、`&&`、`||`、重定向、命令替换会被拒绝 |
| `test_files` | 否 | 冻结的测试文件；默认不允许改 |
| `test_files_may_change` | 否 | 为 true 时必须写 `test_files_reason` |
| `red_required` | 否 | 修缺陷设 true；新增功能可设 false |
| `verification_mode` | 否 | `test`（默认）、`static`、`manual` |
| `review_required` | 否 | 默认 true；低风险单文件任务可设 false |

## 验收项类型

- `positive`：给定输入，期望成功或产生目标行为。
- `negative`：给定非法或越界输入，期望拒绝或保持安全。
- `boundary`：空值、临界值、首次运行、升级路径等边界。

`given` 写前置条件，`expect` 写可观察结果；不要写“代码质量好”这类不可验证的表述。

## CLI

```sh
$SL arm --goal "目标" [--allow-dirty] [--takeover] [--session <id>]
$SL contract init --stdin-json <<'JSON'
{ "goal": "...", "acceptance": [...], "allowed_paths": ["src/**"], "test_commands": ["python -m unittest -q"] }
JSON
$SL contract confirm --yes
$SL contract show
$SL contract set-red <evidence_id>
```

`--stdin-json` 与 `--file` 二选一。`init` 只写草稿；`confirm --yes` 才确认并记录 `hash` 与测试文件基线。确认后契约字段不可直接改；需要改范围就重新 `init`/`confirm`，并在交付报告里说明。

## 路径规则

- 所有路径相对项目根，统一用 `/`。
- 无通配符的路径匹配自身与子树；`*` 不跨路径段，`**` 跨段。
- `allowed_paths` 限制写，不限制读；读可以超出范围。
- 测试文件默认冻结；`test_files_may_change=true` 必须写原因，交付时单独说明。

## 红证据

- 修缺陷：先复现失败，Hook 会把失败的测试命令写进 evidence；用 `contract set-red <id>` 绑定。
- 新增功能：先写红测试并运行；如果测试文件是本次新建，门禁的红证据顺序无法满足（红证据晚于首次编辑），契约设 `red_required=false`，但仍要保留红跑输出。
- `verification_mode=test`：交付时必须有当前指纹下的 pass 证据。
- `static|manual`：交付前用 `$SL evidence record --kind check --outcome pass|fail|unknown --summary "说明"` 记录当前指纹下的检查证据；summary 为空或只含空白会被拒绝。gate 只认最新一条 check 证据：必须是当前指纹下 `outcome=pass` 且说明非空；后续 `fail`/`unknown` 会覆盖更早的 pass，重新记录 pass 才恢复。不能拿“看过代码”冒充实测。

## 常见错误

- `allowed_paths may not be empty`：至少写一个具体目录或文件。
- `too broad`：不要写项目根、`**`、`*`。
- `must be a single simple command`：把管道、`;`、`&&` 拆掉后重试；非测试任务用 `verification_mode=static|manual` 时必须记录 check 证据，不能没有任何说明就宣称通过。
- `contract is not confirmed`：先 `contract confirm --yes`，否则 Hook 拒绝编辑。
- `contract hash` 不符：不要手改契约；重新 `init`/`confirm`。

## 低风险最小契约

单文件、可逆、不碰公开契约的改动可以压到最小，但仍要范围与一行证据：

```json
{
  "goal": "修正文档中的错误链接",
  "acceptance": [
    {"id": "A1", "type": "positive", "given": "打开 README", "expect": "链接指向存在的文件"},
    {"id": "A2", "type": "negative", "given": "链接目标不存在", "expect": "测试失败并指出路径"}
  ],
  "allowed_paths": ["README.md"],
  "test_commands": ["python -m unittest discover -s tests -q"],
  "red_required": false,
  "verification_mode": "test",
  "review_required": false
}
```

低风险仍要 `arm` 与 `contract confirm`；`review_required=false` 只是跳过审查包与独立审查，不跳过范围、测试与门禁。
