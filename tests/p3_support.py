"""P3 handler 测试夹具。"""

import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugin" / "scripts"))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from p2b2_support import setup_task  # noqa: E402


def make_active(root, **kwargs):
    return setup_task(root, **kwargs)


def base_payload(root, event, session="s", **fields):
    payload = {
        "hook_event_name": event,
        "session_id": session,
        "cwd": str(root),
        "transcript_path": str(root / "transcript.jsonl"),
        "stop_hook_active": False,
    }
    payload.update(fields)
    return payload


def env(root):
    return {
        "CLAUDE_PROJECT_DIR": str(root),
        "SPEC_LOOP_HOME": str(root / "home"),
    }


def frozen(fp):
    return {
        "_spec_loop_frozen": {
            "diff_sha256": fp["diff_sha256"],
            "git_head": fp["git_head"],
        }
    }


def context_text(out):
    return (out.get("hookSpecificOutput") or {}).get("additionalContext", "")


def is_deny(out):
    special = out.get("hookSpecificOutput") or {}
    return special.get("permissionDecision") == "deny"


def deny_reason(out):
    return (out.get("hookSpecificOutput") or {}).get("permissionDecisionReason", "")


def is_block(out):
    return out.get("decision") == "block"
