"""P2b1 代码指纹：git status -z 路径 + 文件 sha256 + HEAD。"""

import hashlib
import os
import stat
from pathlib import Path

from . import gitread

STATE_PREFIX = ".claude/state/spec-loop/"


def parse_status_z(text):
    """解析 `git status --porcelain=v1 -z`；重命名/复制保留旧路径。"""
    entries = []
    tokens = text.split("\0")
    i = 0
    while i < len(tokens):
        token = tokens[i]
        i += 1
        if not token or len(token) < 4:
            continue
        status = token[:2]
        path = token[3:]
        old = None
        if "R" in status or "C" in status:
            if i < len(tokens):
                old = tokens[i]
                i += 1
        entries.append({"status": status, "path": path, "old": old})
    return entries


def is_state_path(path):
    normalized = path.replace("\\", "/")
    return normalized == STATE_PREFIX.rstrip("/") or normalized.startswith(STATE_PREFIX)


def changed_entries(root):
    text = gitread.run_readonly(["status", "--porcelain=v1", "-z", "-uall"], root)
    return [entry for entry in parse_status_z(text) if not is_state_path(entry["path"])]


def file_sha256(root, rel):
    path = Path(root) / rel
    if path.is_symlink():
        try:
            return hashlib.sha256(os.readlink(path).encode("utf-8")).hexdigest()
        except OSError:
            return "<unreadable>"
    try:
        st = path.lstat()
    except OSError:
        return "<missing>"
    if stat.S_ISDIR(st.st_mode):
        return "<dir>"
    if not stat.S_ISREG(st.st_mode):
        return "<non-regular>"
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return "<unreadable>"


def code_fingerprint(root, entries=None):
    if entries is None:
        entries = changed_entries(root)
    files = {}
    for entry in entries:
        files[entry["path"]] = file_sha256(root, entry["path"])
        if entry.get("old"):
            files[entry["old"]] = "<renamed-from>"
    canonical = "\n".join("%s\0%s" % (path, files[path]) for path in sorted(files))
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return {
        "diff_sha256": digest,
        "git_head": gitread.head(root),
        "files": files,
        "entries": entries,
    }
