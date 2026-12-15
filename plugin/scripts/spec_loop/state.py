"""P2a 状态文件：mode/contract/evidence 的读写与哈希。"""

import hashlib
import json
import os
import re
import shutil
import time
import uuid
from pathlib import Path

from . import fingerprint
from .mode import TTL_SECONDS, is_active
from .paths import state_dir
from .store import Store, replace

MODE = "mode.json"
CONTRACT = "contract.json"
EVIDENCE = "evidence.jsonl"
REVIEW = "review.json"
GATE = "gate.json"
TREE = "tree.json"
AUDIT = "audit.json"
AUDIT_BINDING = "audit_binding.json"
OWNERSHIP_CONFLICTS = "ownership_conflicts.json"
REQUIREMENT = "requirement.md"
REPORT = "report.md"


def now():
    return time.time()


def new_task_id():
    return uuid.uuid4().hex[:16]


def store(root):
    return Store(state_dir(root))


def ensure_state(root):
    directory = state_dir(root)
    directory.mkdir(parents=True, exist_ok=True)
    try:
        directory.chmod(0o700)
    except OSError:
        pass
    return directory


def write_text(root, name, text):
    """原子写 UTF-8 文本状态文件（0600）。"""
    ensure_state(root)
    target = store(root).path(name)
    Path(target).parent.mkdir(parents=True, exist_ok=True)
    tmp = target + ".%d.tmp" % os.getpid()
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        replace(tmp, target)
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    return target


def write_requirement(root, text):
    return write_text(root, REQUIREMENT, text)


TASK_FILES = (
    CONTRACT,
    EVIDENCE,
    REVIEW,
    GATE,
    TREE,
    AUDIT,
    AUDIT_BINDING,
    REQUIREMENT,
    REPORT,
    "review-bundle.md",
    "review-text.md",
    "ownership.json",
    "ownership_conflicts.json",
    "fingerprints.json",
)


def safe_task_id(value):
    """把任务 id 限制成安全的单级目录名。"""
    raw = str(value or ("old-%d" % int(time.time())))
    task_id = re.sub(r"[^A-Za-z0-9._-]", "_", raw)[:64] or (
        "old-%d" % int(time.time())
    )
    if task_id in (".", "..") or not task_id.strip("."):
        # 防止 archive/<task_id> 退到状态目录或更上层。
        task_id = "old-%d" % int(time.time())
    return task_id


def archive_task(root):
    """新任务开始前归档旧任务文件，避免继承旧契约/证据。"""
    directory = state_dir(root)
    if not directory.exists():
        return None
    mode = read_mode(root) or {}
    task_id = safe_task_id(mode.get("task_id"))
    targets = [directory / name for name in TASK_FILES if (directory / name).exists()]
    for extra in ("queue", "logs"):
        if (directory / extra).exists():
            targets.append(directory / extra)
    try:
        targets.extend(directory.glob("ownership_conflicts.json.corrupt*"))
        # 审查重置遗留的文本备份也随任务归档，不留在活动状态目录。
        targets.extend(directory.glob("review-text.*.bak"))
    except OSError:
        pass
    if not targets:
        return None
    # 去重并避免同一目标被重复移动。
    unique = []
    seen = set()
    for target in targets:
        key = str(target)
        if key not in seen:
            seen.add(key)
            unique.append(target)
    targets = unique
    archive = directory / "archive" / str(task_id)
    archive.mkdir(parents=True, exist_ok=True)
    for target in targets:
        destination = archive / target.name
        if destination.exists():
            destination = archive / ("%s.%d" % (target.name, int(time.time())))
        shutil.move(str(target), str(destination))
    return archive


def new_mode(root, kind, session_id, head):
    at = now()
    return {
        "schema_version": 1,
        "active": True,
        "kind": kind,
        "task_id": new_task_id(),
        "project_root": str(Path(root).resolve()),
        "session_id": session_id,
        "created_at": at,
        "updated_at": at,
        "expires_at": at + 12 * 3600,
        "baseline_head": head,
        "revision": 1,
    }


def read_mode(root):
    value = store(root).read(MODE)
    return value if isinstance(value, dict) else None


def write_mode(root, mode):
    ensure_state(root)
    mode["revision"] = int(mode.get("revision") or 0) + 1
    at = now()
    # 每次成功写状态都刷新空闲截止时间，避免 expires_at 变成固定总时长上限。
    mode["updated_at"] = at
    mode["expires_at"] = at + TTL_SECONDS
    store(root).write(MODE, mode)
    return mode


class ResumeError(ValueError):
    pass


def _read_existing_json(root, name):
    """缺失返回 None；存在但损坏或非对象时抛 ResumeError。"""
    path = Path(store(root).path(name))
    if not path.is_file():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ResumeError("%s is corrupt: %s" % (name, exc))
    if not isinstance(value, dict):
        raise ResumeError("%s is not an object" % name)
    return value


def resume_task(root, session_id, force=False, live_guard=None):
    """只切换 owner 会话，保留全部任务产物；不归档、不新建 task。"""
    if not isinstance(session_id, str) or not session_id.strip():
        raise ResumeError("resume requires a session id")
    with store(root).locked("state", timeout=5.0) as got:
        if not got:
            raise ResumeError("state is busy; retry")
        mode = read_mode(root)
        if not isinstance(mode, dict):
            raise ResumeError("no mode.json in this project")
        if (
            type(mode.get("schema_version")) is not int
            or mode.get("schema_version") != 1
        ):
            raise ResumeError("mode schema is invalid")
        root_value = mode.get("project_root")
        if not isinstance(root_value, str):
            raise ResumeError("mode project_root is invalid")
        try:
            same_root = Path(root_value).resolve() == Path(root).resolve()
        except (OSError, TypeError, ValueError):
            same_root = False
        if not same_root:
            raise ResumeError("mode belongs to another project")
        if mode.get("active") is not True:
            raise ResumeError("task is not active; use arm or a new task")
        # 先校验 JSON 可解析，同 owner no-op 也不能把损坏状态当成“缺失”。
        contract = _read_existing_json(root, CONTRACT)
        if (
            isinstance(contract, dict)
            and contract.get("task_id") not in (None, mode.get("task_id"))
        ):
            raise ResumeError("contract belongs to another task")
        tree_value = _read_existing_json(root, TREE)
        if (
            isinstance(tree_value, dict)
            and tree_value.get("task_id") not in (None, mode.get("task_id"))
        ):
            raise ResumeError("tree belongs to another task")
        owner = mode.get("session_id")
        if owner == session_id:
            return {"resumed": False, "mode": mode, "previous_session": owner}
        if owner and not force:
            raise ResumeError(
                "active task belongs to another session; pass --force"
            )
        if live_guard is not None and mode.get("kind") == "tree":
            live = live_guard()
            if live:
                raise ResumeError(
                    "live workers are still running (%s); stop the old "
                    "session or pass --allow-live-workers"
                    % ", ".join(str(item) for item in live)
                )
        mode["session_id"] = session_id
        mode["active"] = True
        write_mode(root, mode)
        return {
            "resumed": True,
            "mode": mode,
            "previous_session": owner,
        }


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


_HASH_EXCLUDED = (
    "hash",
    "confirmed_hash",
    "confirmed_at",
    "test_files_baseline",
    "phase",
    "red_evidence_id",
    "revision",
    "updated_at",
    "schema_version",
    "task_id",
    "baseline_head",
)


def contract_hash(contract):
    body = {k: v for k, v in contract.items() if k not in _HASH_EXCLUDED}
    return hashlib.sha256(canonical(body).encode("utf-8")).hexdigest()


def read_contract(root):
    value = store(root).read(CONTRACT)
    return value if isinstance(value, dict) else None


def write_contract(root, contract):
    ensure_state(root)
    contract["revision"] = int(contract.get("revision") or 0) + 1
    contract["updated_at"] = now()
    contract["hash"] = contract_hash(contract)
    store(root).write(CONTRACT, contract)
    return contract


def file_sha256(path):
    try:
        data = Path(path).read_bytes()
    except OSError:
        return None
    return hashlib.sha256(data).hexdigest()


def test_files_baseline(root, contract):
    out = {}
    for rel in contract.get("test_files", []):
        path = Path(root) / rel
        out[rel] = file_sha256(path)
    return out


def read_evidence(root):
    return store(root).read_lines(EVIDENCE)


def read_json(root, name):
    value = store(root).read(name)
    return value if isinstance(value, dict) else None


def status_summary(root, scan_fingerprint=True):
    """流程摘要；scan_fingerprint=False 时跳过全量工作树指纹扫描。"""
    mode = read_mode(root) or {}
    contract = read_contract(root) or {}
    evidence = read_evidence(root)
    counts = {"pass": 0, "fail": 0, "unknown": 0}
    for item in evidence:
        outcome = item.get("outcome")
        if outcome in counts:
            counts[outcome] += 1
    review_raw = read_json(root, REVIEW)
    review = review_raw or {}
    gate = read_json(root, GATE) or {}
    tree = read_json(root, TREE) or {}
    audit = read_json(root, AUDIT) or {}
    nodes = tree.get("nodes") if isinstance(tree.get("nodes"), list) else []
    node_counts = {}
    for node in nodes:
        if isinstance(node, dict):
            status = node.get("status", "unknown")
            if not isinstance(status, str) or not status:
                status = "unknown"
            node_counts[status] = node_counts.get(status, 0) + 1
    effective = is_active(
        mode, mode.get("session_id") if mode else None, project_root=root
    ) if mode else False
    # stage 表示流程阶段；phase 仍只表示契约阶段（init/red）。
    # Stop Hook 也会写 gate.json，因此只认通过且属于当前契约的产物。
    current_hash = contract.get("hash")
    # 与 report 一致：任务归属以契约为准，mode 只作兜底。
    task_id = contract.get("task_id") or mode.get("task_id")
    review_current = (
        review.get("task_id") == task_id
        and review.get("contract_hash") == current_hash
    )
    # 与 gate/report 一致：缺 review_required 键视为未要求审查。
    review_optional = not contract.get("review_required")
    # gate pass 必须对应同一轮审查包；重建 bundle 后应回到 review。
    review_ready = review_optional or (
        review_current
        and review.get("status") == "pass"
        and review.get("bundle_sha256") == gate.get("review_bundle_sha256")
    )
    # report 会把 review.json 变化判为 gate 过期，stage 需采用同一口径。
    review_sha = (
        hashlib.sha256(canonical(review_raw).encode("utf-8")).hexdigest()
        if isinstance(review_raw, dict)
        else None
    )
    # 仅在 gate 已通过且契约已确认时扫描工作树，避免普通 status 变慢。
    gate_passed = gate.get("result") == "pass"
    fingerprint_checked = False
    if scan_fingerprint and gate_passed and contract.get("confirmed_at"):
        try:
            current_fp = fingerprint.code_fingerprint(root)
            fingerprint_checked = True
        except Exception:
            current_fp = {}
    else:
        current_fp = {}
    # 与 report 一致：比较磁盘上的 review-bundle.md，而不只是 review.json 记录。
    bundle_sha = None
    if gate_passed:
        bundle_path = Path(store(root).path("review-bundle.md"))
        try:
            if bundle_path.is_file():
                bundle_sha = hashlib.sha256(bundle_path.read_bytes()).hexdigest()
        except OSError:
            bundle_sha = None
    fp_ok = current_fp.get("diff_sha256") is not None
    semantic = (
        audit.get("semantic") if isinstance(audit.get("semantic"), dict) else {}
    )
    semantic_ok = (
        mode.get("kind") != "tree"
        or (
            bool(semantic)
            and semantic.get("result") == "PASS"
            and semantic.get("stale") is False
            and semantic.get("contract_hash") == current_hash
        )
    )
    if scan_fingerprint:
        gate_current = (
            gate_passed
            and fp_ok
            and gate.get("task_id") == task_id
            and gate.get("contract_hash") == current_hash
            and gate.get("diff_sha256") == current_fp.get("diff_sha256")
            and gate.get("git_head") == current_fp.get("git_head")
            and gate.get("review_bundle_sha256") == bundle_sha
            and review_ready
            and gate.get("review_sha256") == review_sha
            and semantic_ok
        )
    else:
        # 不做工作树扫描时，只用廉价字段判断已落盘 gate 的阶段。
        gate_current = (
            gate_passed
            and gate.get("task_id") == task_id
            and gate.get("contract_hash") == current_hash
            and gate.get("review_bundle_sha256") == bundle_sha
            and review_ready
            and gate.get("review_sha256") == review_sha
            and semantic_ok
        )
    stage = None
    if contract:
        # 契约未确认时优先回到 contract；同草案 re-init 的哈希不变也适用。
        if not contract.get("confirmed_at"):
            stage = "contract"
        elif gate_current and Path(store(root).path(REPORT)).is_file():
            stage = "report"
        elif gate_current:
            stage = "gate"
        elif review_current:
            stage = "review"
        else:
            stage = "change"
    conflicts_raw = store(root).read(OWNERSHIP_CONFLICTS)
    conflict_items = (
        [item for item in conflicts_raw if isinstance(item, dict)]
        if isinstance(conflicts_raw, list)
        else []
    )
    conflict_paths = sorted(
        {str(item.get("path")) for item in conflict_items if item.get("path")}
    )
    return {
        "active": effective,
        "kind": mode.get("kind"),
        "task_id": mode.get("task_id"),
        "project_root": mode.get("project_root"),
        "session_id": mode.get("session_id"),
        "phase": contract.get("phase"),
        "stage": stage,
        "goal": contract.get("goal"),
        "allowed_paths": (
            len(contract.get("allowed_paths"))
            if isinstance(contract.get("allowed_paths"), list)
            else 0
        ),
        "test_commands": (
            len(contract.get("test_commands"))
            if isinstance(contract.get("test_commands"), list)
            else 0
        ),
        "test_command": (
            (contract.get("test_commands") or [None])[0]
            if isinstance(contract.get("test_commands"), list)
            else None
        ),
        "fingerprint_checked": fingerprint_checked,
        "evidence": counts,
        "ownership_conflicts": {
            "count": len(conflict_items),
            "paths": conflict_paths[:5],
        },
        "review": {
            "status": review.get("status"),
            "round": review.get("round"),
            "context_round": review.get("context_round"),
            "need_context": review.get("need_context", []),
        },
        "gate": {
            "result": gate.get("result"),
            "needs_user_decision": gate.get("needs_user_decision"),
        },
        "tree": {"nodes": len(nodes), "status": node_counts},
    }
