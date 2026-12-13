---
name: trusted-change
description: 代码改动的端到端可信流程：契约、红证据、范围内实现、独立审查与证据交付。用于新增功能、修复缺陷、重构、改配置等代码变更。
---

# trusted-change 可信改动

改前有契约，改中有边界，改后有独立审查与客观证据。执行者不自证清白；状态只由 `spec-loop` CLI 写入。

## CLI 入口

优先用 PATH 上的 `spec-loop`。找不到时用插件启动器：

```sh
if command -v spec-loop >/dev/null 2>&1; then SL=spec-loop
elif [ -n "${CLAUDE_PLUGIN_ROOT:-}" ] && [ -f "$CLAUDE_PLUGIN_ROOT/scripts/spec-loop" ]; then
  SL="sh $CLAUDE_PLUGIN_ROOT/scripts/spec-loop"
else
  export PYTHONUTF8=1
  cache_root="${CLAUDE_CONFIG_DIR:-$HOME/.claude}/plugins/cache/spec-loop/spec-loop"
  latest=$(ls -1d "$cache_root"/*/ 2>/dev/null | sort -V 2>/dev/null | tail -n 1)
  version_py='import re,sys; lines=sys.stdin.read().splitlines(); key=lambda s:[int(x) for x in re.findall(r"\d+", s.rstrip("/").rsplit("/",1)[-1])]; print(max(lines,key=key) if lines else "")'
  [ -n "$latest" ] || latest=$(ls -1d "$cache_root"/*/ 2>/dev/null | python -c "$version_py" 2>/dev/null)
  [ -n "$latest" ] || latest=$(ls -1d "$cache_root"/*/ 2>/dev/null | python3 -c "$version_py" 2>/dev/null)
  [ -n "$latest" ] || latest=$(ls -1d "$cache_root"/*/ 2>/dev/null | py -3 -c "$version_py" 2>/dev/null)
  [ -n "$latest" ] || latest=$(ls -1d "$cache_root"/*/ 2>/dev/null | sort | tail -n 1)
  if [ -n "$latest" ] && [ -f "${latest%/}/scripts/spec-loop" ]; then
    SL="sh ${latest%/}/scripts/spec-loop"
  else
    plugins="${CLAUDE_CONFIG_DIR:-$HOME/.claude}/plugins/installed_plugins.json"
    install_path=$(python -c 'import json,os,re,sys; p=sys.argv[1]; p=p[1].upper()+":"+p[2:] if os.name=="nt" and re.match(r"^/[A-Za-z]/",p) else p; print(json.load(open(p, encoding="utf-8"))["plugins"]["spec-loop@spec-loop"][0]["installPath"].replace("\\", "/"))' "$plugins" 2>/dev/null)
    if [ -z "$install_path" ]; then
      install_path=$(python3 -c 'import json,os,re,sys; p=sys.argv[1]; p=p[1].upper()+":"+p[2:] if os.name=="nt" and re.match(r"^/[A-Za-z]/",p) else p; print(json.load(open(p, encoding="utf-8"))["plugins"]["spec-loop@spec-loop"][0]["installPath"].replace("\\", "/"))' "$plugins" 2>/dev/null)
    fi
    if [ -z "$install_path" ]; then
      install_path=$(py -3 -c 'import json,os,re,sys; p=sys.argv[1]; p=p[1].upper()+":"+p[2:] if os.name=="nt" and re.match(r"^/[A-Za-z]/",p) else p; print(json.load(open(p, encoding="utf-8"))["plugins"]["spec-loop@spec-loop"][0]["installPath"].replace("\\", "/"))' "$plugins" 2>/dev/null)
    fi
    if [ -n "$install_path" ] && [ -f "$install_path/scripts/spec-loop" ]; then
      SL="sh $install_path/scripts/spec-loop"
    else
      echo "spec-loop CLI 不可达：停止任务，不要手写状态文件" >&2
      exit 1
    fi
  fi
fi
```

后续命令都通过 `$SL` 调用。变量不跨 Bash 调用保留：提交契约时，在同一次 Bash 调用里内联 `SL="sh <启动器>"`，再用 `$SL contract init --stdin-json <<'JSON'`。启动器路径含空格时，直接 `sh "<启动器>"` 调用，不要用未加引号的 `$SL`。不要手写状态文件；不要绕过 `contract_hash`、`bundle_sha256`、`diff_sha256`。

## 阶段 0：适用与风险分级

- 适用：新增功能、修复缺陷、重构、改配置、改接口/数据/状态。
- 不适用：纯问答、只读审查、方案评审；方案评审用 `/spec-loop:preflight`。
- 低风险：单文件、可逆、不碰公开契约/数据结构/状态机。仍要 `arm` 与最小契约，但可设 `review_required=false`，保留范围与一行验证证据。
- 中高风险：跨文件、改契约/数据/状态、不可逆。完整走阶段 1–4。
- 用户明确说“跳过确认”：可压缩契约确认，但范围声明、验证证据和交付结论至少各保留一行。

## 阶段 1：验收契约

1. `$SL arm --goal "<目标>"`；`arm` 建立基线、写需求陈述并启用 Hook。
2. 写契约草案，用 `$SL contract init --stdin-json`（推荐）或 `--file`。字段见 `reference/contract.md`：
   - `goal`
   - `acceptance[]`：2–5 条，每条 `{id, type: positive|negative|boundary, given, expect}`
   - `must_not_break[]`
   - `allowed_paths[]` / `forbidden_paths[]`
   - `test_commands[]`：单条简单命令，不含管道、`;`、`&&`、重定向
   - `test_files[]`、`test_files_may_change`
   - `red_required`、`verification_mode`、`review_required`
3. 把目标、验收、范围、测试命令呈现给用户；得到明确确认后执行 `$SL contract confirm --yes`。未确认前 Hook 会拒绝所有编辑。
4. 红先行：
   - 修缺陷：先运行现有失败用例，记录证据，再 `$SL contract set-red <evidence_id>`。
   - 新增功能：先写红测试并运行；若测试文件本身要新建，契约设 `red_required=false`，门禁不强制红证据顺序，但仍先跑红。
5. 基线不干净时 `arm --allow-dirty`，既有改动必须写进契约的基线说明。

## 阶段 2：实现

- 只改 `allowed_paths`；需要越界时暂停，说明原因与新增影响，等用户确认。范围膨胀只给两个选项：改契约，或由用户手动进树（`/spec-loop:task-tree`）；不要自行扩范围或自动建树。
- 改动前先读文件；小步编辑，保持可运行；不顺手重构、不顺手格式化、不删无关代码或注释。
- `test_files` 默认冻结；要改测试文件必须在契约里显式允许并写明原因。
- 既有测试失败时，先怀疑本次改动破坏契约，再排查环境。
- 同一测试连续失败两次且错误相同：停下汇报根因与下一步，不重复烧 token。

## 阶段 3：自检、审查包与独立审查

1. 按契约执行 `test_commands`，记录命令、退出码与关键输出；完整规则见 `reference/review-bundle.md`。
2. `$SL bundle build` 生成审查包；输出含 `bundle_sha256`。不要手工编辑审查包。
3. 用 `spec-loop:adversarial-reviewer` 启动独立审查，Task prompt 给 bundle 路径、bundle sha 与轮次；SubagentStart 也会注入这些信息。审查者必须回显 `REVIEWED_BUNDLE_SHA256`，否则 `review record` 会拒绝。
4. 审查者末行 `VERDICT: PASS|BLOCK`；问题行格式见 `reference/review-bundle.md`。缺上下文时先写 `NEED_CONTEXT`，再回显哈希，末行 `VERDICT: BLOCK`；这不算实质 BLOCK。
5. 落盘：
   - SubagentStop 自动记录时，用 `$SL status --json` 确认 `review.status`。
   - 未自动记录时，把审查者最后一条消息原文通过 `$SL review record --stdin` 或 `--file` 写入；不要改写、不要补写。
6. BLOCK：在范围内修复，重新跑测试、重建 bundle、复审。实质 BLOCK 最多 2 轮；第 3 轮升级给用户。
7. `NEED_CONTEXT`：用 `$SL bundle build --context <项目内相对路径>` 补一次上下文复审；第二次 `NEED_CONTEXT` 即 `escalated`，不再启动。
8. 审查代理不可用时立即停止并报告；不要改用主会话自审，也不要把缺失当 PASS。

## 阶段 4：门禁与交付

1. `$SL gate`；失败时 `$SL gate show` 查看全部检查项，修复后在当前指纹下重跑测试与 gate。
2. `$SL report build` 生成交付报告；四段格式见 `reference/delivery.md`：结论、验收对照表、Diff 审计、测试完整性与盲区。
3. 证据等级只用“实测”和“静态推理”；实测必须给命令、退出码与关键输出。证据不全就说明缺什么。
4. 不 commit、不 push；提交与推送由用户手动完成。

## 硬规则

- 契约未确认，不写实现。
- 状态只走 CLI；不要手写 JSON。
- 审查未 PASS，不宣称完成。
- 测试文件被改且契约未允许，立即停止。
- 不伪造哈希、不重放旧审查文本、不跳过失败用例。
- Hook 是 best-effort 守卫，不是沙箱；真正兜底是 Stop 门禁的指纹与范围审计。

## 参考

- 契约字段与命令：`reference/contract.md`
- 审查包、review record 与轮次：`reference/review-bundle.md`
- 交付报告与证据等级：`reference/delivery.md`
- 激活、Hook 矩阵、门禁与已知边界：`reference/hook-protocol.md`
