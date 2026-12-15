"""P2b1 证据：读取、摘要、bundle 文本与 Hook 落盘。"""

import time
import uuid

from . import fingerprint, state
from .mode import is_active

FAIL_LIMIT = 8 * 1024
LOG_LIMIT = 512 * 1024
SUMMARY_LIMIT = 8 * 1024


def new_id(prefix="e"):
    return "%s-%s" % (prefix, uuid.uuid4().hex[:16])


def record(root, item):
    """追加一条证据；Hook 与 CLI 共用同一写盘路径。"""
    state.store(root).append(state.EVIDENCE, item)
    return item


def _precheck(root, session_id=None):
    mode = state.read_mode(root)
    if not is_active(
        mode,
        session_id or (mode or {}).get("session_id"),
        project_root=root,
    ):
        raise EvidenceError("spec-loop is not active in this project")
    contract = state.read_contract(root)
    if not contract or not contract.get("confirmed_at"):
        raise EvidenceError("contract is not confirmed")
    if contract.get("task_id") != (mode or {}).get("task_id"):
        raise EvidenceError("contract belongs to another task")
    return mode, contract


def record_check(root, kind, outcome, summary, session_id=None):
    """记录 static/manual 检查证据，绑定当前指纹。"""
    if kind != "check":
        raise EvidenceError("kind must be check")
    if outcome not in ("pass", "fail", "unknown"):
        raise EvidenceError("outcome must be pass, fail or unknown")
    text = str(summary or "").strip()
    if not text:
        raise EvidenceError("summary must be non-empty")
    _precheck(root, session_id)
    with state.store(root).locked("state", timeout=5.0) as got:
        if not got:
            raise EvidenceError("state is busy; retry")
        _precheck(root, session_id)
        try:
            fp = fingerprint.code_fingerprint(root)
        except Exception as exc:
            raise EvidenceError("cannot compute current fingerprint: %s" % exc)
        if not fp.get("diff_sha256"):
            raise EvidenceError("cannot compute current diff fingerprint")
        item = {
            "id": new_id("check"),
            "kind": "check",
            "test_id": "check",
            "command": "manual",
            "outcome": outcome,
            "exit_code": None,
            "diff_sha256": fp.get("diff_sha256"),
            "git_head": fp.get("git_head"),
            "output_summary": output_excerpt(text),
            "output_file": None,
            "agent_id": None,
            "node_id": None,
            "timestamp": time.time(),
        }
        record(root, item)
        return item


def _clip(data, limit):
    if len(data) <= limit:
        return data.decode("utf-8", errors="replace")
    marker = b"\n[truncated]\n"
    keep = max(0, limit - len(marker))
    text = data[:keep].decode("utf-8", errors="replace")
    while text and len(text.encode("utf-8")) > keep:
        text = text[:-1]
    return text + marker.decode("ascii")


def write_log(root, evidence_id, text):
    """完整输出保留头尾各 512 KiB，中间标省略字节数。"""
    data = str(text or "").encode("utf-8", errors="replace")
    if len(data) > 2 * LOG_LIMIT:
        head = data[:LOG_LIMIT].decode("utf-8", errors="replace")
        tail = data[-LOG_LIMIT:].decode("utf-8", errors="replace")
        body = "%s\n[omitted %d bytes]\n%s" % (head, len(data) - 2 * LOG_LIMIT, tail)
    else:
        body = data.decode("utf-8", errors="replace")
    target = state.state_dir(root) / "logs" / (evidence_id + ".log")
    state.write_text(root, "logs/%s.log" % evidence_id, body)
    return str(target)


def output_excerpt(text, limit=SUMMARY_LIMIT):
    return _clip(str(text or "").encode("utf-8", errors="replace"), limit)


class EvidenceError(ValueError):
    pass


def list_items(root, limit=None):
    items = state.read_evidence(root)
    if limit is None:
        return items
    if limit < 0:
        raise EvidenceError("limit must be >= 0")
    return items[-limit:] if limit else []


def summary(root):
    counts = {"pass": 0, "fail": 0, "unknown": 0}
    for item in state.read_evidence(root):
        outcome = item.get("outcome")
        if outcome in counts:
            counts[outcome] += 1
    return counts


def bundle_text(root, fail_limit=FAIL_LIMIT, current_fp=None):
    lines = []
    if current_fp:
        lines.append("current_diff_sha256: %s" % current_fp)
        lines.append("")
    for item in state.read_evidence(root):
        evidence_fp = str(item.get("diff_sha256") or "-")[:12]
        lines.append(
            "- %s | %s | %s | %s | %s | exit=%s | fp=%s"
            % (
                item.get("id", "?"),
                item.get("kind", "?"),
                item.get("test_id", "-"),
                item.get("command", "-"),
                item.get("outcome", "unknown"),
                item.get("exit_code"),
                evidence_fp,
            )
        )
        output = str(item.get("output_summary") or "").strip()
        if item.get("outcome") == "pass":
            if output:
                lines.append("  %s" % output.splitlines()[0][:500])
        elif output:
            if len(output.encode("utf-8")) > fail_limit:
                raise EvidenceError(
                    "failure output for %s exceeds %d bytes; use output_file or split the task"
                    % (item.get("id", "?"), fail_limit)
                )
            lines.append("  " + output.replace("\n", "\n  "))
        if item.get("output_file"):
            lines.append("  full log: %s" % item["output_file"])
    return "\n".join(lines) + ("\n" if lines else "")
