"""P1 只读 git：白名单内的命令才允许执行。"""

import os
import subprocess
from pathlib import Path

from .rules import classify_git

_UNSAFE = ("--output", "--ext-diff", "-c", "--config-env", "--git-dir", "--work-tree")


def _reject_unsafe(args):
    for arg in args:
        for opt in _UNSAFE:
            if arg == opt or arg.startswith(opt + "="):
                raise ValueError("unsafe git option: %r" % (arg,))


def run_readonly(args, cwd, timeout=15):
    args = list(args)
    if classify_git(args) != "read":
        raise ValueError("git subcommand is not read-only: %r" % (args,))
    _reject_unsafe(args)
    env = dict(os.environ)
    env.update({"GIT_OPTIONAL_LOCKS": "0", "GIT_PAGER": "cat", "GIT_TERMINAL_PROMPT": "0"})
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        env=env,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or proc.stdout.strip() or "git failed")
    return proc.stdout


def toplevel(start):
    return Path(run_readonly(["rev-parse", "--show-toplevel"], start).strip()).resolve()
