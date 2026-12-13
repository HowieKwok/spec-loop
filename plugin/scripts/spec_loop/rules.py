"""P1 规则分类：git 只读白名单；其余子命令拒绝。"""

import re
import shlex

_TOKEN_RE = re.compile(r"[^\s\"'`;&|()$]+")
_GIT_NAMES = frozenset({"git", "git.exe"})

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


def _git_token(token):
    name = token.replace("\\", "/").rsplit("/", 1)[-1].lower()
    return name in _GIT_NAMES


_OPERATORS = frozenset({";", "&&", "||", "|", "&", "(", ")", "{", "}"})
_WRAPPERS = frozenset(
    {"sudo", "command", "exec", "env", "xargs", "nohup", "time", "bash", "sh", "cmd",
     "powershell", "pwsh", "zsh"}
)
_KEYWORDS = frozenset({"if", "then", "elif", "else", "while", "until", "do", "!"})
_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


def _shell_tokens(command):
    normalized = str(command or "").replace("\n", ";").replace("`", ";")
    normalized = re.sub(r"\$\(", ";", normalized)
    try:
        lexer = shlex.shlex(normalized, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        raw = list(lexer)
    except ValueError:
        raw = _TOKEN_RE.findall(normalized)
    tokens = []
    for token in raw:
        if token in _OPERATORS:
            tokens.append(token)
            continue
        parts = token.split()
        if parts:
            tokens.extend(parts)
    return tokens


def _git_subcommand(tokens, index):
    cursor = index + 1
    while cursor < len(tokens):
        value = tokens[cursor]
        if not value:
            cursor += 1
            continue
        if value in _GIT_OPTS_WITH_VALUE:
            cursor += 2
            continue
        if value.startswith(
            ("--git-dir=", "--work-tree=", "--namespace=", "--config-env=")
        ):
            cursor += 1
            continue
        if value.startswith("-"):
            cursor += 1
            continue
        return value
    return None


def classify_command(command):
    """把一条 shell 命令粗分为 read / write / other。只用于 git 命令守卫。"""
    tokens = _shell_tokens(command)
    boundaries = {0}
    for index, token in enumerate(tokens):
        if token in _OPERATORS or token in _KEYWORDS or token in _WRAPPERS:
            boundaries.add(index + 1)
        elif (
            token in ("-c", "/c")
            and index > 0
            and tokens[index - 1] in _WRAPPERS
        ):
            boundaries.add(index + 1)
        elif _ASSIGN_RE.match(token):
            boundaries.add(index + 1)
    if ">" in tokens or "<" in tokens:
        # 重定向目标可能夹在命令词前；保守地把所有 git token 当命令词。
        boundaries = set(range(len(tokens)))
    kinds = []
    for index, token in enumerate(tokens):
        if index not in boundaries or not _git_token(token):
            continue
        subcommand = _git_subcommand(tokens, index)
        kinds.append("read" if subcommand is None else classify_git([subcommand]))
    if "write" in kinds:
        return "write"
    if kinds and all(kind == "read" for kind in kinds):
        return "read"
    return "other"
