"""P2b1 证据：读取、摘要、bundle 文本。"""

from . import state

FAIL_LIMIT = 8 * 1024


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


def bundle_text(root, fail_limit=FAIL_LIMIT):
    lines = []
    for item in state.read_evidence(root):
        lines.append(
            "- %s | %s | %s | %s | %s | exit=%s"
            % (
                item.get("id", "?"),
                item.get("kind", "?"),
                item.get("test_id", "-"),
                item.get("command", "-"),
                item.get("outcome", "unknown"),
                item.get("exit_code"),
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
