"""P2b2 交付报告：按 gate 结果生成 report.md，不夸大。"""

import hashlib
import time
from pathlib import Path

from . import fingerprint, scope, state
from .labels import status_label


class ReportError(ValueError):
    pass


def _cell(value):
    return str(value if value is not None else "").replace("|", "\\|").replace("\n", " ").replace("\r", " ")


def _latest(items, command):
    """只匹配 test 证据，与 gate 一致，避免 check 证据冒充。"""
    found = None
    for item in items:
        if item.get("kind") == "test" and item.get("command") == command:
            found = item
    return found


def _tree_locations(tree):
    mapping = {}
    nodes = (tree or {}).get("nodes", [])
    if not isinstance(nodes, list):
        return mapping
    for node in nodes:
        if not isinstance(node, dict):
            continue
        covers = node.get("covers")
        paths = node.get("allowed_paths")
        if not isinstance(covers, list) or not isinstance(paths, list):
            continue
        for cover in covers:
            mapping.setdefault(cover, []).append(
                (node.get("id"), paths, node.get("status"))
            )
    return mapping


def _sha_json(value):
    return hashlib.sha256(state.canonical(value).encode("utf-8")).hexdigest()


def _bundle_sha(root):
    path = Path(state.state_dir(root)) / "review-bundle.md"
    if not path.is_file():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _range_text(path, allowed, forbidden):
    if fingerprint.is_state_path(path) or scope.is_state_path(path):
        return "状态目录（已排除）"
    if scope.matches_any(forbidden, path):
        return "forbidden"
    if scope.matches_any(allowed, path):
        return "allowed"
    return "越界"


def _test_evidence(contract_value, items):
    verification = contract_value.get("verification_mode", "test")
    if verification == "test":
        rows = []
        for command in contract_value.get("test_commands") or []:
            item = _latest(items, command)
            rows.append((command, item))
        return rows, []
    # 与 gate 一致：非测试模式只认最新一条 check 证据。
    checks = [item for item in items if item.get("kind") == "check"]
    return [], ([checks[-1]] if checks else [])


def _grade(gate_result, verification):
    if gate_result != "pass":
        return "未通过门禁"
    if verification == "test":
        return "实测（整体）"
    if verification == "static":
        return "静态检查（整体）"
    return "人工声明"


def _ownership_conflicts(root):
    raw = state.store(root).read(state.OWNERSHIP_CONFLICTS)
    if not isinstance(raw, list):
        return []
    return [item for item in raw if isinstance(item, dict)]


def build(root):
    contract_value = state.read_contract(root)
    if not contract_value:
        raise ReportError("contract.json not found")
    gate = state.read_json(root, state.GATE)
    if not gate:
        raise ReportError("gate.json not found; run spec-loop gate first")
    review_raw = state.read_json(root, state.REVIEW)
    review = review_raw or {}
    tree_value = state.read_json(root, state.TREE) or {}
    audit_value = state.read_json(root, state.AUDIT) or {}
    items = state.read_evidence(root)
    fp = fingerprint.code_fingerprint(root)
    contract_map = _tree_locations(tree_value)
    verification = contract_value.get("verification_mode", "test")
    test_rows, check_items = _test_evidence(contract_value, items)
    stale = []
    if gate.get("task_id") != contract_value.get("task_id"):
        stale.append("task_id")
    if gate.get("diff_sha256") != fp.get("diff_sha256"):
        stale.append("diff_sha256")
    if gate.get("git_head") != fp.get("git_head"):
        stale.append("git_head")
    if gate.get("contract_hash") != contract_value.get("hash"):
        stale.append("contract_hash")
    if gate.get("review_bundle_sha256") != _bundle_sha(root):
        stale.append("review_bundle_sha256")
    expected_review_sha = _sha_json(review_raw) if isinstance(review_raw, dict) else None
    if gate.get("review_sha256") != expected_review_sha:
        stale.append("review_sha256")
    if gate.get("tree_sha256") != (_sha_json(tree_value) if tree_value else None):
        stale.append("tree_sha256")
    if gate.get("audit_sha256") != (_sha_json(audit_value) if audit_value else None):
        stale.append("audit_sha256")
    if gate.get("kind") == "tree":
        semantic = (
            audit_value.get("semantic")
            if isinstance(audit_value.get("semantic"), dict)
            else {}
        )
        if not semantic:
            stale.append("semantic")
        elif semantic.get("contract_hash") != contract_value.get("hash"):
            stale.append("semantic contract_hash")
    if verification == "test":
        if any(
            not item or item.get("outcome") != "pass" for _, item in test_rows
        ):
            stale.append("latest test evidence")
    else:
        latest = check_items[0] if check_items else None
        if latest is None:
            stale.append("latest check evidence")
        elif latest.get("outcome") != "pass":
            stale.append("latest check outcome=%s" % latest.get("outcome"))
        elif latest.get("diff_sha256") != fp.get("diff_sha256"):
            stale.append("latest check fingerprint")
        elif not str(latest.get("output_summary") or "").strip():
            stale.append("latest check summary")
    gate_result = gate.get("result")
    if stale:
        gate_result = "fail"

    lines = ["# 交付报告\n", "\n## 结论\n\n"]
    lines.append("- 任务: `%s` (%s)\n" % (_cell(contract_value.get("task_id")), _cell(contract_value.get("goal"))))
    lines.append("- 门禁: **%s**\n" % _cell(gate_result))
    if stale:
        lines.append("- gate 已过期: %s\n" % _cell(", ".join(stale)))
    if contract_value.get("review_required"):
        review_text = review.get("status") if review else "缺失"
    else:
        review_text = "未要求"
    lines.append("- 审查: %s" % _cell(review_text))
    if review:
        lines.append(
            " (round=%s, context_round=%s, blockers=%s)"
            % (review.get("round"), review.get("context_round"), review.get("blockers"))
        )
    lines.append("\n- 代码指纹: `%s`\n" % _cell(fp.get("diff_sha256")))
    lines.append("- HEAD: `%s`\n" % _cell(fp.get("git_head")))
    if gate_result == "pass":
        lines.append("\n门禁通过，可按下方证据交付；逐项验收仍需人工对照。\n")
    else:
        reason = gate.get("reason") or "见 gate.json"
        if stale:
            reason = "gate 结果与当前代码/HEAD 不一致；请重跑 gate。%s" % reason
        lines.append("\n未通过门禁，不可交付。失败项：%s\n" % _cell(reason))

    lines.append("\n## 验收对照\n\n")
    lines.append("| ID | 验收标准 | 实现位置 | 证据 | 等级 |\n")
    lines.append("|---|---|---|---|---|\n")
    evidence_text = ""
    if verification == "test":
        parts = []
        for command, item in test_rows:
            if item:
                parts.append("%s: %s (%s)" % (item.get("id"), command, item.get("outcome")))
            else:
                parts.append("%s: 缺失" % command)
        evidence_text = "; ".join(parts) or "缺失"
    else:
        evidence_text = ", ".join(
            "%s (%s)" % (item.get("id"), item.get("outcome"))
            for item in check_items
        ) or "缺失"
    red_text = ""
    if contract_value.get("red_required"):
        red_id = contract_value.get("red_evidence_id")
        if isinstance(red_id, str) and red_id.strip():
            red_text = " 红: %s" % red_id
        else:
            red_text = " 红: 缺失"
    for item in contract_value.get("acceptance", []):
        if not isinstance(item, dict):
            continue
        locations = contract_map.get(item.get("id"))
        if locations:
            location_text = "; ".join(
                "节点 %s%s: %s"
                % (
                    node_id,
                    "" if status == "done" else "（计划范围）",
                    ", ".join(str(path) for path in paths),
                )
                for node_id, paths, status in locations
            )
        else:
            location_text = "未在契约中逐项声明"
        lines.append(
            "| %s | %s | %s | %s | %s |\n"
            % (
                _cell(item.get("id")),
                _cell("%s -> %s" % (item.get("given"), item.get("expect"))),
                _cell(location_text),
                _cell(evidence_text + red_text),
                _cell(_grade(gate_result, verification)),
            )
        )
    lines.append(
        "\n等级按 verification_mode 与门禁证据推断，不代表逐项验收已独立证明；`must_not_break` 仍需人工对照。\n"
    )

    lines.append("\n## Diff 审计\n\n")
    baseline = contract_value.get("baseline_head") or ""
    lines.append("- 基线 HEAD: `%s` -> 当前 `%s`\n" % (_cell(baseline), _cell(fp.get("git_head"))))
    allowed = contract_value.get("allowed_paths") or []
    forbidden = contract_value.get("forbidden_paths") or []
    entries = fp.get("entries") or []
    if not entries:
        lines.append("- 变更文件: 无\n")
    else:
        lines.append("| 路径 | 状态 | sha256 | 范围 |\n")
        lines.append("|---|---|---|---|\n")
        for entry in sorted(entries, key=lambda item: item.get("path") or ""):
            path = entry.get("path")
            old = entry.get("old")
            if path:
                lines.append(
                    "| %s | %s | %s | %s |\n"
                    % (
                        _cell(path),
                        _cell(status_label(entry.get("status"))),
                        _cell(str((fp.get("files") or {}).get(path, ""))[:12]),
                        _cell(_range_text(path, allowed, forbidden)),
                    )
                )
            if old:
                lines.append(
                    "| %s (rename from) | %s | - | %s |\n"
                    % (
                        _cell(old),
                        _cell(status_label(entry.get("status"))),
                        _cell(_range_text(old, allowed, forbidden)),
                    )
                )
    scope_check = next((item for item in gate.get("checks", []) if item.get("id") == "scope"), None)
    if scope_check:
        lines.append("\n- scope 检查: [%s] %s\n" % (_cell(scope_check.get("status")), _cell(scope_check.get("detail"))))

    lines.append("\n## 测试完整性与盲区\n\n")
    if verification == "test":
        lines.append("| 命令 | 最新证据 | 结果 | 指纹匹配 |\n")
        lines.append("|---|---|---|---|\n")
        for command, item in test_rows:
            if not item:
                lines.append("| %s | 缺失 | - | - |\n" % _cell(command))
                continue
            match = item.get("diff_sha256") == fp.get("diff_sha256")
            lines.append(
                "| %s | %s | %s | %s |\n"
                % (
                    _cell(command),
                    _cell(item.get("id")),
                    _cell(item.get("outcome")),
                    "是" if match else "否（旧指纹）",
                )
            )
    else:
        lines.append("- verification_mode=%s；证据: %s\n" % (_cell(verification), _cell(evidence_text)))
        if check_items:
            latest = check_items[0]
            match = latest.get("diff_sha256") == fp.get("diff_sha256")
            lines.append(
                "- 最新 check 指纹匹配: %s\n" % ("是" if match else "否（旧指纹）")
            )

    lines.append("\n- 审查状态: %s，blockers=%s\n" % (_cell(review.get("status")), _cell(review.get("blockers"))))
    if review.get("need_context"):
        lines.append("- 审查请求上下文: %s\n" % _cell(", ".join(review["need_context"])))
    if review.get("large_bundle"):
        lines.append("- 审查包超过默认预算，已放宽；需人工确认是否拆分。\n")
    if review and review.get("read_files") is None:
        lines.append("- reviewer 读取清单不可观测（read_files=null）。\n")
    if contract_value.get("red_required"):
        red_id = contract_value.get("red_evidence_id")
        red = None
        if isinstance(red_id, str) and red_id.strip():
            red = next((item for item in items if item.get("id") == red_id), None)
        lines.append(
            "- 红证据: %s\n"
            % ("存在且 outcome=fail" if red and red.get("outcome") == "fail" else "缺失或非 fail")
        )
    failed_checks = [item for item in gate.get("checks", []) if item.get("status") == "fail"]
    if failed_checks:
        lines.append("- 门禁失败项: %s\n" % _cell(", ".join(item.get("id") for item in failed_checks)))
    conflicts = _ownership_conflicts(root)
    if conflicts:
        parts = []
        for item in conflicts[:5]:
            owners = item.get("owners")
            if isinstance(owners, list):
                owners_text = ",".join(str(x) for x in owners)
            else:
                owners_text = str(owners or "?")
            parts.append(
                "%s owner=%s actor=%s"
                % (
                    item.get("path") or "?",
                    owners_text,
                    item.get("actor") or "?",
                )
            )
        detail = "; ".join(parts)
        if len(conflicts) > 5:
            detail += " (+%d)" % (len(conflicts) - 5)
        lines.append(
            "- ownership 冲突: %d 条（%s）；不阻断但需人工核对。\n"
            % (len(conflicts), _cell(detail))
        )
    if not contract_value.get("review_required"):
        lines.append("- 本轮未要求独立审查。\n")
    lines.append("- 未自动验证: `must_not_break` 逐项、审查者未覆盖的调用方与运行时行为。\n")

    text = "".join(lines)
    target = state.write_text(root, state.REPORT, text)
    return {
        "path": str(target),
        "gate_result": gate_result,
        "gate_stale": bool(stale),
        "review_status": review.get("status"),
        "ownership_conflicts": len(conflicts),
        "report_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        "generated_at": time.time(),
    }
