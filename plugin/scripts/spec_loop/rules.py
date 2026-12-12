"""P1 规则分类：git 只读白名单；其余子命令拒绝。"""

import shlex

GIT_READ = frozenset(
    {"status", "diff", "log", "show", "ls-files", "rev-parse", "blame", "grep"}
)
_GIT_OPTS_WITH_VALUE = frozenset(
    {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env"}
)


def classify_git(args):
    """返回 read / write；只有白名单子命令算 read。"""
    i = 0
    while i < len(args):
        arg = args[i]
        if arg in _GIT_OPTS_WITH_VALUE:
            i += 2
            continue
        if arg.startswith("--git-dir=") or arg.startswith("--work-tree=") or arg.startswith(
            "--config-env="
        ) or arg.startswith("--namespace="):
            i += 1
            continue
        if arg.startswith("-"):
            i += 1
            continue
        return "read" if arg in GIT_READ else "write"
    return "write"


def classify_command(command):
    """把一条 shell 命令粗分为 read / write / other。只用于 git 命令守卫。"""
    try:
        tokens = shlex.split(command, posix=True)
    except ValueError:
        return "write" if command.strip().startswith("git") else "other"
    if not tokens:
        return "other"
    if tokens[0] != "git":
        return "other"
    return classify_git(tokens[1:])
