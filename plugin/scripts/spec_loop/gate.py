"""P2b2 交付门禁：确定性检查与 gate.json。"""

import hashlib
import time
from pathlib import Path

from . import contract as contract_mod
from . import fingerprint, scope, state, tree as tree_mod
from .mode import is_active


class GateError(ValueError):
    pass


def _check(check_id, status, detail):
    return {"id": check_id, "status": status, "detail": detail}


def _gate_status(checks):
    return "fail" if any(item["status"] == "fail" for item in checks) else "pass"


def _latest_test(items, command):
    found = None
    for item in items:
        if item.get("command") == command:
            found = item
    return found


def _review_bundle_sha(root):
    path = Path(state.state_dir(root)) / "review-bundle.md"
    if not path.is_file():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def evaluate(root, mode, contract_value, fp, review, items, tree_value, audit_value,
             session_id=None):
    checks = []

    def add(check_id, ok, detail, skip=False):
        status = "skip" if skip else ("pass" if ok else "fail")
        checks.append(_check(check_id, status, detail))

    add(
        "mode",
        is_active(
            mode,
            session_id or (mode or {}).get("session_id"),
            project_root=root,
        ),
        "mode is active for this project/session",
    )

    contract_errors = []
    if not contract_value:
        contract_errors.append("contract.json missing")
    else:
        if not contract_value.get("confirmed_at"):
            contract_errors.append("contract is not confirmed")
        if contract_value.get("task_id") != (mode or {}).get("task_id"):
            contract_errors.append("contract belongs to another task")
        if (
            type(contract_value.get("schema_version")) is not int
            or contract_value.get("schema_version") != 1
        ):
            contract_errors.append("contract schema_version != 1")
        if contract_value.get("hash") != state.contract_hash(contract_value):
            contract_errors.append("contract hash mismatch")
        if contract_value.get("confirmed_hash") != contract_value.get("hash"):
            contract_errors.append("contract confirmed_hash mismatch")
        try:
            contract_mod.validate(contract_value)
        except ValueError as exc:
            contract_errors.append(str(exc))
    contract_ok = bool(contract_value) and not contract_errors
    add("contract", contract_ok, "; ".join(contract_errors) or "hash confirmed")

    baseline = (mode or {}).get("baseline_head")
    current_head = fp.get("git_head")
    if not baseline:
        add("head", False, "mode.baseline_head missing")
    elif baseline != current_head:
        add("head", False, "HEAD changed: %s -> %s" % (baseline, current_head))
    else:
        add("head", True, "HEAD unchanged")

    scope_problems = []
    if not contract_ok:
        add("scope", False, "contract.json missing or invalid")
    else:
        allowed = contract_value.get("allowed_paths") or []
        forbidden = contract_value.get("forbidden_paths") or []
        for entry in fp.get("entries") or []:
            for path in (entry.get("path"), entry.get("old")):
                if not path or fingerprint.is_state_path(path) or scope.is_state_path(path):
                    continue
                if scope.matches_any(forbidden, path):
                    scope_problems.append("forbidden: %s" % path)
                elif not scope.matches_any(allowed, path):
                    scope_problems.append("outside allowed_paths: %s" % path)
        detail = "changed paths within scope"
        if scope_problems:
            detail = "; ".join(scope_problems[:3])
            detail += " | allowed: %s" % ", ".join(allowed[:3])
        add("scope", not scope_problems, detail)

    if not contract_ok:
        add("red", False, "contract.json missing or invalid")
    elif not contract_value.get("red_required"):
        add("red", True, "red evidence not required", skip=True)
    else:
        red_id = contract_value.get("red_evidence_id")
        if not isinstance(red_id, str) or not red_id.strip():
            add("red", False, "red_evidence_id is not set")
        else:
            red = next((item for item in items if item.get("id") == red_id), None)
            edit_items = [item for item in items if item.get("kind") == "edit"]
            if not red:
                add("red", False, "red evidence missing: %s" % red_id)
            elif red.get("outcome") != "fail":
                add("red", False, "red evidence is not fail: %s" % red.get("outcome"))
            elif not edit_items:
                add("red", False, "no edit evidence; cannot prove red before edits")
            else:
                try:
                    red_ts = float(red.get("timestamp"))
                    edit_ts = min(float(item.get("timestamp")) for item in edit_items)
                except (TypeError, ValueError, OverflowError):
                    add("red", False, "evidence timestamp missing; cannot order red")
                else:
                    add(
                        "red",
                        red_ts <= edit_ts,
                        "red_ts=%.0f edit_ts=%.0f" % (red_ts, edit_ts)
                        if red_ts <= edit_ts
                        else "red evidence is later than first edit",
                    )

    if not contract_ok:
        add("test_files", False, "contract.json missing or invalid")
    elif contract_value.get("test_files_may_change"):
        add("test_files", True, "test_files_may_change=true", skip=True)
    elif not contract_value.get("test_files"):
        add("test_files", True, "no frozen test files", skip=True)
    else:
        baseline_files = contract_value.get("test_files_baseline") or {}
        current_files = state.test_files_baseline(root, contract_value)
        changed = [
            rel
            for rel in contract_value.get("test_files", [])
            if baseline_files.get(rel) != current_files.get(rel)
        ]
        add("test_files", not changed, "changed: %s" % ", ".join(changed) if changed else "baseline unchanged")

    test_problems = []
    test_detail = ""
    if not contract_ok:
        add("tests", False, "contract.json missing or invalid")
    else:
        verification = contract_value.get("verification_mode", "test")
        if verification == "test":
            commands = contract_value.get("test_commands") or []
            if not commands:
                test_problems.append("no test_commands")
            for command in commands:
                item = _latest_test(items, command)
                if not item:
                    test_problems.append("%s: missing" % command)
                elif item.get("kind") != "test":
                    test_problems.append("%s: kind=%s" % (command, item.get("kind")))
                elif item.get("outcome") != "pass":
                    test_problems.append("%s: %s" % (command, item.get("outcome")))
                elif item.get("diff_sha256") != fp.get("diff_sha256"):
                    test_problems.append("%s: stale fingerprint" % command)
                else:
                    test_detail += "%s=%s; " % (command, item.get("id"))
        else:
            # 只认最新一条 check 证据：后续 fail/unknown 不得被更早的 pass 掩盖。
            check_items = [
                item for item in items if item.get("kind") == "check"
            ]
            latest = check_items[-1] if check_items else None
            if latest is None:
                test_problems.append(
                    "no check evidence; run spec-loop evidence record --kind check"
                )
            elif latest.get("outcome") != "pass":
                test_problems.append(
                    "latest check outcome=%s" % latest.get("outcome")
                )
            elif latest.get("diff_sha256") != fp.get("diff_sha256"):
                test_problems.append("latest check has stale fingerprint")
            elif not str(latest.get("output_summary") or "").strip():
                test_problems.append("latest check has empty summary")
            else:
                test_detail = "check evidence: %s" % latest.get("id")
        add(
            "tests",
            not test_problems,
            "; ".join(test_problems) if test_problems else (test_detail or "tests pass"),
        )

    review_problems = []
    if not contract_ok:
        add("review", False, "contract.json missing or invalid")
    elif not contract_value.get("review_required"):
        add("review", True, "review not required", skip=True)
    else:
        if not review:
            review_problems.append("review.json missing")
        else:
            if review.get("schema_version") != 1:
                review_problems.append("review schema_version != 1")
            if review.get("task_id") != (mode or {}).get("task_id"):
                review_problems.append("review belongs to another task")
            if review.get("contract_hash") != contract_value.get("hash"):
                review_problems.append("review contract_hash mismatch")
            if review.get("status") != "pass":
                review_problems.append("status=%s" % review.get("status"))
            if review.get("verdict") != "PASS":
                review_problems.append("verdict=%s" % review.get("verdict"))
            try:
                blockers = int(review.get("blockers") or 0)
            except (TypeError, ValueError, OverflowError):
                blockers = 1
                review_problems.append("blockers is invalid")
            if blockers != 0:
                review_problems.append("blockers=%d" % blockers)
            bundle_sha = _review_bundle_sha(root)
            if bundle_sha is None:
                review_problems.append("review-bundle.md missing")
            elif review.get("bundle_sha256") != bundle_sha:
                review_problems.append("bundle_sha256 mismatch")
            if review.get("diff_sha256") != fp.get("diff_sha256"):
                review_problems.append("diff_sha256 mismatch")
        detail = "review PASS with current bundle/fingerprint"
        if review_problems:
            detail = "; ".join(review_problems)
        elif review and review.get("large_bundle"):
            detail += " (large_bundle)"
        add("review", not review_problems, detail)

    if (mode or {}).get("kind") != "tree":
        add("tree", True, "not a tree task", skip=True)
    elif not contract_ok:
        add("tree", False, "contract.json missing or invalid")
    elif not tree_value:
        add("tree", False, "tree.json missing")
    elif not audit_value:
        add("tree", False, "audit.json missing; run tree audit")
    elif tree_value.get("task_id") != (mode or {}).get("task_id"):
        add("tree", False, "tree belongs to another task")
    elif audit_value.get("task_id") != (mode or {}).get("task_id"):
        add("tree", False, "audit belongs to another task")
    elif audit_value.get("result") != "pass":
        add("tree", False, "audit result=%s" % audit_value.get("result"))
    else:
        expected = hashlib.sha256(
            state.canonical(tree_value).encode("utf-8")
        ).hexdigest()
        checks_field = (
            "checks_tree_sha256"
            if audit_value.get("checks_tree_sha256")
            else "tree_sha256"
        )
        checks_sha = audit_value.get(checks_field)
        semantic = audit_value.get("semantic")
        if checks_sha != expected:
            add("tree", False, "audit %s is stale" % checks_field)
        elif not isinstance(semantic, dict):
            add(
                "tree",
                False,
                "audit.semantic missing; run tree audit, then tree-auditor",
            )
        elif semantic.get("result") != "PASS":
            add(
                "tree",
                False,
                "audit semantic result=%s" % semantic.get("result"),
            )
        elif semantic.get("stale") is None:
            add("tree", False, "audit semantic stale flag missing")
        elif semantic.get("stale") is not False:
            add("tree", False, "audit semantic is stale")
        elif semantic.get("tree_sha256") != expected:
            add("tree", False, "audit semantic tree hash is stale")
        elif not semantic.get("contract_hash"):
            add(
                "tree",
                False,
                "audit semantic contract_hash missing; run tree-auditor",
            )
        elif semantic.get("contract_hash") != contract_value.get("hash"):
            add(
                "tree",
                False,
                "audit semantic contract_hash mismatch; run tree-auditor",
            )
        else:
            try:
                tree_checks, findings = tree_mod.checks(
                    tree_value, contract_value, items, include_evidence=True
                )
            except Exception as exc:
                add("tree", False, "tree checks crashed: %s" % exc)
            else:
                failed = [item for item in tree_checks if item["status"] == "fail"]
                add(
                    "tree",
                    not failed,
                    "; ".join(findings) if failed else "tree audit pass and hash current",
                )

    return checks


def _evaluate(root, session_id=None):
    """读取状态并执行 evaluate；不写任何文件。"""
    mode = state.read_mode(root)
    if not is_active(
        mode,
        session_id or (mode or {}).get("session_id"),
        project_root=root,
    ):
        raise GateError("spec-loop is not active in this project")
    contract_value = None
    review = None
    tree_value = None
    audit_value = None
    items = []
    fp = {}
    try:
        contract_value = state.read_contract(root)
        review = state.read_json(root, state.REVIEW)
        tree_value = state.read_json(root, state.TREE)
        audit_value = state.read_json(root, state.AUDIT)
        items = state.read_evidence(root)
        fp = fingerprint.code_fingerprint(root)
        checks = evaluate(
            root,
            mode,
            contract_value,
            fp,
            review,
            items,
            tree_value,
            audit_value,
            session_id=session_id,
        )
    except Exception as exc:
        checks = [_check("gate", "fail", "gate evaluation crashed: %s" % exc)]
    failed = [item for item in checks if item["status"] == "fail"]
    reason = ""
    if failed:
        reason = "; ".join(
            "%s: %s" % (item["id"], item["detail"]) for item in failed[:2]
        )[:400]
    return {
        "mode": mode,
        "contract": contract_value,
        "review": review,
        "tree": tree_value,
        "audit": audit_value,
        "fp": fp,
        "checks": checks,
        "reason": reason,
    }


def _run_locked(root, session_id=None):
    data = _evaluate(root, session_id)
    mode = data["mode"]
    contract_value = data["contract"]
    review = data["review"]
    tree_value = data["tree"]
    audit_value = data["audit"]
    fp = data["fp"]
    checks = data["checks"]
    reason = data["reason"]
    old = state.read_json(root, state.GATE) or {}
    passed = _gate_status(checks) == "pass"
    try:
        review_bundle_sha = _review_bundle_sha(root)
    except Exception:
        review_bundle_sha = None
    gate = {
        "schema_version": 1,
        "task_id": (mode or {}).get("task_id"),
        "kind": (mode or {}).get("kind"),
        "result": "pass" if passed else "fail",
        "checks": checks,
        "reason": reason,
        "needs_user_decision": False if passed else bool(old.get("needs_user_decision")),
        "blocked": None if passed else old.get("blocked"),
        "diff_sha256": fp.get("diff_sha256"),
        "git_head": fp.get("git_head"),
        "contract_hash": (
            contract_value.get("hash") if isinstance(contract_value, dict) else None
        ),
        "review_bundle_sha256": review_bundle_sha,
        "review_sha256": (
            hashlib.sha256(state.canonical(review).encode("utf-8")).hexdigest()
            if isinstance(review, dict)
            else None
        ),
        "tree_sha256": (
            hashlib.sha256(state.canonical(tree_value).encode("utf-8")).hexdigest()
            if isinstance(tree_value, dict)
            else None
        ),
        "audit_sha256": (
            hashlib.sha256(state.canonical(audit_value).encode("utf-8")).hexdigest()
            if isinstance(audit_value, dict)
            else None
        ),
        "updated_at": time.time(),
        "revision": int(old.get("revision") or 0) + 1,
    }
    state.store(root).write(state.GATE, gate)
    return gate


def check(root, session_id=None):
    """只读门禁评估：与 gate 同判定，不写 gate.json。"""
    data = _evaluate(root, session_id)
    mode = data["mode"]
    fp = data["fp"]
    contract_value = data["contract"]
    checks = data["checks"]
    return {
        "schema_version": 1,
        "task_id": (mode or {}).get("task_id"),
        "kind": (mode or {}).get("kind"),
        "result": _gate_status(checks),
        "checks": checks,
        "reason": data["reason"],
        "diff_sha256": fp.get("diff_sha256"),
        "git_head": fp.get("git_head"),
        "contract_hash": (
            contract_value.get("hash") if isinstance(contract_value, dict) else None
        ),
        "read_only": True,
    }


def run(root, session_id=None, locked=False):
    mode = state.read_mode(root)
    if not mode:
        raise GateError("spec-loop is not active in this project")
    if not is_active(
        mode,
        session_id or mode.get("session_id"),
        project_root=root,
    ):
        raise GateError("spec-loop is not active in this project")
    if locked:
        return _run_locked(root, session_id)
    with state.store(root).locked("state", timeout=10.0) as got:
        if not got:
            raise GateError("state is busy; retry")
        return _run_locked(root, session_id)


def show(root):
    gate = state.read_json(root, state.GATE)
    if not gate:
        raise GateError("gate.json not found; run spec-loop gate first")
    return gate
