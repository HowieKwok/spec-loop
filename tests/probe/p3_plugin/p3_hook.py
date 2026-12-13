"""P3 探针 Hook：记录 payload、env、命令形态，始终返回 {}。"""

import json
import os
import sys
import time


def arg(name, default=""):
    if name in sys.argv:
        index = sys.argv.index(name)
        if index + 1 < len(sys.argv):
            return sys.argv[index + 1]
    return default


def main():
    form = arg("--form", "unknown")
    event = arg("--event", "unknown")
    raw = sys.stdin.buffer.read().decode("utf-8", errors="replace")
    try:
        payload = json.loads(raw) if raw.strip() else {}
    except Exception:
        payload = {}
    entry = {
        "ts": time.time(),
        "pid": os.getpid(),
        "form": form,
        "event": event,
        "argv": sys.argv[1:],
        "env": {
            key: os.environ.get(key)
            for key in (
                "CLAUDE_CODE_SESSION_ID",
                "CLAUDE_PROJECT_DIR",
                "CLAUDE_PLUGIN_ROOT",
            )
        },
        "payload": payload,
    }
    try:
        base = os.environ.get("PROBE_LOG", "")
        if base:
            with open(base + "." + form, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:
        pass
    sys.stdout.write("{}\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
