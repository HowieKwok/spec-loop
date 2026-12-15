"""P2b1 审查结果落盘：VERDICT / NEED_CONTEXT / round。"""

import hashlib
import re
import time
from pathlib import Path

from . import common, state
from .mode import is_active

VERDICT_RE = re.compile(r"^VERDICT:\s*(PASS|BLOCK)\s*$")
NEED_RE = re.compile(r"^NEED_CONTEXT:\s*(.+)$")
REVIEWED_RE = re.compile(r"^REVIEWED_BUNDLE_SHA256:\s*(\S+)\s*$")


MAX_RESETS = 1


class ReviewError(ValueError):
    pass


def parse(text, expected_bundle_sha=None):
    lines = [line.rstrip() for line in (text or "").splitlines() if line.strip()]
    if not lines:
        raise ReviewError("review output is empty")
    match = VERDICT_RE.match(lines[-1].strip())
    if not match:
        raise ReviewError("last non-empty line must be VERDICT: PASS|BLOCK")
    verdict = match.group(1)
    need = []
    blockers = 0
    reviewed = []
    for line in lines:
        reviewed_match = REVIEWED_RE.match(line.strip())
        if reviewed_match:
            reviewed.append(reviewed_match.group(1))
        need_match = NEED_RE.match(line.strip())
        if need_match:
            need.extend(p.strip() for p in need_match.group(1).split(",") if p.strip())
        parts = [p.strip() for p in line.split("|")]
        if parts and parts[-1] == "blocker":
            blockers += 1
    if expected_bundle_sha is not None:
        if len(reviewed) != 1:
            raise ReviewError(
                "review must include exactly one REVIEWED_BUNDLE_SHA256 line"
            )
        if reviewed[0] != expected_bundle_sha:
            raise ReviewError("reviewed bundle sha does not match pending bundle")
    if verdict == "PASS" and (blockers or need):
        raise ReviewError("VERDICT: PASS conflicts with blocker/NEED_CONTEXT lines")
    if verdict == "PASS":
        status = "pass"
    elif blockers:
        status = "block"
    elif need:
        status = "need_context"
    else:
        status = "block"
    return {"verdict": verdict, "blockers": blockers, "need_context": need, "status": status}


def _record_locked(root, text, agent_id=None, session_id=None):
    pending = state.read_json(root, state.REVIEW)
    if not pending:
        raise ReviewError("review.json not found; run bundle build first")
    if pending.get("status") == "escalated":
        raise ReviewError("review is already escalated")
    if pending.get("status") != "pending":
        raise ReviewError("review.json is not pending")
    mode = state.read_mode(root)
    contract = state.read_contract(root)
    if not is_active(mode, session_id or (mode or {}).get("session_id"), project_root=root):
        raise ReviewError("spec-loop is not active in this project")
    if not contract or not contract.get("confirmed_at"):
        raise ReviewError("contract is not confirmed")
    if contract.get("task_id") != (mode or {}).get("task_id"):
        raise ReviewError("contract belongs to another task")
    if pending.get("task_id") and pending["task_id"] != (mode or {}).get("task_id"):
        raise ReviewError("review belongs to another task")

    result = parse(text, expected_bundle_sha=pending.get("bundle_sha256"))
    raw_text = str(text or "")
    try:
        state.write_text(root, "review-text.md", raw_text)
    except OSError as exc:
        raise ReviewError("cannot save review text: %s" % exc)
    review = dict(pending)
    review["text_path"] = "review-text.md"
    review["text_sha256"] = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()
    review["verdict"] = result["verdict"]
    review["blockers"] = result["blockers"]
    review["need_context"] = result["need_context"]
    review["status"] = result["status"]
    if result["status"] == "need_context":
        review["context_round"] = int(pending.get("context_round") or 0) + 1
        if review["context_round"] >= 2:
            review["status"] = "escalated"
    if agent_id:
        review["agent_id"] = agent_id
    review["updated_at"] = time.time()
    review["revision"] = int(pending.get("revision") or 0) + 1
    state.store(root).write(state.REVIEW, review)
    return review


def record(root, text, agent_id=None, session_id=None, locked=False):
    pre_mode = state.read_mode(root)
    if not is_active(pre_mode, session_id or (pre_mode or {}).get("session_id"), project_root=root):
        raise ReviewError("spec-loop is not active in this project")
    pre_contract = state.read_contract(root)
    if not pre_contract or not pre_contract.get("confirmed_at"):
        raise ReviewError("contract is not confirmed")
    if pre_contract.get("task_id") != (pre_mode or {}).get("task_id"):
        raise ReviewError("contract belongs to another task")
    if locked:
        return _record_locked(root, text, agent_id=agent_id, session_id=session_id)
    with state.store(root).locked("state", timeout=5.0) as got:
        if not got:
            raise ReviewError("state is busy; retry")
        return _record_locked(root, text, agent_id=agent_id, session_id=session_id)


def _reset_locked(root, reason, actor=None, session_id=None, env=None):
    review = state.read_json(root, state.REVIEW)
    if not review:
        raise ReviewError("review.json not found")
    mode = state.read_mode(root)
    contract = state.read_contract(root)
    if not is_active(
        mode,
        session_id or (mode or {}).get("session_id"),
        project_root=root,
    ):
        raise ReviewError("spec-loop is not active in this project")
    if not contract or not contract.get("confirmed_at"):
        raise ReviewError("contract is not confirmed")
    if contract.get("task_id") != (mode or {}).get("task_id"):
        raise ReviewError("contract belongs to another task")
    if review.get("task_id") and review["task_id"] != (mode or {}).get("task_id"):
        raise ReviewError("review belongs to another task")
    status = review.get("status")
    if status not in ("escalated", "failed"):
        raise ReviewError("review reset only allowed for escalated or failed status")
    current_hash = contract.get("hash")
    if review.get("contract_hash") != current_hash:
        raise ReviewError("review contract_hash mismatch")
    resets = review.get("resets")
    if not isinstance(resets, list):
        resets = []
    used = sum(
        1
        for item in resets
        if isinstance(item, dict)
        and item.get("contract_hash") == current_hash
    )
    if used >= MAX_RESETS:
        raise ReviewError(
            "review reset limit reached for this contract (%d)" % MAX_RESETS
        )
    old_text = Path(state.state_dir(root)) / "review-text.md"
    backup = old_text.with_name(
        "review-text.%d.bak" % int(review.get("revision") or 0)
    )
    moved = False
    if old_text.exists():
        try:
            old_text.replace(backup)
            moved = True
        except OSError as exc:
            raise ReviewError("cannot move old review text: %s" % exc)
    now = time.time()
    entry = {
        "actor": str(actor or "cli"),
        "time": now,
        "reason": reason,
        "previous_status": status,
        "previous_round": review.get("round"),
        "previous_context_round": review.get("context_round"),
        "contract_hash": current_hash,
    }
    updated = dict(review)
    updated["status"] = "reset"
    updated["verdict"] = None
    updated["blockers"] = 0
    updated["need_context"] = []
    updated["round"] = 0
    updated["context_round"] = 0
    updated.pop("error", None)
    updated.pop("text_path", None)
    updated.pop("text_sha256", None)
    updated["resets"] = resets + [entry]
    updated["updated_at"] = now
    updated["revision"] = int(review.get("revision") or 0) + 1
    try:
        state.store(root).write(state.REVIEW, updated)
    except Exception as exc:
        restore_error = None
        if moved:
            try:
                backup.replace(old_text)
            except OSError as restore_exc:
                restore_error = restore_exc
                common.record_error(
                    env,
                    "REVIEW_RESET restore failed: %s; backup=%s\n"
                    % (restore_exc, backup),
                )
        if restore_error is not None:
            raise ReviewError(
                "review reset write failed: %s; restore old review text failed: %s; backup=%s"
                % (exc, restore_error, backup)
            ) from exc
        raise
    if moved:
        try:
            backup.unlink()
        except OSError as exc:
            common.record_error(
                env,
                "REVIEW_RESET backup cleanup failed: %s; backup=%s\n"
                % (exc, backup),
            )
    return updated


def reset(root, reason=None, yes=False, actor=None, session_id=None, env=None):
    """escalated/failed 审查显式重置；需新 bundle 与新审查。"""
    if not yes:
        raise ReviewError("review reset requires --yes after user confirmation")
    text = str(reason or "").strip()
    if not text:
        raise ReviewError("review reset requires a non-empty --reason")
    pre_mode = state.read_mode(root)
    if not is_active(
        pre_mode,
        session_id or (pre_mode or {}).get("session_id"),
        project_root=root,
    ):
        raise ReviewError("spec-loop is not active in this project")
    with state.store(root).locked("state", timeout=5.0) as got:
        if not got:
            raise ReviewError("state is busy; retry")
        return _reset_locked(
            root, text, actor=actor, session_id=session_id, env=env
        )


def mark_failed(root, reason=None):
    """审查者未给出有效 VERDICT 时，把 pending 标 failed，交由 Stop 门禁阻断。"""
    value = state.read_json(root, state.REVIEW)
    if not isinstance(value, dict) or value.get("status") != "pending":
        return None
    value["status"] = "failed"
    value["error"] = str(reason or "")[:400]
    value["updated_at"] = time.time()
    value["revision"] = int(value.get("revision") or 0) + 1
    state.store(root).write(state.REVIEW, value)
    return value
