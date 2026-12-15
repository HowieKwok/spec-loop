"""P1 规则分类：git 只读白名单；其余子命令拒绝。"""

import glob
import os
import posixpath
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
_DRIVE_RE = re.compile(r"^[A-Za-z]:")
# shell 写入路径识别上限：避免 cp -r/mv 大目录展开膨胀队列与 ownership。
SHELL_PATH_LIMIT = 200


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


def _strip_noncode(text, powershell=False):
    """剥离 heredoc 正文、shell 注释、反引号与 $(...) 内容。"""
    out = []
    heredocs = []
    i = 0
    n = len(text)
    quote = None
    last_subst_end = -1

    def escaped_next(ch, nxt):
        if ch != "\\" or powershell:
            return False
        if quote == "'":
            return False
        if quote == '"':
            return nxt in '"\\$`'
        return bool(nxt) and nxt in " \t\r\n;|&()<>$`\"'\\"

    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if quote:
            if escaped_next(ch, nxt):
                out.append(ch)
                out.append(nxt)
                i += 2
                continue
            out.append(ch)
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            out.append(ch)
            i += 1
            continue
        if ch == "\\" and not powershell:
            out.append(ch)
            if i + 1 < n:
                out.append(text[i + 1])
                i += 2
            else:
                i += 1
            continue
        if ch == "#" and i != last_subst_end and (
            not out or out[-1] in " \t\r\n;|&()<>"
        ):
            while i < n and text[i] != "\n":
                i += 1
            continue
        if ch == "`" and not powershell:
            i += 1
            while i < n:
                if text[i] == "`":
                    i += 1
                    break
                if text[i] == "\\" and i + 1 < n:
                    i += 2
                    continue
                i += 1
            out.append(" ")
            last_subst_end = i
            continue
        if ch == "$" and nxt == "(" and not powershell:
            depth = 1
            j = i + 2
            q = None
            while j < n and depth:
                c = text[j]
                if q:
                    if c == "\\" and q == '"' and j + 1 < n:
                        j += 2
                        continue
                    if c == q:
                        q = None
                    j += 1
                    continue
                if c in ("'", '"'):
                    q = c
                    j += 1
                    continue
                if c == "(":
                    depth += 1
                elif c == ")":
                    depth -= 1
                j += 1
            out.append(" ")
            last_subst_end = j
            i = j
            continue
        if ch == "<" and nxt == "<" and not powershell:
            if i + 2 < n and text[i + 2] == "<":
                # here-string：不作为 heredoc，交给词法器按输入重定向处理。
                out.append("<<<")
                i += 3
                continue
            j = i + 2
            strip_tabs = False
            if j < n and text[j] == "-":
                strip_tabs = True
                j += 1
            while j < n and text[j] in " \t":
                j += 1
            buf = []
            q = None
            while j < n:
                c = text[j]
                if q:
                    if c == q:
                        q = None
                        j += 1
                        continue
                    buf.append(c)
                    j += 1
                    continue
                if c in ("'", '"'):
                    q = c
                    j += 1
                    continue
                if c == "\\" and j + 1 < n:
                    buf.append(text[j + 1])
                    j += 2
                    continue
                if c in " \t\r\n;|&()<>":
                    break
                buf.append(c)
                j += 1
            if buf:
                heredocs.append(("".join(buf), strip_tabs))
            out.append(" ")
            i = j
            continue
        if ch == "\n":
            out.append("\n")
            i += 1
            for delim, strip_tabs in heredocs:
                while i < n:
                    end = text.find("\n", i)
                    if end == -1:
                        end = n
                    line = text[i:end].rstrip("\r")
                    i = end + 1 if end < n else n
                    probe = line.lstrip("\t") if strip_tabs else line
                    if probe == delim:
                        break
            heredocs = []
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _read_word(text, j, powershell=False):
    n = len(text)
    buf = []
    quote = None
    while j < n:
        c = text[j]
        if quote:
            if c == quote:
                quote = None
                j += 1
                continue
            if c == "\\" and quote == '"' and not powershell:
                nxt = text[j + 1] if j + 1 < n else ""
                if nxt in '"\\$`':
                    buf.append(nxt)
                    j += 2
                    continue
                buf.append(c)
                j += 1
                continue
            buf.append(c)
            j += 1
            continue
        if c in ("'", '"'):
            quote = c
            j += 1
            continue
        if c == "\\" and not powershell:
            nxt = text[j + 1] if j + 1 < n else ""
            if nxt and nxt in " \t\r\n;|&()<>$`\"'\\":
                buf.append(nxt)
                j += 2
                continue
            buf.append(c)
            j += 1
            continue
        if c in " \t\r\n;|&()<>":
            break
        buf.append(c)
        j += 1
    return "".join(buf), j


def _lex_segments(text, powershell=False):
    """按引号与反斜杠规则切分为命令段；重定向 token 单独标注。"""
    segments = []
    words = []
    buf = []
    quote = None
    i = 0
    n = len(text)

    def flush_word(end=None):
        if buf:
            words.append(("word", "".join(buf), i if end is None else end))
            buf.clear()

    def end_segment():
        flush_word()
        if words:
            segments.append(list(words))
            words.clear()

    while i < n:
        c = text[i]
        if quote:
            if c == quote:
                quote = None
                i += 1
                continue
            if c == "\\" and quote == '"' and not powershell:
                nxt = text[i + 1] if i + 1 < n else ""
                if nxt in '"\\$`':
                    buf.append(nxt)
                    i += 2
                    continue
                buf.append(c)
                i += 1
                continue
            buf.append(c)
            i += 1
            continue
        if c in ("'", '"'):
            quote = c
            i += 1
            continue
        if c == "\\" and not powershell:
            nxt = text[i + 1] if i + 1 < n else ""
            if nxt and nxt in " \t\r\n;|&()<>$`\"'\\":
                buf.append(nxt)
                i += 2
                continue
            buf.append(c)
            i += 1
            continue
        if c in " \t\r":
            flush_word(i)
            i += 1
            continue
        if c == "\n":
            end_segment()
            i += 1
            continue
        if c == "&" and i + 1 < n and text[i + 1] == ">":
            c = ">"
            i += 1
        if c == ">" or c == "<":
            if buf and "".join(buf).isdigit():
                buf.clear()
            elif (
                words
                and words[-1][0] == "word"
                and words[-1][2] == i
                and words[-1][1].isdigit()
            ):
                words.pop()
            flush_word(i)
            is_out = c == ">"
            j = i + 1
            if is_out:
                if j < n and text[j] in ">|":
                    j += 1
            else:
                if j < n and text[j] == "<":
                    j += 1
                if j < n and text[j] == "<":
                    j += 1
            while j < n and text[j] in " \t":
                j += 1
            if j < n and text[j] == "&":
                k = j + 1
                while k < n and text[k] in " \t":
                    k += 1
                if k < n and (text[k] == "-" or text[k].isdigit()):
                    j = k + 1
                    while j < n and text[j].isdigit():
                        j += 1
                    i = j
                    continue
                if is_out:
                    # >&file 同时重定向 stdout/stderr 到文件。
                    j = k
                else:
                    i = k
                    continue
            value, j = _read_word(text, j, powershell)
            if value:
                words.append(
                    ("redirect_out" if is_out else "redirect_in", value, j)
                )
            i = j
            continue
        if c in "()":
            end_segment()
            segments.append([("op", c, i)])
            i += 1
            continue
        if c in ";|&{}":
            end_segment()
            while i < n and text[i] in ";|&{}":
                i += 1
            continue
        buf.append(c)
        i += 1
    end_segment()
    return segments


def _cp_mv_args(rest):
    values = []
    target = None
    i = 0
    while i < len(rest):
        item = rest[i]
        if item in ("-t", "--target-directory") and i + 1 < len(rest):
            target = rest[i + 1]
            i += 2
            continue
        if item.startswith("--target-directory="):
            target = item.split("=", 1)[1]
            i += 1
            continue
        if item in ("-S", "--suffix") and i + 1 < len(rest):
            i += 2
            continue
        if item.startswith("-"):
            i += 1
            continue
        values.append(item)
        i += 1
    return values, target


def _basename(path):
    return str(path).replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]


def _join_target(directory, source):
    name = _basename(source)
    if not name:
        return None
    return str(directory).replace("\\", "/").rstrip("/") + "/" + name


def _sed_files(rest):
    in_place = False
    has_script_option = False
    skip_next = False
    nonopts = []
    for item in rest:
        if skip_next:
            skip_next = False
            continue
        if item == "--in-place" or item.startswith("--in-place="):
            in_place = True
            continue
        if item.startswith("--expression=") or item.startswith("--file="):
            has_script_option = True
            continue
        if item in ("-e", "--expression", "-f", "--file"):
            has_script_option = True
            skip_next = True
            continue
        if item.startswith("--"):
            continue
        if item.startswith("-") and len(item) > 1:
            cluster = item[1:]
            k = 0
            while k < len(cluster):
                flag = cluster[k]
                if flag == "i":
                    in_place = True
                    break
                if flag in ("e", "f"):
                    has_script_option = True
                    if k + 1 == len(cluster):
                        skip_next = True
                    break
                k += 1
            continue
        nonopts.append(item)
    if not in_place:
        return []
    return nonopts if has_script_option else nonopts[1:]


def written_paths(command, tool_name=None, root=None, limit=SHELL_PATH_LIMIT, warnings=None):
    """保守静态识别 shell 写入路径：重定向/tee/cp/mv/sed -i。

    结果超过 limit（默认 200）时截断，并向 warnings 追加截断说明。
    """
    powershell = str(tool_name or "").lower() == "powershell"
    text = _strip_noncode(str(command or ""), powershell)
    segments = _lex_segments(text, powershell)
    paths = []
    truncated = False
    cwd = ""
    cwd_stack = []

    def resolve(raw):
        raw = str(raw or "").strip()
        if not raw or "$" in raw or "`" in raw:
            return None
        raw = raw.replace("\\", "/")
        if raw.lower() in ("/dev/null", "nul"):
            return None
        if raw.startswith("~"):
            return None
        if raw.startswith("/") or _DRIVE_RE.match(raw):
            return raw
        if cwd is None:
            return None
        norm = posixpath.normpath(
            "/".join(item for item in (cwd, raw) if item)
        )
        if norm in (".", "..") or norm.startswith("../"):
            return None
        return norm

    def is_directory(raw):
        value = str(raw or "").strip()
        if not value or root is None:
            return False
        target = value.replace("\\", "/")
        if target.startswith("~"):
            return False
        if _DRIVE_RE.match(target) or target.startswith("/"):
            path = target
        else:
            base = cwd or ""
            path = "/".join(item for item in (str(root), base, target) if item)
        try:
            return os.path.isdir(path)
        except OSError:
            return False

    def source_dir_files(raw, max_files):
        """源为目录时返回 (相对路径列表, 是否截断)；文件或无法判断返回 None。"""
        if root is None:
            return None
        value = str(raw or "").strip()
        if not value or "$" in value or "`" in value or value.startswith("~"):
            return None
        target = value.replace("\\", "/")
        if target.startswith("/") or _DRIVE_RE.match(target):
            abs_path = target
        else:
            if cwd is None:
                return None
            abs_path = os.path.join(str(root), cwd, target)
        try:
            if not os.path.isdir(abs_path):
                return None
            files = []
            for dirpath, dirs, names in os.walk(abs_path):
                # 固定遍历顺序，保证截断子集在不同文件系统下一致。
                dirs.sort()
                names.sort()
                for name in names:
                    full = os.path.join(dirpath, name)
                    files.append(
                        os.path.relpath(full, abs_path).replace(os.sep, "/")
                    )
                    # 多收集一个文件即可判断超限，避免遍历整个大目录。
                    if max_files is not None and len(files) > max_files:
                        return sorted(files[:max_files]), True
            return sorted(files), False
        except OSError:
            return None

    def expand(raw):
        value = str(raw or "").strip()
        if not any(ch in value for ch in "*?["):
            return [value]
        if root is None:
            return []
        pattern = value.replace("\\", "/")
        if not (pattern.startswith("/") or _DRIVE_RE.match(pattern)):
            if cwd is None:
                return []
            pattern = os.path.join(str(root), cwd, pattern)
        try:
            matches = sorted(glob.glob(pattern, recursive=True))
        except OSError:
            return []
        out = []
        for match in matches:
            if os.path.isdir(match):
                continue
            try:
                rel = os.path.relpath(match, str(root)).replace(os.sep, "/")
            except ValueError:
                rel = match.replace("\\", "/")
            out.append(rel)
        return out

    def add(raw):
        nonlocal truncated
        raw_text = str(raw or "").strip()
        if any(ch in raw_text for ch in "*?["):
            for candidate in expand(raw):
                norm = posixpath.normpath(candidate.replace("\\", "/"))
                if norm in (".", "..") or norm.startswith("../"):
                    continue
                if norm.startswith("/") or _DRIVE_RE.match(norm):
                    norm = resolve(norm)
                    if not norm:
                        continue
                if norm in paths:
                    continue
                if limit is not None and len(paths) >= limit:
                    truncated = True
                    continue
                paths.append(norm)
            return
        value = resolve(raw_text)
        if value and value != "." and value not in paths:
            if limit is not None and len(paths) >= limit:
                truncated = True
                return
            paths.append(value)

    for words in segments:
        if len(words) == 1 and words[0][0] == "op":
            if words[0][1] == "(":
                cwd_stack.append(cwd)
            elif words[0][1] == ")" and cwd_stack:
                cwd = cwd_stack.pop()
            continue
        plain = []
        for kind, value, *_ in words:
            if kind == "word":
                plain.append(value)
            elif kind == "redirect_out":
                add(value)
        if not plain:
            continue
        while plain and (_ASSIGN_RE.match(plain[0]) or plain[0] in _WRAPPERS):
            plain = plain[1:]
        if not plain:
            continue
        name = _basename(plain[0]).lower()
        rest = plain[1:]
        if name in ("cd", "set-location", "sl"):
            arg = next((item for item in rest if not item.startswith("-")), "")
            if (
                cwd is None
                or not arg
                or arg in ("-", "~")
                or "$" in arg
                or "`" in arg
                or arg.startswith("/")
                or arg.startswith("\\")
                or _DRIVE_RE.match(arg)
            ):
                cwd = None
            else:
                base = cwd or ""
                norm = posixpath.normpath(
                    "/".join(
                        item for item in (base, arg.replace("\\", "/")) if item
                    )
                )
                if norm == ".":
                    cwd = ""
                elif norm == ".." or norm.startswith("../"):
                    cwd = None
                else:
                    cwd = norm
            continue
        if name == "tee":
            for item in rest:
                if not item.startswith("-"):
                    add(item)
        elif name in ("cp", "mv"):
            values, target = _cp_mv_args(rest)
            pairs = []
            if target is not None:
                for src in values:
                    pairs.append((src, target, True))
            elif len(values) >= 2:
                sources = values[:-1]
                dest = values[-1]
                dest_is_dir = (
                    dest.endswith("/")
                    or dest.endswith("\\")
                    or dest in (".", "..")
                    or len(sources) > 1
                    or is_directory(dest)
                )
                for src in sources:
                    pairs.append((src, dest, dest_is_dir))
            for src, dest, dest_is_dir in pairs:
                dir_result = source_dir_files(src, limit)
                if dir_result is not None:
                    dir_files, dir_truncated = dir_result
                    if dir_truncated:
                        truncated = True
                    mapping = (
                        _join_target(dest, src) if dest_is_dir else dest
                    )
                    for rel in dir_files:
                        if mapping:
                            add(mapping.rstrip("/") + "/" + rel)
                        if name == "mv":
                            add(src.rstrip("/\\") + "/" + rel)
                else:
                    if dest_is_dir:
                        joined = _join_target(dest, src)
                        if joined:
                            add(joined)
                    else:
                        add(dest)
                    if name == "mv":
                        add(src)
        elif name == "sed":
            for item in _sed_files(rest):
                add(item)
    if truncated and warnings is not None:
        warnings.append(
            "written_paths truncated at %d paths" % limit
        )
    return paths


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
