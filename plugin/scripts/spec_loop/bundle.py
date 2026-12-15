"""P2b1 审查包：需求、契约、diff、未跟踪文件、证据、上下文附录。"""

import hashlib
import json
import os
import re
import stat
import time
from pathlib import Path, PurePosixPath

from . import evidence, fingerprint, gitread, state
from .labels import status_label
from .mode import is_active
from .store import replace

DEFAULT_DIFF = 128 * 1024
DEFAULT_UNTRACKED = 64 * 1024
DEFAULT_CONTEXT = 32 * 1024
HARD_DIFF = 256 * 1024
HARD_UNTRACKED = 128 * 1024
HARD_CONTEXT = 64 * 1024
STATE_PREFIX = ".claude/state/spec-loop/"


class BundleError(ValueError):
    pass


def _write_atomic(path, text):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".%d.tmp" % os.getpid())
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        replace(str(tmp), str(target))
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def _context_paths(paths):
    out = []
    for raw in paths or ():
        text = str(raw).strip().replace("\\", "/")
        if not text or text.startswith("/") or ":" in text.split("/")[0]:
            raise BundleError("context path must be project-relative: %s" % raw)
        norm = str(PurePosixPath(text))
        parts = [part.casefold() for part in PurePosixPath(norm).parts]
        if ".." in parts or ".git" in parts:
            raise BundleError("context path may not include .. or .git: %s" % raw)
        for i in range(len(parts) - 2):
            if parts[i : i + 3] == [".claude", "state", "spec-loop"]:
                raise BundleError("context path may not include spec-loop state: %s" % raw)
        if any(ch in norm for ch in "*?["):
            raise BundleError("context path may not be a glob: %s" % raw)
        out.append(norm)
    return out


def _read_text(root, rel):
    path = Path(root) / rel
    if path.is_symlink():
        try:
            return "<symlink -> %s>" % os.readlink(path)
        except OSError:
            return "<unreadable symlink>"
    try:
        st = path.lstat()
    except OSError:
        return None
    if not stat.S_ISREG(st.st_mode):
        return "<non-regular file>"
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if b"\x00" in data[:4096]:
        return "<binary content omitted>"
    return data.decode("utf-8", errors="replace")


def _fence(text):
    longest = max((len(m.group(0)) for m in re.finditer(r"`+", text)), default=0)
    return "`" * max(3, longest + 1)


def _label(value):
    # 反引号替换为形似字符，避免提前闭合 inline code span。
    return (
        str(value)
        .replace("`", "ˋ")
        .replace("\n", "\\n")
        .replace("\r", "\\r")
    )


TREE_SUMMARY_LIMIT = 64 * 1024


def _cell(value):
    """表格/行内字段转义，避免伪造表格行或标题。"""
    text = str(value).replace("`", "ˋ")
    text = re.sub(r"[\r\n  ]+", " ", text)
    # splitlines 覆盖 \r\n、\n、\r 与 U+2028/U+2029。
    text = " ".join(text.splitlines())
    return text.replace("\\", "\\\\").replace("|", "\\|")


def _as_list(value):
    return value if isinstance(value, list) else []


def _tree_summary(tree, audit, contract_hash=None):
    """树任务的节点摘要与 audit 结果；不占 diff/未跟踪/上下文预算。"""
    lines = ["## 任务树\n\n"]
    lines.append("| id | parent | status | covers | allowed_paths | attempts | evidence |\n")
    lines.append("|---|---|---|---|---|---|---|\n")
    for node in _as_list(tree.get("nodes")):
        if not isinstance(node, dict):
            continue
        lines.append(
            "| %s | %s | %s | %s | %s | %s | %s |\n"
            % (
                _cell(node.get("id", "")),
                _cell(node.get("parent") or ""),
                _cell(node.get("status", "")),
                _cell(", ".join(str(x) for x in _as_list(node.get("covers")))),
                _cell(", ".join(str(x) for x in _as_list(node.get("allowed_paths")))),
                _cell(node.get("attempts", 0)),
                _cell(", ".join(str(x) for x in _as_list(node.get("evidence_ids")))),
            )
        )
    queue = [
        item for item in _as_list(tree.get("dispatch_queue")) if isinstance(item, dict)
    ]
    if queue:
        lines.append("\n派发队列：\n\n")
        for item in queue:
            lines.append(
                "- %s status=%s agent=%s claimed_at=%s finished_at=%s\n"
                % (
                    _cell(item.get("node_id", "")),
                    _cell(item.get("status", "")),
                    _cell(item.get("agent_id") or ""),
                    _cell(item.get("claimed_at", "")),
                    _cell(item.get("finished_at", "")),
                )
            )
    if isinstance(audit, dict):
        semantic = audit.get("semantic")
        semantic_result = semantic.get("result") if isinstance(semantic, dict) else None
        semantic_sha = semantic.get("tree_sha256") if isinstance(semantic, dict) else None
        checks_sha = audit.get("checks_tree_sha256") or audit.get("tree_sha256")
        current_sha = hashlib.sha256(state.canonical(tree).encode("utf-8")).hexdigest()
        known = [sha for sha in (checks_sha, semantic_sha) if sha]
        contract_stale = False
        if contract_hash is not None:
            if not isinstance(semantic, dict):
                contract_stale = True
            elif semantic.get("contract_hash") != contract_hash:
                contract_stale = True
        stale = (
            (not known)
            or any(sha != current_sha for sha in known)
            or contract_stale
        )
        lines.append(
            "\n审计：result=%s checks_tree_sha256=%s semantic_tree_sha256=%s current_sha256=%s stale=%s semantic=%s\n"
            % (
                audit.get("result") or "",
                checks_sha or "",
                semantic_sha or "",
                current_sha,
                stale,
                semantic_result or "",
            )
        )
        findings = audit.get("findings")
        if isinstance(findings, list) and findings:
            lines.append(
                "findings: %s\n" % _cell("; ".join(str(x) for x in findings))
            )
    lines.append("\n")
    text = "".join(lines)
    if len(text.encode("utf-8")) > TREE_SUMMARY_LIMIT:
        raise BundleError(
            "tree summary exceeds %d bytes; reduce node fields" % TREE_SUMMARY_LIMIT
        )
    return text


def _context_files(root, paths, entries):
    changed = {os.path.normcase(entry["path"]) for entry in entries}
    root_real = Path(root).resolve()
    out = []
    for rel in sorted(_context_paths(paths)):
        path = Path(root) / rel
        try:
            real = path.resolve(strict=True)
            real_rel = real.relative_to(root_real).as_posix()
        except (OSError, ValueError):
            raise BundleError("context path escapes project: %s" % rel)
        real_parts = [part.casefold() for part in PurePosixPath(real_rel).parts]
        if (
            ".git" in real_parts
            or fingerprint.is_state_path(real_rel)
            or os.path.normcase(real_rel) in changed
        ):
            raise BundleError("context file is changed or state: %s" % rel)
        if not real.is_file():
            raise BundleError("context path is not a file: %s" % rel)
        try:
            data = real.read_bytes()
        except OSError as exc:
            raise BundleError("cannot read context %s: %s" % (rel, exc))
        text = data.decode("utf-8", errors="replace") if b"\x00" not in data[:4096] else "<binary content omitted>"
        out.append((rel, text, hashlib.sha256(data).hexdigest()))
    return out


def _limits(max_diff, max_untracked, max_context):
    for name, value, hard in (
        ("max_diff", max_diff, HARD_DIFF),
        ("max_untracked", max_untracked, HARD_UNTRACKED),
        ("max_context", max_context, HARD_CONTEXT),
    ):
        if value <= 0 or value > hard:
            raise BundleError("%s must be between 1 and %d" % (name, hard))


def _plan_review(root, task_id, contract_hash, diff_sha, bundle_sha, bundle_bytes, large, generation=1):
    old = state.read_json(root, state.REVIEW) or {}
    status = old.get("status")
    if status == "escalated":
        raise BundleError("review is escalated; user decision required")
    round_no = int(old.get("round") or 0)
    context_round = int(old.get("context_round") or 0)
    if not old:
        round_no = 1
    elif status in ("pass", "block"):
        round_no += 1
    else:
        round_no = max(1, round_no)
    if round_no > 2 or context_round > 2:
        escalated = dict(old)
        escalated.update(
            {
                "status": "escalated",
                "updated_at": time.time(),
                "revision": int(old.get("revision") or 0) + 1,
            }
        )
        state.store(root).write(state.REVIEW, escalated)
        raise BundleError("review rounds exhausted; escalated to the user")
    return {
        "schema_version": 1,
        "task_id": task_id,
        "contract_hash": contract_hash,
        "round": round_no,
        "context_round": context_round,
        "bundle_sha256": bundle_sha,
        "diff_sha256": diff_sha,
        "verdict": None,
        "blockers": 0,
        "status": "pending",
        "read_files": None,
        "bundle_bytes": bundle_bytes,
        "need_context": [],
        "large_bundle": bool(large),
        "generation": generation,
        "resets": (
            old.get("resets") if isinstance(old.get("resets"), list) else []
        ),
        "updated_at": time.time(),
        "revision": int(old.get("revision") or 0) + 1,
    }


def build(root, context_paths=(), max_diff=DEFAULT_DIFF, max_untracked=DEFAULT_UNTRACKED,
          max_context=DEFAULT_CONTEXT, session_id=None):
    _limits(max_diff, max_untracked, max_context)
    pre_mode = state.read_mode(root)
    if not is_active(pre_mode, session_id or (pre_mode or {}).get("session_id"), project_root=root):
        raise BundleError("spec-loop is not active in this project")
    pre_contract = state.read_contract(root)
    if not pre_contract or not pre_contract.get("confirmed_at"):
        raise BundleError("contract must be confirmed before bundle build")
    with state.store(root).locked("state", timeout=5.0) as got:
        if not got:
            raise BundleError("state is busy; retry")
        mode = state.read_mode(root)
        if not is_active(mode, session_id or (mode or {}).get("session_id"), project_root=root):
            raise BundleError("spec-loop is not active in this project")
        contract = state.read_contract(root)
        if not contract:
            raise BundleError("contract.json not found")
        if not contract.get("confirmed_at"):
            raise BundleError("contract must be confirmed before bundle build")
        if contract.get("task_id") != (mode or {}).get("task_id"):
            raise BundleError("contract belongs to another task")
        if contract.get("hash") != state.contract_hash(contract):
            raise BundleError("contract hash mismatch")
        if contract.get("confirmed_hash") and contract["confirmed_hash"] != contract.get("hash"):
            raise BundleError("contract confirmed_hash mismatch")
        old_review = state.read_json(root, state.REVIEW) or {}
        old_resets = old_review.get("resets")
        if not isinstance(old_resets, list):
            old_resets = []
        generation = 1 + sum(
            1
            for item in old_resets
            if isinstance(item, dict)
            and item.get("contract_hash") == contract.get("hash")
        )
        requirement = state.store(root).path(state.REQUIREMENT)
        try:
            requirement_text = Path(requirement).read_text(encoding="utf-8")
        except OSError:
            raise BundleError("requirement.md not found; re-arm with --goal")

        diff = gitread.run_readonly(
            ["diff", "HEAD", "--no-ext-diff", "--no-textconv", "--"], root
        )
        if len(diff.encode("utf-8")) > max_diff:
            raise BundleError("diff exceeds %d bytes; split the task" % max_diff)

        entries = fingerprint.changed_entries(root)
        untracked = [entry for entry in entries if entry["status"] == "??"]
        untracked_parts = []
        untracked_bytes = 0
        for entry in untracked:
            try:
                size = Path(root, entry["path"]).lstat().st_size
            except OSError:
                size = 0
            if untracked_bytes + size > max_untracked:
                raise BundleError("untracked content exceeds %d bytes; split the task" % max_untracked)
            content = _read_text(root, entry["path"])
            if content is None:
                raise BundleError("cannot read untracked file: %s" % entry["path"])
            fence = _fence(content)
            body = "### %s\n\n%s text\n%s\n%s\n\n" % (_label(entry["path"]), fence, content, fence)
            untracked_bytes += len(body.encode("utf-8"))
            if untracked_bytes > max_untracked:
                raise BundleError("untracked content exceeds %d bytes; split the task" % max_untracked)
            untracked_parts.append(body)

        context_parts = []
        context_bytes = 0
        for rel, content, digest in _context_files(root, context_paths, entries):
            fence = _fence(content)
            body = "### %s\n\nsha256: `%s`\n\n%s text\n%s\n%s\n\n" % (
                _label(rel),
                digest,
                fence,
                content,
                fence,
            )
            context_bytes += len(body.encode("utf-8"))
            if context_bytes > max_context:
                raise BundleError(
                    "context appendix exceeds %d bytes; provide smaller files or split the task"
                    % max_context
                )
            context_parts.append(body)

        changed_list = "\n".join(
            "- `%s` %s%s"
            % (
                _label(entry["path"]),
                status_label(entry["status"]),
                (" <- " + _label(entry["old"])) if entry.get("old") else "",
            )
            for entry in entries
        )
        requirement_body = requirement_text.rstrip("\n")
        contract_body = json.dumps(contract, ensure_ascii=False, indent=2, sort_keys=True)
        fp = fingerprint.code_fingerprint(root, entries=entries)
        evidence_body = evidence.bundle_text(
            root, current_fp=fp.get("diff_sha256")
        )
        tree_value = state.read_json(root, state.TREE)
        audit_value = state.read_json(root, state.AUDIT)
        tree_body = ""
        if (
            mode.get("kind") == "tree"
            and isinstance(tree_value, dict)
            and tree_value.get("task_id") == mode.get("task_id")
        ):
            tree_body = _tree_summary(
                tree_value, audit_value, contract.get("hash")
            )
        parts = [
            "# Review Bundle\n\n## 需求\n\n",
            _fence(requirement_body),
            " text\n",
            requirement_body,
            "\n",
            _fence(requirement_body),
            "\n\n## 契约\n\n",
            _fence(contract_body),
            " json\n",
            contract_body,
            "\n",
            _fence(contract_body),
            "\n\n",
            tree_body,
            "## 审查代次\n\n",
            "generation: %d\n\n" % generation,
            "## 变更文件\n\n",
            changed_list or "(none)",
            "\n\n## git diff HEAD\n\n",
            _fence(diff),
            " diff\n",
            diff,
            "\n",
            _fence(diff),
            "\n\n## 未跟踪文件\n\n",
            "".join(untracked_parts) or "(none)\n\n",
            "## 测试证据\n\n",
            _fence(evidence_body),
            " text\n",
            evidence_body,
            "\n",
            _fence(evidence_body),
            "\n\n## 上下文附录\n\n",
            "".join(context_parts) or "(none)\n",
        ]
        text = "".join(parts)
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        target = state.store(root).path("review-bundle.md")
        large = max_diff > DEFAULT_DIFF or max_untracked > DEFAULT_UNTRACKED or max_context > DEFAULT_CONTEXT
        review = _plan_review(
            root,
            mode.get("task_id"),
            contract.get("hash"),
            fp["diff_sha256"],
            digest,
            len(text.encode("utf-8")),
            large,
            generation,
        )
        old_bundle = Path(target).read_bytes() if Path(target).exists() else None
        _write_atomic(target, text)
        try:
            state.store(root).write(state.REVIEW, review)
        except Exception:
            if old_bundle is None:
                try:
                    Path(target).unlink()
                except OSError:
                    pass
            else:
                _write_atomic(target, old_bundle.decode("utf-8", errors="replace"))
            raise
        return {
            "bundle": target,
            "bundle_sha256": digest,
            "diff_sha256": fp["diff_sha256"],
            "review": review,
        }
