"""P2b2 路径范围：glob 匹配与保守重叠判断。

约定：
- 无通配符的路径既匹配自身，也匹配其子树（目录语义）。
- `*`/`?`/`[]` 只匹配单个路径段，不跨 `/`；`**` 跨任意段。
- 重叠判断宁可误报，也不漏报并行范围冲突。
"""

import fnmatch
import os

STATE_PREFIX = ".claude/state/spec-loop/"


def normalize(value):
    text = str(value or "").strip().replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    if text != "/":
        text = text.rstrip("/")
    return text


def _fold(value):
    normalized = normalize(value)
    # Windows 大小写不敏感；保留 `/`，避免 normcase 把分隔符改成 `\`。
    return normalized.lower() if os.name == "nt" else normalized


def has_glob(value):
    return any(ch in str(value) for ch in "*?[")


def _segments(value):
    return [part for part in value.split("/") if part]


def _match_segments(pattern, target):
    if not pattern:
        return not target
    head = pattern[0]
    if head == "**":
        if _match_segments(pattern[1:], target):
            return True
        return bool(target) and _match_segments(pattern, target[1:])
    if not target:
        return False
    if not fnmatch.fnmatchcase(target[0], head):
        return False
    return _match_segments(pattern[1:], target[1:])


def matches(pattern, path):
    pat = _fold(pattern)
    target = _fold(path)
    if not pat or not target:
        return False
    if not has_glob(pat):
        return target == pat or target.startswith(pat + "/")
    return _match_segments(_segments(pat), _segments(target))


def matches_any(patterns, path):
    return any(matches(pattern, path) for pattern in patterns or ())


def literal_prefix(pattern):
    """返回第一个通配段之前的字面前缀；用于保守重叠判断。"""
    parts = []
    for part in _segments(_fold(pattern)):
        if has_glob(part):
            break
        parts.append(part)
    return "/".join(parts)


def _prefix_related(left, right):
    if not left or not right:
        return True
    return left == right or left.startswith(right + "/") or right.startswith(left + "/")


def may_overlap(left, right):
    """两个 allowed_paths 模式是否可能相交；有疑问时返回 True。"""
    left_norm = _fold(left)
    right_norm = _fold(right)
    if not left_norm or not right_norm:
        return True
    left_glob = has_glob(left_norm)
    right_glob = has_glob(right_norm)
    if not left_glob and not right_glob:
        return (
            left_norm == right_norm
            or left_norm.startswith(right_norm + "/")
            or right_norm.startswith(left_norm + "/")
        )
    if not left_glob:
        if matches(right_norm, left_norm):
            return True
        return _prefix_related(left_norm, literal_prefix(right_norm))
    if not right_glob:
        if matches(left_norm, right_norm):
            return True
        return _prefix_related(literal_prefix(left_norm), right_norm)
    return _prefix_related(literal_prefix(left_norm), literal_prefix(right_norm))


def is_subset(pattern, container):
    """保守证明 pattern 匹配的路径都落在 container 内；有疑问返回 False。"""
    pat = _fold(pattern)
    con = _fold(container)
    if not pat or not con:
        return False
    if pat == con:
        return True
    if not has_glob(con):
        # container 是目录语义：pattern 必须位于其子树内。
        return pat.startswith(con + "/")
    prefix = literal_prefix(con)
    if con == prefix + "/**":
        # 只认最后一段递归的容器；其他 glob 容器保守拒绝。
        return pat == prefix or pat.startswith(prefix + "/")
    return False


def is_state_path(path):
    normalized = _fold(path).rstrip("/")
    prefix = _fold(STATE_PREFIX).rstrip("/")
    return normalized == prefix or normalized.startswith(prefix + "/")
