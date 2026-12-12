"""spec-loop 入口：Hook 分发器与 CLI 占位。

P1 接运行时；CLI 命令仍在 P2。
"""

import sys


def _fail_open():
    """导入/运行时崩溃时也写一条 errors.log，再回 {}。只用标准库。"""
    try:
        sys.stdin.buffer.read()
    except Exception:
        pass
    try:
        import os
        import time
        import traceback

        root = os.environ.get("SPEC_LOOP_HOME") or os.path.join(
            os.path.expanduser("~"), ".claude", "spec-loop"
        )
        os.makedirs(root, exist_ok=True)
        try:
            os.chmod(root, 0o700)
        except OSError:
            pass
        log = os.path.join(root, "errors.log")
        with open(log, "a", encoding="utf-8") as fh:
            fh.write("--- %s pid=%s\n" % (time.strftime("%Y-%m-%dT%H:%M:%S"), os.getpid()))
            fh.write(traceback.format_exc())
        try:
            os.chmod(log, 0o600)
        except OSError:
            pass
    except Exception:
        pass
    try:
        sys.stdout.write("{}\n")
        sys.stdout.flush()
    except Exception:
        pass
    return 0


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "cli":
        sys.stdout.write("spec-loop P1: CLI not implemented yet\n")
        sys.stdout.flush()
        return 0
    try:
        from spec_loop.runtime import main as runtime_main
    except Exception:
        return _fail_open()
    try:
        return runtime_main(argv)
    except Exception:
        return _fail_open()


if __name__ == "__main__":
    sys.exit(main())
