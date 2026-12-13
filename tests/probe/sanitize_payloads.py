"""从 P0 探针原始日志生成脱敏 payload fixtures。

用法：python tests/probe/sanitize_payloads.py <raw.jsonl> [...]
输出：tests/fixtures/payloads/<name>.json
"""

import json
import os
import pathlib
import sys


def redact(value, project_root, plugin_root):
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if key == "session_id":
                out[key] = "<SESSION>"
            elif key in ("agent_id", "agentId"):
                out[key] = "<AGENT_ID>"
            elif key == "tool_use_id":
                out[key] = "<TOOL_USE_ID>"
            elif key in ("transcript_path", "agent_transcript_path"):
                out[key] = "<TRANSCRIPT>"
            elif key == "prompt_id":
                out[key] = "<PROMPT_ID>"
            elif key == "cwd":
                out[key] = "<PROJECT>"
            else:
                out[key] = redact(item, project_root, plugin_root)
        return out
    if isinstance(value, list):
        return [redact(item, project_root, plugin_root) for item in value]
    if isinstance(value, str):
        if project_root:
            for variant in {project_root, project_root.replace("\\", "/")}:
                value = value.replace(variant, "<PROJECT>")
        if plugin_root:
            for variant in {plugin_root, plugin_root.replace("\\", "/")}:
                value = value.replace(variant, "<PLUGIN_ROOT>")
        home = os.path.expanduser("~")
        if home and home != "~":
            for variant in {home, home.replace("\\", "/")}:
                value = value.replace(variant, "<HOME>")
        return value
    return value


def prune(payload):
    """Agent 工具的响应含大量计费字段；fixture 只留 Hook 相关的形状。"""
    if payload.get("tool_name") == "Agent" and isinstance(payload.get("tool_response"), dict):
        response = payload["tool_response"]
        keep = ("status", "agentId", "agentType", "toolsUsed", "content")
        payload["tool_response"] = {k: response[k] for k in keep if k in response}
    return payload


def fixture_name(payload):
    event = payload.get("hook_event_name", "")
    tool = payload.get("tool_name", "")
    agent = "agent_" if payload.get("agent_id") else ""
    if event == "SessionStart":
        source = payload.get("source") or "startup"
        return "session_start" if source == "startup" else "session_start_" + source
    if event == "SubagentStart":
        return "subagent_start"
    if event == "SubagentStop":
        return "subagent_stop" if payload.get("stop_hook_active") is False else "subagent_stop_hook_active"
    if event == "Stop":
        return "stop" if payload.get("stop_hook_active") is False else "stop_hook_active"
    if event == "PreToolUse":
        return f"pre_tool_use_{agent}{tool.lower()}"
    if event == "PostToolUse":
        return f"post_tool_use_{agent}{tool.lower()}"
    if event == "PostToolUseFailure":
        return f"post_tool_use_failure_{tool.lower()}"
    return event.lower() or "unknown"


def main(paths):
    out_dir = pathlib.Path(__file__).resolve().parents[1] / "fixtures" / "payloads"
    out_dir.mkdir(parents=True, exist_ok=True)
    seen = set()
    for path in paths:
        for line in pathlib.Path(path).read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            entry = json.loads(line)
            payload = prune(entry.get("payload") or {})
            project_root = payload.get("cwd") or ""
            plugin_root = (entry.get("env") or {}).get("CLAUDE_PLUGIN_ROOT") or ""
            name = fixture_name(payload)
            if name in seen:
                continue
            seen.add(name)
            clean = redact(payload, project_root, plugin_root)
            (out_dir / f"{name}.json").write_text(
                json.dumps(clean, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            print(f"{name}.json <- {path}")
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("usage: sanitize_payloads.py <raw.jsonl> [...]", file=sys.stderr)
        raise SystemExit(2)
    raise SystemExit(main(sys.argv[1:]))
