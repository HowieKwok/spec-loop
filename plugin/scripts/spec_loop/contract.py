"""P2a 契约：校验、init/confirm/set-red/show。"""

import json
import posixpath
import re
import time
from pathlib import Path, PurePosixPath

from . import state
from .mode import is_active

ACCEPTANCE_TYPES = {"positive", "negative", "boundary"}
VERIFICATION_MODES = {"test", "static", "manual"}
_SHELL = re.compile(r"[|;&<>`]|\$\(|\$\{|\$\(\(|[\r\n]")
_DRIVE = re.compile(r"^[A-Za-z]:")


class ContractError(ValueError):
    pass


def _text(value, name):
    if not isinstance(value, str) or not value.strip():
        raise ContractError("%s must be a non-empty string" % name)
    return value


def _list(value, name):
    if not isinstance(value, list):
        raise ContractError("%s must be a list" % name)
    return value


def _path(value, name, allow_glob=True):
    text = _text(value, name).strip().replace("\\", "/")
    if text.startswith("/") or text.startswith("//") or _DRIVE.match(text):
        raise ContractError("%s must be project-relative: %s" % (name, text))
    norm = posixpath.normpath(text)
    if norm in ("", ".", "..", "/", "*", "**", "**/*"):
        raise ContractError("%s is too broad: %s" % (name, text))
    parts = PurePosixPath(norm).parts
    if ".." in parts:
        raise ContractError("%s may not contain '..'" % name)
    folded = [part.casefold() for part in parts]
    if ".git" in folded:
        raise ContractError("%s may not include .git" % name)
    for i in range(len(folded) - 2):
        if folded[i : i + 3] == [".claude", "state", "spec-loop"]:
            raise ContractError("%s may not include spec-loop state" % name)
    if parts and parts[0] == "**":
        raise ContractError("%s may not start with '**'" % name)
    if not allow_glob and any(ch in norm for ch in "*?["):
        raise ContractError("%s may not use glob patterns" % name)
    return norm


def _forbidden(value, name):
    text = _text(value, name).strip().replace("\\", "/")
    norm = posixpath.normpath(text)
    if norm in ("", ".", "..", "/"):
        raise ContractError("%s is too broad: %s" % (name, text))
    if ".." in PurePosixPath(norm).parts:
        raise ContractError("%s may not contain '..'" % name)
    return norm


def check_path(value, name="path", allow_glob=True):
    """供 gate/tree 复用的项目内路径校验。"""
    return _path(value, name, allow_glob=allow_glob)


def validate(draft):
    if not isinstance(draft, dict):
        raise ContractError("contract draft must be a JSON object")
    goal = _text(draft.get("goal"), "goal")
    acceptance = _list(draft.get("acceptance"), "acceptance")
    if not 2 <= len(acceptance) <= 5:
        raise ContractError("acceptance must have 2-5 items")
    for i, item in enumerate(acceptance):
        if not isinstance(item, dict):
            raise ContractError("acceptance[%d] must be an object" % i)
        _text(item.get("id"), "acceptance[%d].id" % i)
        if item.get("type") not in ACCEPTANCE_TYPES:
            raise ContractError("acceptance[%d].type must be positive/negative/boundary" % i)
        _text(item.get("given"), "acceptance[%d].given" % i)
        _text(item.get("expect"), "acceptance[%d].expect" % i)

    must_not_break = _list(draft.get("must_not_break", []), "must_not_break")
    for i, item in enumerate(must_not_break):
        _text(item, "must_not_break[%d]" % i)

    allowed = [_path(p, "allowed_paths[%d]" % i) for i, p in enumerate(_list(draft.get("allowed_paths"), "allowed_paths"))]
    if not allowed:
        raise ContractError("allowed_paths may not be empty")
    forbidden = [
        _forbidden(p, "forbidden_paths[%d]" % i)
        for i, p in enumerate(_list(draft.get("forbidden_paths", []), "forbidden_paths"))
    ]

    commands = _list(draft.get("test_commands", []), "test_commands")
    for i, command in enumerate(commands):
        _text(command, "test_commands[%d]" % i)
        if _SHELL.search(command):
            raise ContractError("test_commands[%d] must be a single simple command" % i)

    test_files = [
        _path(item, "test_files[%d]" % i, allow_glob=False)
        for i, item in enumerate(_list(draft.get("test_files", []), "test_files"))
    ]

    may_change = draft.get("test_files_may_change", False)
    if not isinstance(may_change, bool):
        raise ContractError("test_files_may_change must be a boolean")
    reason = draft.get("test_files_reason", "")
    if may_change:
        _text(reason, "test_files_reason")

    red_required = draft.get("red_required", False)
    review_required = draft.get("review_required", True)
    if not isinstance(red_required, bool) or not isinstance(review_required, bool):
        raise ContractError("red_required/review_required must be booleans")
    mode = draft.get("verification_mode", "test")
    if mode not in VERIFICATION_MODES:
        raise ContractError("verification_mode must be test/static/manual")

    return {
        "goal": goal,
        "acceptance": acceptance,
        "must_not_break": must_not_break,
        "allowed_paths": allowed,
        "forbidden_paths": forbidden,
        "test_commands": commands,
        "test_files": test_files,
        "test_files_may_change": may_change,
        "test_files_reason": reason,
        "red_required": red_required,
        "red_evidence_id": None,
        "verification_mode": mode,
        "review_required": review_required,
    }


def _locked(root):
    store = state.store(root)
    return store.locked("state", timeout=5.0)


def init(root, draft):
    _require_active(root)
    clean = validate(draft)
    with _locked(root) as got:
        if not got:
            raise ContractError("state is busy; retry")
        mode = _require_active(root)
        clean["schema_version"] = 1
        clean["task_id"] = mode.get("task_id")
        clean["phase"] = "init"
        clean["confirmed_at"] = None
        clean["confirmed_hash"] = None
        clean["red_evidence_id"] = None
        clean["test_files_baseline"] = {}
        clean["baseline_head"] = mode.get("baseline_head")
        return state.write_contract(root, clean)


def _require_active(root):
    mode = state.read_mode(root)
    if not is_active(mode, mode.get("session_id") if mode else None, project_root=root):
        raise ContractError("spec-loop is not active in this project")
    return mode


def _same_task(contract, mode):
    if contract.get("task_id") != mode.get("task_id"):
        raise ContractError("contract belongs to another task; re-run contract init")


def confirm(root, yes=False):
    if not yes:
        raise ContractError("contract confirm requires --yes after user confirmation")
    _require_active(root)
    with _locked(root) as got:
        if not got:
            raise ContractError("state is busy; retry")
        mode = _require_active(root)
        contract = state.read_contract(root)
        if not contract:
            raise ContractError("contract.json not found; run contract init first")
        _same_task(contract, mode)
        if contract.get("confirmed_at") is not None:
            raise ContractError("contract is already confirmed")
        contract["confirmed_at"] = time.time()
        contract["test_files_baseline"] = state.test_files_baseline(root, contract)
        contract["phase"] = "red"
        contract["confirmed_hash"] = state.contract_hash(contract)
        return state.write_contract(root, contract)


def set_red(root, evidence_id):
    _require_active(root)
    with _locked(root) as got:
        if not got:
            raise ContractError("state is busy; retry")
        mode = _require_active(root)
        contract = state.read_contract(root)
        if not contract:
            raise ContractError("contract.json not found")
        _same_task(contract, mode)
        if not contract.get("confirmed_at"):
            raise ContractError("contract must be confirmed before set-red")
        found = None
        for item in state.read_evidence(root):
            if item.get("id") == evidence_id:
                found = item
                break
        if found is None:
            raise ContractError("evidence not found: %s" % evidence_id)
        if found.get("outcome") != "fail":
            raise ContractError("red evidence must have outcome=fail")
        contract["red_evidence_id"] = evidence_id
        return state.write_contract(root, contract)


def load_draft(path=None, text=None):
    if path:
        try:
            raw = Path(path).read_text(encoding="utf-8")
        except OSError as exc:
            raise ContractError("cannot read draft: %s" % exc)
    else:
        raw = text or ""
    try:
        value = json.loads(raw)
    except ValueError as exc:
        raise ContractError("draft is not valid JSON: %s" % exc)
    return value
