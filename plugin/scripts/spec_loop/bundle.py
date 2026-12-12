"""P2b1 审查包：需求、契约、diff、未跟踪文件、证据、上下文附录。"""

import hashlib
import json
import os
import time
from pathlib import Path, PurePosixPath

from . import evidence, fingerprint, gitread, state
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
        data = path.read_bytes()
    except OSError:
        return None
    if b"\x00" in data[:4096]:
        return "<binary content omitted>"
    return data.decode("utf-8", errors="replace")


def _context_files(root, paths):
    changed = {os.path.normcase(entry["path"]) for entry in fingerprint.changed_entries(root)}
    root_real = Path(root).resolve()
    out = []
    for rel in sorted(_context_paths(paths)):
        path = Path(root) / rel
        try:
            real = path.resolve(strict=True)
            real_rel = real.relative_to(root_real).as_posix()
        except (OSError, ValueError):
            raise BundleError("context path escapes project: %s" % rel)
        if fingerprint.is_state_path(real_rel) or os.path.normcase(real_rel) in changed:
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


def _plan_review(root, task_id, diff_sha, bundle_sha, bundle_bytes, large):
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
        if contract.get("confirmed_hash") and contract["confirmed_hash"] != contract.get("hash"):
            raise BundleError("contract confirmed_hash mismatch")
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
            content = _read_text(root, entry["path"])
            if content is None:
                raise BundleError("cannot read untracked file: %s" % entry["path"])
            body = "### %s\n\n```text\n%s\n```\n\n" % (entry["path"], content)
            untracked_bytes += len(body.encode("utf-8"))
            if untracked_bytes > max_untracked:
                raise BundleError("untracked content exceeds %d bytes; split the task" % max_untracked)
            untracked_parts.append(body)

        context_parts = []
        context_bytes = 0
        for rel, content, digest in _context_files(root, context_paths):
            body = "### %s\n\nsha256: `%s`\n\n```text\n%s\n```\n\n" % (rel, digest, content)
            context_bytes += len(body.encode("utf-8"))
            if context_bytes > max_context:
                raise BundleError(
                    "context appendix exceeds %d bytes; provide smaller files or split the task"
                    % max_context
                )
            context_parts.append(body)

        changed_list = "\n".join(
            "- `%s` %s%s"
            % (entry["path"], entry["status"], (" <- " + entry["old"]) if entry.get("old") else "")
            for entry in entries
        )
        parts = [
            "# Review Bundle\n\n## 需求\n\n",
            requirement_text.rstrip("\n"),
            "\n\n## 契约\n\n```json\n",
            json.dumps(contract, ensure_ascii=False, indent=2, sort_keys=True),
            "\n```\n\n## 变更文件\n\n",
            changed_list or "(none)",
            "\n\n## git diff HEAD\n\n```diff\n",
            diff,
            "\n```\n\n## 未跟踪文件\n\n",
            "".join(untracked_parts) or "(none)\n\n",
            "## 测试证据\n\n",
            evidence.bundle_text(root),
            "## 上下文附录\n\n",
            "".join(context_parts) or "(none)\n",
        ]
        text = "".join(parts)
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        target = state.store(root).path("review-bundle.md")
        fp = fingerprint.code_fingerprint(root)
        large = max_diff > DEFAULT_DIFF or max_untracked > DEFAULT_UNTRACKED or max_context > DEFAULT_CONTEXT
        review = _plan_review(
            root, mode.get("task_id"), fp["diff_sha256"], digest, len(text.encode("utf-8")), large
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
