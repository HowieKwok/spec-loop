"""P1 只读 git：白名单内的命令才允许执行。"""

import os
import subprocess
from pathlib import Path

from .rules import classify_git

_UNSAFE = ("--output", "--ext-diff", "-c", "--config-env", "--git-dir", "--work-tree")


class GitError(RuntimeError):
    pass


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
    env.pop("GIT_EXTERNAL_DIFF", None)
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
        raise GitError(proc.stderr.strip() or proc.stdout.strip() or "git failed")
    return proc.stdout


def toplevel(start):
    return Path(run_readonly(["rev-parse", "--show-toplevel"], start).strip()).resolve()


def head(start):
    return run_readonly(["rev-parse", "HEAD"], start).strip()


def status_lines(start):
    """过滤 spec-loop 自己的状态目录后，返回 git status 的原始行。"""
    text = run_readonly(["status", "--porcelain=v1", "-uall"], start)
    return [
        line
        for line in text.splitlines()
        if line.strip() and ".claude/state/spec-loop/" not in line
    ]


def is_clean(start):
    return not status_lines(start)
