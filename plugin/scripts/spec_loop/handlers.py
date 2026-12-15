"""P3 Hook 事件处理器：范围、证据、子代理与 Stop 门禁。"""

import hashlib
import json
import math
import os
import re
import shlex
import stat
import time
from pathlib import Path

from . import common, evidence, fingerprint, gate, paths, review, rules, scope, state, tree
from .mode import is_active

WRITE_TOOLS = frozenset({"Edit", "Write", "MultiEdit", "NotebookEdit"})
SHELL_TOOLS = frozenset({"Bash", "PowerShell"})
ROLE_SUFFIXES = (
    ("adversarial-reviewer", "reviewer"),
    ("tree-worker", "worker"),
    ("tree-auditor", "auditor"),
)
NODE_RE = re.compile(r"^NODE_STATUS:\s*(done|blocked|failed)\s*$", re.MULTILINE)
AUDIT_RE = re.compile(r"^AUDIT:\s*(PASS|FAIL)\s*$", re.MULTILINE)
GIT_DIR_RE = re.compile(
    r"(?:^|[\s\"'=/(])\.git(?:[\s\"'=;&|()<>*?,\]/]|$)", re.IGNORECASE
)
STATE_DIR_RE = re.compile(
    r"(?:^|[\s\"'=/(])\.claude(?:[\s\"'=;&|()<>*?,\]/]|$)", re.IGNORECASE
)
READONLY_FIRST = frozenset(
    {"cat", "type", "head", "tail", "grep", "rg", "ls", "dir", "stat", "wc", "test", "find"}
)
# 受控 CLI 状态操作：只允许单条简单调用，禁止任何 shell 拼接与重定向。
CLI_COMMANDS = frozenset(
    {"arm", "off", "resume", "clean", "status", "doctor", "contract", "evidence",
     "bundle", "review", "gate", "verify", "report", "tree"}
)
SHELL_OPERATORS = (";", "&&", "||", "|", "&", ">", "<", "`", "$(", "#")
# 只认行尾的严格 heredoc 头；只用 shell 的空格/制表符语义，避免 Unicode 空白错位。
STRICT_HEREDOC_RE = re.compile(
    r"^(?P<prefix>.*[^ \t])[ \t]+<<-?[ \t]*(?P<quote>['\"]?)"
    r"(?P<delim>[A-Za-z_][A-Za-z0-9_]*)(?P=quote)[ \t]*$"
)
ASSIGN_LINE_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$")
VAR_TOKEN_RE = re.compile(r"^\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?$")
ENV_PATH_RE = re.compile(r"^\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?(.*)$")


def _forbidden_in_text(prefix, text):
    if not prefix:
        return False
    pattern = (
        r"(?:^|[\s\"'=/(])"
        + re.escape(prefix)
        + r"(?:[\s\"'=;&|()<>*?,\]/]|$)"
    )
    return bool(re.search(pattern, text))


def _shell_readonly(command):
    text = str(command or "")
    if ">" in text or "--output" in text:
        return False
    if rules.classify_command(text) == "read":
        return True
    words = re.findall(r"[^\s\"'`;&|()]+", text)
    first = words[0].lower() if words else ""
    if first not in READONLY_FIRST:
        return False
    if first == "find" and ("-delete" in text or "-exec" in text):
        return False
    return True


def _real(path):
    try:
        return os.path.normcase(os.path.realpath(str(path)))
    except (OSError, ValueError):
        return None


def _expand_path(token, env):
    """展开路径开头的 $VAR / ${VAR}，其余部分原样保留。"""
    match = ENV_PATH_RE.match(str(token))
    if not match:
        return str(token)
    name, rest = match.group(1), match.group(2)
    value = (env or {}).get(name) or os.environ.get(name)
    if not value:
        return str(token)
    return str(value) + rest


def _normalized_path(text):
    """Windows 上把 MSYS /c/... 归一化为 C:/...；其他平台只展开 ~。"""
    value = os.path.expanduser(str(text))
    if os.name == "nt":
        match = re.match(r"^/([A-Za-z])/(.*)$", value)
        if match:
            value = match.group(1).upper() + ":/" + match.group(2)
    return value


def _launcher_paths(root, env):
    """可信启动器 realpath：项目内 plugin/scripts、插件根、缓存与已安装清单。"""
    env = env or {}
    directories = []
    if root:
        directories.append(Path(root) / "plugin" / "scripts")
    plugin_root = env.get("CLAUDE_PLUGIN_ROOT") or os.environ.get("CLAUDE_PLUGIN_ROOT")
    if plugin_root:
        directories.append(Path(_normalized_path(plugin_root)) / "scripts")
    home = _normalized_path(
        env.get("HOME") or os.environ.get("HOME") or os.path.expanduser("~")
    )
    config_root = _normalized_path(
        env.get("CLAUDE_CONFIG_DIR") or str(Path(home) / ".claude")
    )
    for base in (Path(config_root), Path(home) / ".claude"):
        cache = base / "plugins" / "cache" / "spec-loop" / "spec-loop"
        try:
            directories.extend(cache.glob("*/scripts"))
        except OSError:
            pass
    for manifest in (
        Path(config_root) / "plugins" / "installed_plugins.json",
        Path(home) / ".claude" / "plugins" / "installed_plugins.json",
    ):
        try:
            value = json.loads(manifest.read_text(encoding="utf-8"))
            entries = (value.get("plugins") or {}).get("spec-loop@spec-loop") or []
            for entry in entries:
                install = entry.get("installPath") if isinstance(entry, dict) else None
                if isinstance(install, str) and install.strip():
                    directories.append(Path(_normalized_path(install)) / "scripts")
        except (OSError, ValueError, TypeError, AttributeError):
            continue
    paths = set()
    for directory in directories:
        for name in ("spec-loop", "spec_loop_hook.py"):
            real = _real(directory / name)
            if real:
                paths.add(real)
    return paths


def _launcher_ok(token, root, env, launchers, name, allow_msys=True):
    expanded = _expand_path(token, env)
    expanded = _normalized_path(expanded) if allow_msys else os.path.expanduser(expanded)
    path = Path(expanded)
    # 相对路径会随 Bash cwd 变化，拒绝以免守卫解析与真实执行不一致。
    if not path.is_absolute():
        return False
    real = _real(path)
    return real is not None and real in launchers and path.name.lower() == name


def _has_forbidden_space(line):
    """shell 只把空格/制表符当分隔；其他空白（含 CR/NBSP/全角空格）一律不豁免。"""
    return any(ch.isspace() and ch not in " \t" for ch in line)


def _strip_heredocs(command):
    """只剥离行尾严格 heredoc 的正文；畸形、未闭合或可疑头返回 None。"""
    # 按 LF 切分；splitlines 会把 \f、U+2028 等也当行边界，与 shell 不一致。
    lines = str(command or "").split("\n")
    kept = []
    index = 0
    while index < len(lines):
        line = lines[index]
        match = STRICT_HEREDOC_RE.match(line)
        if not match:
            kept.append(line)
            index += 1
            continue
        prefix = match.group("prefix")
        # 只有单引号定界符禁止展开；其他形式正文可能执行 $()/反引号，放弃豁免。
        if match.group("quote") != "'":
            return None
        # 注释、多个 << 或引号干扰会改变 shell 解析，直接放弃豁免。
        if "#" in prefix or "<<" in prefix:
            return None
        delimiter = match.group("delim")
        allow_tabs = "<<-" in match.group(0)
        kept.append(prefix)
        index += 1
        closed = False
        while index < len(lines):
            candidate = lines[index]
            if (candidate.lstrip("\t") if allow_tabs else candidate) == delimiter:
                closed = True
                index += 1
                break
            index += 1
        if not closed:
            return None
    return "\n".join(kept)


def _split_words(text):
    try:
        return shlex.split(str(text), posix=True)
    except ValueError:
        return []


def _cli_prefix(tokens, root, env, launchers, allow_msys=True):
    """识别可信 CLI 启动器并返回其后的参数；不是受控入口时返回 None。"""
    if not tokens:
        return None
    first = tokens[0].lower()
    if first in ("sh", "bash", "dash", "zsh"):
        if len(tokens) < 2:
            return None
        if not _launcher_ok(
            tokens[1], root, env, launchers, "spec-loop", allow_msys
        ):
            return None
        return tokens[2:]
    if first in ("python", "python3", "py"):
        if len(tokens) < 3 or tokens[2].lower() != "cli":
            return None
        if not _launcher_ok(
            tokens[1], root, env, launchers, "spec_loop_hook.py", allow_msys
        ):
            return None
        return tokens[3:]
    path = tokens[0].replace("\\", "/").rstrip("/").lower()
    if path == "spec-loop":
        # PATH 上的 CLI 无法核验归属；保持 best-effort。
        return tokens[1:]
    if not _launcher_ok(tokens[0], root, env, launchers, "spec-loop", allow_msys):
        return None
    return tokens[1:]


def _assignment_value(line):
    """解析纯赋值；含运算符或未引用空白时返回 None。"""
    if _has_forbidden_space(line) or any(item in line for item in SHELL_OPERATORS):
        return None
    match = ASSIGN_LINE_RE.match(line)
    if not match:
        return None
    raw = match.group(2).strip(" \t")
    if raw[:1] in ("'", '"'):
        if len(raw) < 2 or raw[-1] != raw[0]:
            return None
        return match.group(1), raw[1:-1]
    if re.search(r"[ \t]", raw):
        return None
    return match.group(1), raw


def _controlled_cli(command, root, env, allow_msys=True):
    """判断是否为单条受控 CLI 状态操作；只读代理与子代理已由调用方排除。"""
    kept = _strip_heredocs(command)
    if kept is None:
        return False
    lines = [line.strip(" \t") for line in kept.split("\n")]
    lines = [line for line in lines if line]
    if not lines:
        return False
    assignments = {}
    for line in lines[:-1]:
        parsed = _assignment_value(line)
        if parsed is None:
            return False
        name, value = parsed
        assignments[name] = value
    command_line = lines[-1]
    if _has_forbidden_space(command_line):
        return False
    if any(item in command_line for item in SHELL_OPERATORS):
        return False
    tokens = _split_words(command_line)
    if not tokens:
        return False
    launchers = _launcher_paths(root, env)
    used = set()
    match = VAR_TOKEN_RE.match(tokens[0])
    if match:
        name = match.group(1)
        value = assignments.get(name)
        if value is None:
            return False
        value_tokens = _split_words(value)
        # 变量值只能是启动器本身，防止把子命令或拼接藏进变量。
        if _cli_prefix(value_tokens, root, env, launchers, allow_msys) != []:
            return False
        used.add(name)
        tokens = value_tokens + tokens[1:]
    elif assignments:
        # 有前置赋值时命令词必须是变量，避免 PATH 等赋值影响命令解析。
        return False
    if set(assignments) - used:
        return False
    args = _cli_prefix(tokens, root, env, launchers, allow_msys)
    if args is None or not args:
        return False
    if any("$" in arg or "`" in arg for arg in args):
        return False
    return args[0].lower() in CLI_COMMANDS


def role_of(agent_type):
    text = str(agent_type or "").strip().lower()
    for name, role in ROLE_SUFFIXES:
        if text == name or text == "spec-loop:" + name:
            return role
    return None


def _context(event, text):
    return {
        "hookSpecificOutput": {
            "hookEventName": event,
            "additionalContext": str(text or ""),
        }
    }


def _deny(reason):
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": str(reason or "")[:400],
        }
    }


def _block(reason):
    return {"decision": "block", "reason": str(reason or "")[:400]}


def _under_root(child, root):
    try:
        common = os.path.commonpath([str(child), str(root)])
    except ValueError:
        return False
    return os.path.normcase(common) == os.path.normcase(str(root))


def _same_project(mode, root):
    try:
        return Path(mode.get("project_root")).resolve() == Path(root).resolve()
    except (OSError, TypeError, ValueError):
        return False


def _safe_rel(root, raw):
    if not isinstance(raw, str) or not raw.strip():
        return None
    root_path = Path(root).resolve()
    target = Path(raw.strip())
    if not target.is_absolute():
        target = root_path / target
    try:
        parent = target.parent.resolve(strict=False)
        if not _under_root(parent, root_path):
            return None
        if target.exists() and target.is_symlink():
            return None
        real = target.resolve(strict=False)
    except (OSError, RuntimeError):
        return None
    if not _under_root(real, root_path):
        return None
    root_text = os.path.normcase(str(root_path))
    real_text = os.path.normcase(str(real))
    if real_text == root_text:
        return "."
    if not real_text.startswith(root_text + os.sep):
        return None
    return real_text[len(root_text) + 1 :].replace(os.sep, "/")


def _active_state(payload, env):
    root = paths.project_root(payload, env)
    if root is None:
        return None, None
    mode = state.read_mode(root)
    if not is_active(mode, payload.get("session_id"), project_root=root):
        return root, None
    return root, mode


def _protected_kind(rel):
    if fingerprint.is_state_path(rel) or scope.is_state_path(rel):
        return "state"
    if ".git" in [part.casefold() for part in rel.split("/")]:
        return "git"
    return None


def _test_file_frozen(contract_value, rel):
    if contract_value.get("test_files_may_change"):
        return False
    target = os.path.normcase(rel.replace("/", os.sep))
    for item in contract_value.get("test_files") or []:
        if os.path.normcase(str(item).replace("/", os.sep)) == target:
            return True
    return False


def _scope_for(contract_value):
    return (
        list(contract_value.get("allowed_paths") or []),
        list(contract_value.get("forbidden_paths") or []),
    )


def _worker_node(payload, root, mode):
    """返回 (node, None) 或 (None, reason)；worker 写入必须 fail-closed。"""
    if mode.get("kind") != "tree":
        return None, "worker 只能用于 tree 任务"
    value = state.read_json(root, state.TREE)
    if not isinstance(value, dict):
        return None, "tree.json 缺失"
    if value.get("task_id") != mode.get("task_id"):
        return None, "tree 属于其他任务"
    agent_id = payload.get("agent_id")
    if not agent_id:
        return None, "worker 缺少 agent_id"
    node = tree.node_by_id(value, tree.binding_node(value, agent_id))
    if not node:
        return None, "worker 未绑定节点"
    if node.get("status") != "running":
        return None, "绑定节点未处于 running"
    entry = next(
        (
            item
            for item in value.get("dispatch_queue") or []
            if isinstance(item, dict)
            and item.get("node_id") == node.get("id")
            and item.get("agent_id") == agent_id
        ),
        None,
    )
    claimed_at = entry.get("claimed_at") if entry else None
    try:
        claimed_ok = (
            type(claimed_at) in (int, float)
            and math.isfinite(float(claimed_at))
        )
    except (OverflowError, ValueError):
        claimed_ok = False
    if entry is None or entry.get("status") != "running" or not claimed_ok:
        return None, "worker 绑定未处于 running"
    deadline = tree.lease_deadline(entry, node)
    if deadline is None or time.time() > deadline:
        return None, "节点租约无效或已过期"
    paths = node.get("allowed_paths")
    if (
        not isinstance(paths, list)
        or not paths
        or not all(isinstance(item, str) and item for item in paths)
    ):
        return None, "节点 allowed_paths 无效"
    return node, None


def _short_list(values, limit=5):
    items = [str(item) for item in values or [] if item]
    if not items:
        return "none"
    shown = ", ".join(items[:limit])
    if len(items) > limit:
        shown += " (+%d)" % (len(items) - limit)
    return shown


def _node_ids(tree_doc, statuses, limit=5):
    ids = [
        item.get("id")
        for item in (tree_doc or {}).get("nodes") or []
        if isinstance(item, dict) and item.get("status") in statuses
    ]
    return _short_list(ids, limit)


def _read_tree_doc(root):
    """区分 tree.json 缺失与损坏；损坏返回 (None, True)。"""
    path = Path(state.store(root).path(state.TREE))
    if not path.is_file():
        return None, False
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, True
    if not isinstance(value, dict):
        return None, True
    return value, False


def _session_next_action(summary, tree_info=None, tree_doc=None, tree_corrupt=False):
    kind = summary.get("kind") or "change"
    stage = summary.get("stage")
    gate = summary.get("gate") or {}
    review = summary.get("review") or {}
    if stage is None:
        return "编写契约并运行 spec-loop contract init"
    if stage == "contract":
        return "确认契约后运行 spec-loop contract confirm --yes"
    review_status = review.get("status")
    if review_status == "reset":
        return "运行 spec-loop bundle build 重建审查包，再启动 spec-loop:adversarial-reviewer 新审查"
    if kind == "tree":
        if tree_corrupt:
            return "检查并修复损坏的 tree.json；不要重新初始化覆盖"
        if tree_info is None and tree_doc is None:
            return "运行 spec-loop tree init 初始化任务树"
        if tree_info is None:
            return "运行 spec-loop tree status --json 检查树状态"
        if tree_info.get("lease_expired"):
            return "运行 spec-loop tree reclaim 回收过期节点: %s" % _short_list(
                tree_info.get("lease_expired"), 3
            )
        if tree_info.get("attempts_exhausted"):
            return "处理重试耗尽节点: %s" % _short_list(
                tree_info.get("attempts_exhausted"), 3
            )
        blocked = tree_info.get("blocked") or []
        if blocked:
            first = blocked[0] if isinstance(blocked[0], dict) else {}
            waiting = ", ".join(str(x) for x in first.get("waiting_for") or [])
            return "处理阻塞节点 %s（等待 %s）" % (
                first.get("id"),
                waiting or "?",
            )
        counts = tree_info.get("status") or {}
        if counts.get("pending"):
            pending = _node_ids(tree_doc, ("pending",))
            if pending != "none":
                return "派发 pending 节点: %s" % pending
            return "派发 pending 节点（spec-loop tree status --json 查看）"
        if counts.get("running"):
            return "等待 running 节点完成，必要时运行 spec-loop tree reclaim"
        if counts.get("failed"):
            return "处理 failed 节点: %s" % _node_ids(tree_doc, ("failed",))
        if counts.get("blocked"):
            return "处理 blocked 节点: %s（需改树或升级）" % _node_ids(
                tree_doc, ("blocked",)
            )
        audit_bad = (
            tree_info.get("audit_result") != "pass"
            or tree_info.get("audit_stale")
            or tree_info.get("semantic_result") != "PASS"
            or tree_info.get("semantic_stale") is not False
        )
        if audit_bad:
            if (
                tree_info.get("audit_result") != "pass"
                or tree_info.get("audit_stale")
            ):
                return "运行 spec-loop tree audit，再启动 tree-auditor 语义审计"
            return "启动 spec-loop:tree-auditor 完成同树语义审计"
    if review_status == "pending":
        return "启动 spec-loop:adversarial-reviewer 独立审查当前 bundle"
    if review_status == "need_context":
        return "按 NEED_CONTEXT 补上下文重建 bundle 并复审"
    if review_status == "block":
        return "按审查 BLOCK 修复后重跑测试、重建 bundle 并复审"
    if review_status == "failed":
        return "重新启动审查并落盘 VERDICT: spec-loop review record"
    if review_status == "escalated":
        return "审查已升级，等待用户决策（spec-loop gate show 查看阻断项）"
    if gate.get("result") == "fail":
        return "查看 spec-loop gate show 的失败项，修复后重跑测试与 gate"
    if gate.get("result") == "pass":
        if not summary.get("fingerprint_checked"):
            return "运行 spec-loop verify 复核当前指纹与门禁"
        if stage == "report":
            return "核对 report 与证据后交付；提交由用户手动完成"
        return "运行 spec-loop report build 生成交付报告"
    if review_status == "pass" or stage in ("review", "gate"):
        return "运行 spec-loop gate 运行交付门禁"
    command = summary.get("test_command")
    if command:
        return "完成改动后运行测试: %s" % str(command)[:120]
    return "完成改动并记录测试证据"


def _session_recovery_text(root, mode):
    summary = state.status_summary(root, scan_fingerprint=False)
    kind = summary.get("kind") or "change"
    gate = summary.get("gate") or {}
    review = summary.get("review") or {}
    evidence = summary.get("evidence") or {}
    parts = [
        "spec-loop 活跃",
        "kind=%s" % kind,
        "task=%s" % (summary.get("task_id") or mode.get("task_id") or "-"),
        "stage=%s" % (summary.get("stage") or "none"),
        "gate=%s" % (gate.get("result") or "none"),
        "review=%s" % (review.get("status") or "none"),
        "evidence pass=%s fail=%s unknown=%s"
        % (
            evidence.get("pass", 0),
            evidence.get("fail", 0),
            evidence.get("unknown", 0),
        ),
    ]
    tree_info = None
    tree_doc = None
    tree_corrupt = False
    if kind == "tree":
        tree_doc, tree_corrupt = _read_tree_doc(root)
        if tree_corrupt:
            parts.append("tree=error")
        elif tree_doc is None:
            parts.append("tree=none")
        else:
            try:
                tree_info = tree.status(root)
            except Exception:
                tree_info = None
            if tree_info is None:
                parts.append("tree=error")
            else:
                counts = tree_info.get("status") or {}
                count_text = (
                    ",".join(
                        "%s:%s" % (key, counts[key]) for key in sorted(counts)
                    )
                    or "none"
                )
                blocked = tree_info.get("blocked") or []
                blocked_text = ";".join(
                    "%s<-%s"
                    % (
                        item.get("id"),
                        ",".join(
                            str(x) for x in item.get("waiting_for") or []
                        )
                        or "?",
                    )
                    for item in blocked[:5]
                ) or "none"
                if len(blocked) > 5:
                    blocked_text += " (+%d)" % (len(blocked) - 5)
                audit_result = tree_info.get("audit_result") or "missing"
                if tree_info.get("audit_stale"):
                    audit_result += "(stale)"
                semantic_result = tree_info.get("semantic_result") or "missing"
                if tree_info.get("semantic_stale") is True:
                    semantic_result += "(stale)"
                parts.extend(
                    [
                        "tree nodes=%s status=%s"
                        % (tree_info.get("nodes", 0), count_text),
                        "blocked=%s" % blocked_text,
                        "lease_expired=%s"
                        % _short_list(tree_info.get("lease_expired")),
                        "attempts_exhausted=%s"
                        % _short_list(tree_info.get("attempts_exhausted")),
                        "audit=%s" % audit_result,
                        "semantic=%s" % semantic_result,
                    ]
                )
    action = _session_next_action(summary, tree_info, tree_doc, tree_corrupt)
    parts.append("下一步: %s" % action)
    return " | ".join(parts)


def _session_start(payload, env):
    root = paths.project_root(payload, env)
    if root is None:
        return {}
    mode = state.read_mode(root)
    if (
        not isinstance(mode, dict)
        or type(mode.get("schema_version")) is not int
        or mode.get("schema_version") != 1
        or not isinstance(mode.get("project_root"), str)
    ):
        return {}
    updated = mode.get("updated_at")
    if not isinstance(updated, (int, float)) or isinstance(updated, bool):
        return {}
    try:
        if not math.isfinite(float(updated)):
            return {}
    except (OverflowError, ValueError):
        return {}
    session = payload.get("session_id")
    source = payload.get("source")
    timeout = bool(payload.get("_spec_loop_lock_timeout"))
    if source == "clear":
        owner = mode.get("session_id")
        if owner and owner != session:
            # 其他会话的 clear 不能替 owner 结束任务。
            return {}
        if not timeout and mode.get("active") is True:
            mode["active"] = False
            state.write_mode(root, mode)
        return {}
    if is_active(mode, session, project_root=root):
        if not timeout:
            if not mode.get("session_id"):
                mode["session_id"] = session
            state.write_mode(root, mode)
        try:
            text = _session_recovery_text(root, mode)
        except Exception:
            # 摘要读取异常时仍给出安全提示，不阻断会话启动。
            text = (
                "spec-loop 活跃 | kind=%s | task=%s | stage=unknown | "
                "下一步: 运行 spec-loop status --json 检查状态"
                % (mode.get("kind") or "change", mode.get("task_id") or "-")
            )
        return _context("SessionStart", text)
    if mode.get("active") is True and _same_project(mode, root):
        return _context(
            "SessionStart",
            "有活跃 spec-loop 任务属于另一会话；确认无并发写入后可运行 spec-loop resume --force 续跑；要新建任务请用 spec-loop arm --takeover。",
        )
    return {}


def _subagent_start(payload, env):
    role = role_of(payload.get("agent_type"))
    agent_id = payload.get("agent_id")
    if not role or not agent_id:
        return {}
    root, mode = _active_state(payload, env)
    if root is None or mode is None:
        return {}
    timeout = bool(payload.get("_spec_loop_lock_timeout"))
    if role == "reviewer":
        value = state.read_json(root, state.REVIEW)
        if not value or value.get("status") != "pending":
            return {}
        bundle = Path(state.state_dir(root)) / "review-bundle.md"
        text = "第 %s 轮审查；bundle=%s；sha=%s；末行 VERDICT，缺上下文 NEED_CONTEXT。" % (
            value.get("round"),
            bundle,
            value.get("bundle_sha256") or "",
        )
        return _context("SubagentStart", text)
    if role == "worker":
        value = state.read_json(root, state.TREE)
        if not value:
            return {}
        node = tree.first_pending(value, agent_id) if timeout else tree.claim(root, agent_id)
        if timeout:
            hint = "首个待处理节点 %s 未认领；" % node.get("id") if node else ""
            return _context(
                "SubagentStart",
                "spec-loop：状态锁超时，%s不要编辑任何文件；输出 NODE_STATUS: blocked，等待重试或下一批派发。"
                % hint,
            )
        if not node:
            blocked = tree.dependency_blockers(value)
            if blocked:
                detail = "；".join(
                    "%s 等待 %s"
                    % (
                        str(item.get("id")),
                        ", ".join(str(x) for x in item.get("waiting_for") or []),
                    )
                    for item in blocked[:5]
                )
                failed = sorted(
                    {
                        str(x)
                        for item in blocked
                        for x in (item.get("blocked_sources") or [])
                    }
                )
                broken = any(item.get("invalid") for item in blocked)
                if broken:
                    hint = "树数据损坏，修复 tree.json 或升级。"
                elif failed:
                    hint = "检查 blocked/failed 源节点或升级。"
                else:
                    hint = "等待源节点完成后重试或下一批派发。"
                return _context(
                    "SubagentStart",
                    "spec-loop：无待派发节点；被依赖阻塞：%s。%s 不要编辑任何文件；输出 NODE_STATUS: blocked 并说明原因。"
                    % (detail, hint),
                )
            return _context(
                "SubagentStart",
                "spec-loop：无待派发节点。不要编辑任何文件；输出 NODE_STATUS: blocked 并说明原因。",
            )
        text = "节点 %s；allowed_paths=%s；末行 NODE_STATUS: done|blocked|failed。" % (
            node.get("id"),
            ", ".join(str(item) for item in node.get("allowed_paths", [])),
        )
        return _context("SubagentStart", text)
    if role == "auditor":
        value = state.read_json(root, state.TREE)
        if not value:
            return {}
        tree_sha = hashlib.sha256(state.canonical(value).encode("utf-8")).hexdigest()
        if not timeout:
            contract_value = state.read_contract(root)
            state.store(root).write(
                state.AUDIT_BINDING,
                {
                    "agent_id": agent_id,
                    "tree_sha256": tree_sha,
                    "contract_hash": (
                        contract_value.get("hash")
                        if isinstance(contract_value, dict)
                        else None
                    ),
                    "created_at": time.time(),
                },
            )
        text = "只读审计 tree.json=%s；sha=%s；末行 AUDIT: PASS|FAIL。" % (
            Path(state.state_dir(root)) / "tree.json",
            tree_sha,
        )
        return _context("SubagentStart", text)
    return {}


def _ownership_key(payload, node_id=None):
    role = role_of(payload.get("agent_type"))
    if role == "worker" or node_id:
        if node_id:
            return "node:%s" % node_id
        if payload.get("agent_id"):
            return str(payload["agent_id"])
        return "worker"
    agent_id = payload.get("agent_id")
    if agent_id:
        return str(agent_id)
    return "main" if role is None else "worker"


def _ownership_read(root):
    """读取 ownership.json；返回 (dict, error)，非普通文件/损坏/非列表 fail-closed。"""
    path = Path(state.store(root).path("ownership.json"))
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return {}, None
    except OSError:
        return None, "ownership.json 无法读取"
    # 目录、符号链接（含悬空）等非普通文件不能当作“无 ownership”放行。
    if not stat.S_ISREG(mode):
        return None, "ownership.json 不是普通文件"
    try:
        ownership = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, "ownership.json 损坏或不可读"
    if not isinstance(ownership, dict):
        return None, "ownership.json 不是对象"
    for key, paths_value in ownership.items():
        if not isinstance(paths_value, list) or not all(
            isinstance(item, str) for item in paths_value
        ):
            return None, "ownership.json 的 owner %s 值不是路径列表" % key
    return ownership, None


def _ownership_owners(root, rel):
    ownership, error = _ownership_read(root)
    if error:
        return set(), error
    owners = set()
    for key, paths_value in ownership.items():
        if rel in paths_value:
            owners.add(str(key))
    return owners, None


def _add_ownership(ownership, key, rel):
    paths_value = ownership.get(key)
    if not isinstance(paths_value, list):
        paths_value = []
    if rel not in paths_value:
        paths_value.append(rel)
    ownership[key] = paths_value


def _record_conflict(root, rel, owners, actor, command=None, evidence_id=None, event_time=None, env=None):
    path = Path(state.store(root).path(state.OWNERSHIP_CONFLICTS))
    items = []
    backup = None
    if path.is_file():
        loaded = None
        bad = False
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            bad = True
        if not bad:
            if isinstance(loaded, list) and all(
                isinstance(item, dict) for item in loaded
            ):
                items = loaded
            else:
                bad = True
        if bad:
            # 保留损坏文件为带时间戳备份，不静默覆盖历史。
            backup = path.with_name(
                "%s.corrupt.%d" % (path.name, int(time.time() * 1000))
            )
            try:
                path.replace(backup)
            except OSError as exc:
                common.record_error(
                    env,
                    "OWNERSHIP_CONFLICT backup failed: %s\n" % exc,
                )
                return
    entry = {
        "path": rel,
        "owners": sorted(str(item) for item in owners),
        "actor": actor,
        "command": command,
        "evidence_id": evidence_id,
        "time": event_time if isinstance(event_time, (int, float)) else time.time(),
    }
    duplicate = any(
        all(
            item.get(key) == entry.get(key)
            for key in ("path", "owners", "actor", "command")
        )
        for item in items
    )
    if not duplicate:
        items.append(entry)
        if len(items) > 200:
            items = items[-200:]
    try:
        state.store(root).write(state.OWNERSHIP_CONFLICTS, items)
    except Exception as exc:
        if backup is not None:
            try:
                backup.replace(path)
            except OSError as restore_exc:
                common.record_error(
                    env,
                    "OWNERSHIP_CONFLICT restore failed: %s\n" % restore_exc,
                )
        common.record_error(
            env, "OWNERSHIP_CONFLICT write failed: %s\n" % exc
        )
        return


def _pre_edit(payload, env):
    root, mode = _active_state(payload, env)
    if root is None or mode is None:
        return {}
    role = role_of(payload.get("agent_type"))
    if role in ("reviewer", "auditor"):
        return _deny("spec-loop：只读代理不得写文件。")
    contract_value = state.read_contract(root)
    if not contract_value:
        return _deny("spec-loop：契约不存在；先运行 spec-loop contract init/confirm。")
    if not contract_value.get("confirmed_at"):
        return _deny("spec-loop：契约未确认；先运行 spec-loop contract confirm --yes。")
    if contract_value.get("hash") != state.contract_hash(contract_value):
        return _deny("spec-loop：契约 hash 不符；拒绝编辑。")
    tool_input = payload.get("tool_input") or {}
    raw = tool_input.get("file_path") or tool_input.get("notebook_path")
    rel = _safe_rel(root, raw)
    if rel is None:
        return _deny("spec-loop：路径无法解析或越出项目根；拒绝编辑。")
    protected = _protected_kind(rel)
    if protected == "state":
        return _deny("spec-loop：状态文件只能由 CLI 写入：%s" % rel)
    if protected == "git":
        return _deny("spec-loop：不得编辑 .git：%s" % rel)
    if _test_file_frozen(contract_value, rel):
        return _deny("spec-loop：测试文件已冻结：%s" % rel)
    if role == "worker":
        node, reason = _worker_node(payload, root, mode)
        if node is None:
            return _deny("spec-loop：%s；拒绝 worker 写入。" % reason)
        allowed = node["allowed_paths"]
        forbidden = list(contract_value.get("forbidden_paths") or [])
    else:
        allowed, forbidden = _scope_for(contract_value)
    if scope.matches_any(forbidden, rel):
        return _deny("spec-loop：禁止路径：%s" % rel)
    if not scope.matches_any(allowed, rel):
        return _deny(
            "spec-loop：%s 不在 allowed_paths（%s）"
            % (rel, ", ".join(str(item) for item in allowed[:3]))
        )
    if role == "worker":
        if not scope.matches_any(contract_value.get("allowed_paths") or [], rel):
            return _deny(
                "spec-loop：%s 不在契约 allowed_paths；拒绝 worker 写入。" % rel
            )
        key = _ownership_key(payload, node.get("id"))
        owners, error = _ownership_owners(root, rel)
        if error:
            return _deny("spec-loop：%s；拒绝 worker 写入。" % error)
        if owners and key not in owners and not (
            payload.get("agent_id") and str(payload["agent_id"]) in owners
        ):
            return _deny(
                "spec-loop：路径 %s 已被其他执行者修改；停止并升级。" % rel
            )
    return {}


def _pre_shell(payload, env):
    command = (payload.get("tool_input") or {}).get("command")
    role = role_of(payload.get("agent_type"))
    # 只读/节点代理优先拒绝，CLI 豁免只适用于主会话。
    if role in ("reviewer", "auditor", "worker") and not _shell_readonly(command):
        return _deny("spec-loop：只读/节点代理只允许 shell 只读命令。")
    root = paths.project_root(payload, env)
    allow_msys = payload.get("tool_name") != "PowerShell"
    if not payload.get("agent_id") and _controlled_cli(
        command, root, env, allow_msys
    ):
        return {}
    if rules.classify_command(command) == "write":
        return _deny("spec-loop：拒绝 git 写命令；提交/推送由用户手动完成。")
    text = str(command or "").replace("\\", "/").lower()
    contract_value = state.read_contract(root) if root else None
    protected = bool(STATE_DIR_RE.search(text) or GIT_DIR_RE.search(text))
    if isinstance(contract_value, dict):
        for item in contract_value.get("forbidden_paths") or []:
            prefix = str(item).replace("\\", "/").lower().rstrip("*").rstrip("/")
            if _forbidden_in_text(prefix, text):
                protected = True
                break
    if protected and not _shell_readonly(command):
        return _deny("spec-loop：状态/.git/禁止路径只允许只读 shell 命令。")
    return {}


def _pre_tool_use(payload, env):
    tool = payload.get("tool_name")
    if tool in WRITE_TOOLS:
        return _pre_edit(payload, env)
    if tool in SHELL_TOOLS:
        return _pre_shell(payload, env)
    return {}


def _fp(root, payload):
    frozen = payload.get("_spec_loop_frozen")
    if isinstance(frozen, dict):
        return frozen
    try:
        value = fingerprint.code_fingerprint(root)
    except Exception:
        return {"diff_sha256": None, "git_head": None}
    return {
        "diff_sha256": value.get("diff_sha256"),
        "git_head": value.get("git_head"),
    }


def _node_for_agent(root, agent_id):
    if not agent_id:
        return None
    value = state.read_json(root, state.TREE)
    return tree.binding_node(value, agent_id)


def _current_worker_binding(root, agent_id, node_id):
    """冻结的节点归属仍是该 agent 的当前绑定。"""
    if not agent_id or not node_id:
        return False
    value = state.read_json(root, state.TREE)
    if tree.binding_node(value, agent_id) != node_id:
        return False
    return any(
        isinstance(item, dict)
        and item.get("node_id") == node_id
        and item.get("agent_id") == agent_id
        for item in value.get("dispatch_queue") or []
    )


def _event_timestamp(payload):
    value = payload.get("_spec_loop_event_time")
    if type(value) not in (int, float):
        return time.time()
    try:
        return float(value) if math.isfinite(float(value)) else time.time()
    except (OverflowError, ValueError):
        return time.time()


def _record_edit(root, payload, env=None):
    contract_value = state.read_contract(root)
    if not contract_value or not contract_value.get("confirmed_at"):
        return
    tool_input = payload.get("tool_input") or {}
    raw = tool_input.get("file_path") or tool_input.get("notebook_path")
    rel = _safe_rel(root, raw)
    if rel is None:
        return
    fp = _fp(root, payload)
    agent_id = payload.get("agent_id")
    event_time = _event_timestamp(payload)
    if "_spec_loop_node_id" in payload:
        node_id = payload.get("_spec_loop_node_id")
    else:
        node_id = _node_for_agent(root, agent_id)
    item = {
        "id": evidence.new_id("edit"),
        "kind": "edit",
        "test_id": None,
        "command": payload.get("tool_name"),
        "outcome": "pass",
        "exit_code": None,
        "diff_sha256": fp.get("diff_sha256"),
        "git_head": fp.get("git_head"),
        "output_summary": "%s %s" % (payload.get("tool_name"), rel),
        "output_file": None,
        "agent_id": agent_id,
        "node_id": node_id,
        "timestamp": event_time,
    }
    evidence.record(root, item)
    role = role_of(payload.get("agent_type"))
    current = _current_worker_binding(root, agent_id, node_id)
    if node_id:
        if current:
            tree.refresh_lease(root, node_id, agent_id)
        tree.attach_late_evidence(root, node_id, item["id"], event_time)
    if not current and (
        node_id or role == "worker"
    ):
        return
    is_worker = role == "worker" or bool(current)
    key = _ownership_key(payload, node_id if is_worker else None)
    ownership, error = _ownership_read(root)
    if error:
        common.record_error(env, "OWNERSHIP_STATE invalid: %s\n" % error)
        _record_conflict(
            root,
            rel,
            {"<invalid>"},
            key,
            command=payload.get("tool_name"),
            evidence_id=item["id"],
            event_time=event_time,
            env=env,
        )
        return
    owners = {
        str(owner_key)
        for owner_key, paths_value in ownership.items()
        if rel in paths_value
    }
    if owners and key not in owners and not (
        agent_id and str(agent_id) in owners
    ):
        _record_conflict(
            root,
            rel,
            owners,
            key,
            command=payload.get("tool_name"),
            evidence_id=item["id"],
            event_time=event_time,
            env=env,
        )
    _add_ownership(ownership, key, rel)
    state.store(root).write("ownership.json", ownership)


def _log_shell_path_limit(env, tool, warnings):
    """written_paths 超限截断时按调用方 env 写错误日志。"""
    if warnings:
        common.record_error(
            env,
            "SHELL_PATHS_TRUNCATED %s: %s\n" % (tool or "-", warnings[0]),
        )


def _record_shell_ownership(root, payload, env=None):
    """主会话 shell 可静态识别的写入路径记录到 main ownership。"""
    contract_value = state.read_contract(root)
    if not contract_value or not contract_value.get("confirmed_at"):
        return
    if payload.get("agent_id") or role_of(payload.get("agent_type")) is not None:
        return
    command = (payload.get("tool_input") or {}).get("command")
    if not isinstance(command, str) or not command.strip():
        return
    raw_paths = payload.get("_spec_loop_shell_paths")
    path_warnings = []
    queued_truncated = False
    if isinstance(raw_paths, list):
        if len(raw_paths) > rules.SHELL_PATH_LIMIT:
            # 旧队列或外部 payload 的超长预计算列表也按上限截断。
            raw_paths = raw_paths[: rules.SHELL_PATH_LIMIT]
            queued_truncated = True
    else:
        raw_paths = rules.written_paths(
            command,
            tool_name=payload.get("tool_name"),
            root=root,
            warnings=path_warnings,
        )
    if not raw_paths:
        # 没有实际可记录路径时不写截断日志。
        return
    if queued_truncated:
        _log_shell_path_limit(
            env,
            payload.get("tool_name"),
            [
                "written_paths truncated at %d paths"
                % rules.SHELL_PATH_LIMIT
            ],
        )
    else:
        _log_shell_path_limit(env, payload.get("tool_name"), path_warnings)
    ownership, error = _ownership_read(root)
    event_time = _event_timestamp(payload)
    command_text = str(command)[:400]
    if error:
        common.record_error(env, "OWNERSHIP_STATE invalid: %s\n" % error)
        for raw in raw_paths:
            rel = _safe_rel(root, raw)
            if rel is None or _protected_kind(rel) is not None:
                continue
            _record_conflict(
                root,
                rel,
                {"<invalid>"},
                "main",
                command=command_text,
                evidence_id=None,
                event_time=event_time,
                env=env,
            )
        return
    changed = False
    for raw in raw_paths:
        rel = _safe_rel(root, raw)
        if rel is None or _protected_kind(rel) is not None:
            continue
        owners = {
            str(owner_key)
            for owner_key, paths_value in ownership.items()
            if rel in paths_value
        }
        key = "main"
        if owners and key not in owners:
            _record_conflict(
                root,
                rel,
                owners,
                key,
                command=command_text,
                evidence_id=None,
                event_time=event_time,
                env=env,
            )
        _add_ownership(ownership, key, rel)
        changed = True
    if changed:
        state.store(root).write("ownership.json", ownership)


def _record_test(root, payload, failure):
    contract_value = state.read_contract(root)
    if not contract_value or not contract_value.get("confirmed_at"):
        return
    command = (payload.get("tool_input") or {}).get("command")
    if not isinstance(command, str) or command not in (contract_value.get("test_commands") or []):
        return
    fp = _fp(root, payload)
    if failure:
        outcome = "fail"
        parts = [str(payload.get("error") or "")]
        response = payload.get("tool_response")
        if isinstance(response, dict):
            parts.append(str(response.get("stdout") or ""))
            parts.append(str(response.get("stderr") or ""))
        output = "\n".join(part for part in parts if part)
    else:
        response = payload.get("tool_response")
        if not isinstance(response, dict):
            response = {}
        outcome = "unknown" if response.get("interrupted") else "pass"
        output = str(response.get("stdout") or "") + str(response.get("stderr") or "")
    evidence_id = evidence.new_id("test")
    output_file = evidence.write_log(root, evidence_id, output)
    event_time = _event_timestamp(payload)
    if "_spec_loop_node_id" in payload:
        node_id = payload.get("_spec_loop_node_id")
    else:
        node_id = _node_for_agent(root, payload.get("agent_id"))
    item = {
        "id": evidence_id,
        "kind": "test",
        "test_id": command,
        "command": command,
        "outcome": outcome,
        "exit_code": None,
        "diff_sha256": fp.get("diff_sha256"),
        "git_head": fp.get("git_head"),
        "output_summary": evidence.output_excerpt(output),
        "output_file": output_file,
        "agent_id": payload.get("agent_id"),
        "node_id": node_id,
        "timestamp": event_time,
    }
    evidence.record(root, item)


def _post_tool_use(payload, env, event):
    root, mode = _active_state(payload, env)
    if root is None or mode is None:
        return {}
    task_id = payload.get("_spec_loop_task_id")
    if task_id and task_id != mode.get("task_id"):
        return {}
    tool = payload.get("tool_name")
    if tool in WRITE_TOOLS:
        # 失败编辑未落盘：不写 edit 证据、不记 ownership/冲突。
        if event == "PostToolUse":
            _record_edit(root, payload, env=env)
    elif tool in SHELL_TOOLS:
        _record_test(root, payload, failure=event == "PostToolUseFailure")
        if event == "PostToolUse":
            _record_shell_ownership(root, payload, env=env)
    return {}


def _last_match(pattern, text):
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    if not lines:
        return None
    match = pattern.match(lines[-1])
    return match.group(1) if match else None


def _subagent_stop(payload, env):
    role = role_of(payload.get("agent_type"))
    agent_id = payload.get("agent_id")
    if not role or not agent_id:
        return {}
    root, mode = _active_state(payload, env)
    if root is None or mode is None:
        return {}
    text = payload.get("last_assistant_message") or ""
    active = bool(payload.get("stop_hook_active"))
    if role == "reviewer":
        value = state.read_json(root, state.REVIEW)
        if not value or value.get("status") != "pending":
            return {}
        try:
            review.record(
                root,
                text,
                agent_id=agent_id,
                session_id=payload.get("session_id"),
                locked=True,
            )
            return {}
        except review.ReviewError as exc:
            if active:
                review.mark_failed(root, str(exc))
                return {}
            return _block(
                "审查者未输出有效 VERDICT（%s）；末行必须 VERDICT: PASS|BLOCK 并回显 REVIEWED_BUNDLE_SHA256。"
                % exc
            )
    if role == "worker":
        value = state.read_json(root, state.TREE)
        if not value or not tree.binding_node(value, agent_id):
            return {}
        status = _last_match(NODE_RE, text)
        if status:
            tree.finish(root, agent_id, status)
            return {}
        if active:
            tree.finish(root, agent_id, "failed")
            return {}
        return _block("worker 未输出 NODE_STATUS: done|blocked|failed。")
    if role == "auditor":
        value = state.read_json(root, state.TREE)
        if not value:
            return {}
        result = _last_match(AUDIT_RE, text)
        if result:
            tree.merge_audit(root, agent_id, result, text)
            return {}
        if active:
            tree.merge_audit(root, agent_id, "FAIL", text)
            return {}
        return _block("tree-auditor 未输出 AUDIT: PASS|FAIL。")
    return {}


def _sha_json(value):
    return hashlib.sha256(state.canonical(value).encode("utf-8")).hexdigest()


def _bundle_sha(root):
    path = Path(state.state_dir(root)) / "review-bundle.md"
    if not path.is_file():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _stop_state_same(root, value):
    contract_value = state.read_contract(root) or {}
    review_value = state.read_json(root, state.REVIEW)
    tree_value = state.read_json(root, state.TREE)
    audit_value = state.read_json(root, state.AUDIT)
    review_sha = _sha_json(review_value) if isinstance(review_value, dict) else None
    tree_sha = _sha_json(tree_value) if isinstance(tree_value, dict) else None
    audit_sha = _sha_json(audit_value) if isinstance(audit_value, dict) else None
    return (
        value.get("contract_hash") == contract_value.get("hash")
        and value.get("review_bundle_sha256") == _bundle_sha(root)
        and value.get("review_sha256") == review_sha
        and value.get("tree_sha256") == tree_sha
        and value.get("audit_sha256") == audit_sha
    )


def _write_gate(root, value):
    try:
        state.store(root).write(state.GATE, value)
        return True
    except OSError:
        return False


def _stop_timeout(root, session_id, active=False):
    value = state.read_json(root, state.GATE)
    if not isinstance(value, dict):
        value = {}
    try:
        fp = fingerprint.code_fingerprint(root)
    except Exception:
        fp = {}
    current_diff = fp.get("diff_sha256")
    current_head = fp.get("git_head")
    if value.get("result") == "pass":
        if (
            fp
            and value.get("diff_sha256") == current_diff
            and value.get("git_head") == current_head
            and _stop_state_same(root, value)
        ):
            return {}
        value["result"] = "fail"
        value["reason"] = "gate snapshot stale during lock timeout"
    if active:
        # 第二次 Stop：放行并标记需用户裁决，避免超时/写盘失败导致循环。
        value["needs_user_decision"] = True
        _write_gate(root, value)
        return {}
    blocked = value.get("blocked")
    same = (
        isinstance(blocked, dict)
        and fp
        and blocked.get("diff_sha256") == current_diff
        and blocked.get("git_head") == current_head
    )
    if same:
        if value.get("needs_user_decision"):
            return {}
        value["needs_user_decision"] = True
        _write_gate(root, value)
        return {}
    value.update(
        {
            "schema_version": 1,
            "result": "fail",
            "reason": value.get("reason") or "LOCK_TIMEOUT",
            "needs_user_decision": False,
            "diff_sha256": current_diff,
            "git_head": current_head,
            "blocked": {
                "at": time.time(),
                "reason": "LOCK_TIMEOUT",
                "diff_sha256": current_diff,
                "git_head": current_head,
            },
        }
    )
    _write_gate(root, value)
    return _block("spec-loop gate 锁超时，无法确认；已阻断一次，请重试或运行 spec-loop gate。")


def _stop(payload, env):
    root, mode = _active_state(payload, env)
    if root is None or mode is None:
        return {}
    if payload.get("_spec_loop_lock_timeout"):
        return _stop_timeout(
            root,
            payload.get("session_id"),
            active=bool(payload.get("stop_hook_active")),
        )
    try:
        value = gate.run(root, session_id=payload.get("session_id"), locked=True)
    except Exception:
        common.record_error(env)
        if payload.get("stop_hook_active"):
            return {}
        return _block("spec-loop gate 无法运行；已阻断一次，请检查 errors.log 或运行 spec-loop gate。")
    if value.get("result") == "pass":
        return {}
    previous = value.get("blocked") or {}
    same = (
        isinstance(previous, dict)
        and previous.get("diff_sha256") == value.get("diff_sha256")
        and previous.get("git_head") == value.get("git_head")
    )
    if same and value.get("needs_user_decision"):
        return {}
    if same:
        value["needs_user_decision"] = True
        if not _write_gate(root, value):
            common.record_error(env)
            if payload.get("stop_hook_active"):
                return {}
            return _block(value.get("reason") or "spec-loop gate failed")
        return {}
    value["blocked"] = {
        "at": time.time(),
        "reason": value.get("reason") or "gate failed",
        "diff_sha256": value.get("diff_sha256"),
        "git_head": value.get("git_head"),
    }
    value["needs_user_decision"] = False
    if not _write_gate(root, value):
        common.record_error(env)
        if payload.get("stop_hook_active"):
            return {}
    return _block(value.get("reason") or "spec-loop gate failed")


def handle(payload, env=None):
    env = os.environ if env is None else env
    event = payload.get("hook_event_name", "")
    if event == "SessionStart":
        return _session_start(payload, env)
    if event == "SubagentStart":
        return _subagent_start(payload, env)
    if event == "PreToolUse":
        try:
            return _pre_tool_use(payload, env)
        except Exception:
            common.record_error(env)
            return _deny("spec-loop：预检异常，拒绝本次工具调用。")
    if event in ("PostToolUse", "PostToolUseFailure"):
        return _post_tool_use(payload, env, event)
    if event == "SubagentStop":
        return _subagent_stop(payload, env)
    if event == "Stop":
        return _stop(payload, env)
    return {}


def _queue_safe(payload, root, mode, env=None):
    tool = payload.get("tool_name")
    value = dict(payload)
    value["_spec_loop_task_id"] = mode.get("task_id")
    if tool in WRITE_TOOLS:
        if payload.get("hook_event_name") == "PostToolUseFailure":
            # 失败编辑不入队，避免排空时再走所有权/证据逻辑。
            value["_spec_loop_skip_queue"] = True
            return value
        tool_input = payload.get("tool_input") or {}
        value["tool_input"] = {
            key: tool_input[key]
            for key in ("file_path", "notebook_path", "cell_id")
            if key in tool_input
        }
        value.pop("tool_response", None)
        return value
    if tool in SHELL_TOOLS:
        command = (payload.get("tool_input") or {}).get("command")
        event = payload.get("hook_event_name")
        contract_value = state.read_contract(root)
        is_test = (
            isinstance(command, str)
            and bool(contract_value)
            and command in (contract_value.get("test_commands") or [])
        )
        shell_paths = []
        path_warnings = []
        if (
            isinstance(command, str)
            and event == "PostToolUse"
            and not payload.get("agent_id")
            and role_of(payload.get("agent_type")) is None
            and isinstance(contract_value, dict)
            and contract_value.get("confirmed_at")
        ):
            shell_paths = rules.written_paths(
                command,
                tool_name=tool,
                root=root,
                warnings=path_warnings,
            )
        is_main_shell_write = bool(shell_paths)
        if (
            not contract_value
            or not contract_value.get("confirmed_at")
            or not (is_test or is_main_shell_write)
        ):
            value["_spec_loop_skip_queue"] = True
            return value
        # 仅在确实入队处理时写截断日志，避免跳过事件产生噪声。
        _log_shell_path_limit(env, tool, path_warnings)
        if is_test:
            response = payload.get("tool_response")
            if isinstance(response, dict):
                value["tool_response"] = {
                    key: response[key]
                    for key in ("stdout", "stderr", "interrupted")
                    if key in response
                }
            value["tool_input"] = {"command": command}
            # 始终携带预计算路径（含空列表），排水不重算、不重复写截断日志。
            value["_spec_loop_shell_paths"] = shell_paths
        else:
            # 仅 ownership 事件：自由完整命令预计算路径，展示命令截断入队。
            value.pop("tool_response", None)
            value["tool_input"] = {"command": command[:8192]}
            value["_spec_loop_skip_fingerprint"] = True
            value["_spec_loop_shell_paths"] = shell_paths
        return value
    value["_spec_loop_skip_queue"] = True
    return value


def freeze(payload, env=None):
    env = os.environ if env is None else env
    event = payload.get("hook_event_name")
    if event not in ("PostToolUse", "PostToolUseFailure"):
        return payload
    root = paths.project_root(payload, env)
    if root is None:
        return payload
    mode = state.read_mode(root)
    if not isinstance(mode, dict):
        value = dict(payload)
        value["_spec_loop_skip_queue"] = True
        return value
    value = _queue_safe(payload, root, mode, env=env)
    if value.get("_spec_loop_skip_queue"):
        return value
    # 事件时间与节点归属必须在事件发生时冻结，不能在排空时再取。
    value["_spec_loop_event_time"] = time.time()
    node_id = None
    agent_id = payload.get("agent_id")
    if agent_id:
        node_id = tree.binding_node(
            state.read_json(root, state.TREE), agent_id
        )
    value["_spec_loop_node_id"] = node_id
    if value.get("_spec_loop_skip_fingerprint"):
        value["_spec_loop_frozen"] = {"diff_sha256": None, "git_head": None}
        return value
    try:
        fp = fingerprint.code_fingerprint(root)
        value["_spec_loop_frozen"] = {
            "diff_sha256": fp.get("diff_sha256"),
            "git_head": fp.get("git_head"),
        }
    except Exception:
        value["_spec_loop_frozen"] = {"diff_sha256": None, "git_head": None}
        value["_spec_loop_frozen_error"] = True
    return value
