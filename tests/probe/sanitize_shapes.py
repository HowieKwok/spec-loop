"""从 P0 探针日志提取 Hook 输出形状 fixtures。

用法：python tests/probe/sanitize_shapes.py <raw.jsonl> [...]
输出：tests/fixtures/shapes/<name>.json
"""

import json
import pathlib
import sys


def pick(entry):
    payload = entry.get("payload") or {}
    event = payload.get("hook_event_name", "")
    mode = entry.get("mode", "")
    out = entry.get("out") or {}
    if event == "SessionStart" and mode == "context":
        return "session_start_context"
    if event == "SubagentStart" and mode == "context":
        return "subagent_start_context"
    if event == "PreToolUse" and mode in ("deny", "denywrite"):
        decision = (out.get("hookSpecificOutput") or {}).get("permissionDecision")
        if decision == "deny":
            return "pre_tool_use_deny"
    if event == "Stop" and mode == "stopblock":
        return "stop_block"
    if event == "SubagentStop" and mode == "substopblock":
        return "subagent_stop_block"
    if out == {} and event in ("Stop", "PostToolUse", "SubagentStop"):
        return "plain_empty"
    return None


def main(paths):
    out_dir = pathlib.Path(__file__).resolve().parents[1] / "fixtures" / "shapes"
    out_dir.mkdir(parents=True, exist_ok=True)
    seen = set()
    for path in paths:
        for line in pathlib.Path(path).read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            entry = json.loads(line)
            name = pick(entry)
            if not name or name in seen:
                continue
            seen.add(name)
            (out_dir / f"{name}.json").write_text(
                json.dumps(entry.get("out") or {}, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            print(f"{name}.json <- {path}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("usage: sanitize_shapes.py <raw.jsonl> [...]", file=sys.stderr)
        raise SystemExit(2)
    raise SystemExit(main(sys.argv[1:]))
