"""spec-loop P0 入口：Hook 分发器与 CLI 占位。

P0 只保证 Hook 入口 fail-open：任意 stdin 都输出一个 JSON 对象，异常也输出 {}。
P1/P2/P3 再接入 state、锁、队列、CLI 与门禁。
"""

import json
import sys


def _read_payload():
    """按 UTF-8 读取 stdin；空输入或非 JSON 都退回空对象。"""
    try:
        raw = sys.stdin.buffer.read().decode("utf-8", errors="replace")
        payload = json.loads(raw) if raw.strip() else {}
        return payload if isinstance(payload, dict) else {}
    except Exception:
        return {}


def _hook():
    """P0 Hook：不改变任何东西，只回一个空对象。"""
    _read_payload()
    sys.stdout.write(json.dumps({}, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return 0


def _cli(argv):
    sys.stdout.write("spec-loop P0 skeleton: CLI not implemented yet\n")
    sys.stdout.flush()
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        if argv and argv[0] == "cli":
            return _cli(argv[1:])
        return _hook()
    except Exception:
        if argv and argv[0] == "cli":
            sys.stderr.write("spec-loop: unexpected error\n")
            return 1
        sys.stdout.write("{}\n")
        sys.stdout.flush()
        return 0


if __name__ == "__main__":
    sys.exit(main())
