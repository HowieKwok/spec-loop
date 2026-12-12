"""P1 路径：git 根、项目根、状态目录、mode 路径、exclude 标记段。"""

import os
import time
from pathlib import Path

BEGIN = "# spec-loop:begin"
END = "# spec-loop:end"
EXCLUDE_RULE = "/.claude/state/spec-loop/"


def _gitdir_of_file(dot):
    try:
        line = dot.read_text(encoding="utf-8", errors="replace")[:4096].strip()
    except OSError:
        return None
    if not line.startswith("gitdir:"):
        return None
    value = line.split(":", 1)[1].strip()
    gitdir = Path(value)
    if not gitdir.is_absolute():
        gitdir = dot.parent / gitdir
    return gitdir


def find_git_root(start):
    """向上找最近的 git 工作树；找不到返回 None。"""
    cur = Path(start or os.getcwd()).resolve()
    if cur.is_file():
        cur = cur.parent
    while True:
        dot = cur / ".git"
        if dot.is_dir():
            if (dot / "HEAD").is_file():
                return cur
        elif dot.is_file():
            gitdir = _gitdir_of_file(dot)
            if gitdir is not None and gitdir.is_dir():
                return cur
        parent = cur.parent
        if parent == cur:
            return None
        cur = parent


def project_root(payload, env=None):
    env = os.environ if env is None else env
    start = env.get("CLAUDE_PROJECT_DIR") or (payload or {}).get("cwd") or os.getcwd()
    try:
        from .gitread import toplevel

        return toplevel(start)
    except Exception:
        return find_git_root(start)


def state_dir(root):
    return Path(root) / ".claude" / "state" / "spec-loop"


def mode_path(root):
    return state_dir(root) / "mode.json"


def exclude_path(root):
    """优先用 git 自己解析 info/exclude；失败时回退 gitdir/commondir。"""
    dot = Path(root) / ".git"
    if not dot.is_dir() and not dot.is_file():
        return None
    try:
        from .gitread import run_readonly

        out = run_readonly(["-C", str(root), "rev-parse", "--git-path", "info/exclude"], root)
        path = Path(out.strip())
        if not path.is_absolute():
            path = Path(root) / path
        return path
    except Exception:
        pass

    if dot.is_dir():
        gitdir = dot
    else:
        gitdir = _gitdir_of_file(dot)
    if gitdir is None:
        return None
    common = gitdir / "commondir"
    if common.is_file():
        try:
            value = common.read_text(encoding="utf-8").strip()
            if value:
                gitdir = (gitdir / value).resolve()
        except OSError:
            pass
    return gitdir / "info" / "exclude"


def _read_text(path):
    with open(path, encoding="utf-8", newline="") as fh:
        return fh.read()


def _write_atomic(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".%d.tmp" % os.getpid())
    with open(tmp, "w", encoding="utf-8", newline="") as fh:
        fh.write(text)
    for delay in (0.01, 0.02, 0.05, 0.1, 0.2):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(delay)
    os.replace(tmp, path)


def ensure_exclude(root):
    """幂等追加自己的标记段；已有用户内容不改。返回是否写入。"""
    path = exclude_path(root)
    if path is None:
        return False
    try:
        text = _read_text(path)
    except FileNotFoundError:
        text = ""
    begins = text.count(BEGIN)
    ends = text.count(END)
    if begins == 1 and ends == 1:
        return False
    if begins or ends:
        return False
    nl = "\r\n" if "\r\n" in text else "\n"
    if text and not text.endswith(("\n", "\r")):
        text += nl
    text += BEGIN + nl + EXCLUDE_RULE + nl + END + nl
    _write_atomic(path, text)
    return True


def remove_exclude(root):
    """只移除自己的标记段，保留用户行；畸形块不改。"""
    path = exclude_path(root)
    if path is None:
        return False
    try:
        text = _read_text(path)
    except FileNotFoundError:
        return False
    lines = text.splitlines(keepends=True)
    begins = [i for i, line in enumerate(lines) if line.strip() == BEGIN]
    ends = [i for i, line in enumerate(lines) if line.strip() == END]
    if len(begins) != 1 or len(ends) != 1 or begins[0] >= ends[0]:
        return False
    out = []
    skipping = False
    for line in lines:
        stripped = line.strip()
        if stripped == BEGIN:
            skipping = True
            continue
        if skipping:
            if stripped == END:
                skipping = False
            continue
        out.append(line)
    _write_atomic(path, "".join(out))
    return True
