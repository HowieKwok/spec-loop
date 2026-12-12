"""P0 探针 Hook：记录 payload、mode 与实际输出，然后按 PROBE_MODE 返回形状。

只用于 P0 实测，不随插件发布。任何异常都吞掉，保证不阻断会话。
"""

import json
import os
import sys
import time


def _event(argv):
    if "--event" in argv:
        i = argv.index("--event")
        if i + 1 < len(argv):
            return argv[i + 1]
    return ""


def _deny():
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": "probe deny",
        }
    }


def _output(event, mode, tool):
    if mode == "deny" and event == "PreToolUse":
        return _deny()
    if mode == "denywrite" and event == "PreToolUse" and tool in ("Write", "Edit"):
        return _deny()
    if mode == "stopblock" and event == "Stop":
        return {"decision": "block", "reason": "probe stop block"}
    if mode == "substopblock" and event == "SubagentStop":
        return {"decision": "block", "reason": "probe subagent stop block"}
    if mode == "context" and event == "SessionStart":
        return {
            "hookSpecificOutput": {
                "hookEventName": "SessionStart",
                "additionalContext": "PROBE-CODEWORD-42",
            }
        }
    if mode == "context" and event == "SubagentStart":
        return {
            "hookSpecificOutput": {
                "hookEventName": "SubagentStart",
                "additionalContext": "SUBAGENT-CODEWORD-7",
            }
        }
    return {}


def main():
    event = _event(sys.argv[1:])
    mode = os.environ.get("PROBE_MODE", "")
    payload = {}
    try:
        raw = sys.stdin.buffer.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw) if raw.strip() else {}
        except Exception:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        out = _output(event, mode, payload.get("tool_name", ""))
    except Exception:
        out = {}

    entry = {
        "ts": time.time(),
        "pid": os.getpid(),
        "argv": sys.argv[1:],
        "mode": mode,
        "out": out,
        "env": {
            k: os.environ.get(k)
            for k in ("CLAUDE_CODE_SESSION_ID", "CLAUDE_PROJECT_DIR", "CLAUDE_PLUGIN_ROOT")
        },
        "payload": payload,
    }
    try:
        log = os.environ.get("PROBE_LOG")
        if log:
            with open(log, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        pass

    sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
