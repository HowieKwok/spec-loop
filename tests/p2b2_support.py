"""P2b2 测试夹具：临时 git 标记、任务状态、证据与 review。"""

import hashlib
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugin" / "scripts"))

from spec_loop import contract as contract_mod  # noqa: E402
from spec_loop import state  # noqa: E402
from spec_loop.paths import state_dir  # noqa: E402


def make_repo(root):
    """只造最小 .git 标记；git 读取由测试 patch。"""
    (root / ".git").mkdir(parents=True, exist_ok=True)
    (root / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (root / ".git" / "info").mkdir(exist_ok=True)


def draft(
    *,
    allowed=("plugin/**",),
    forbidden=(),
    test_commands=("pytest",),
    verification_mode="test",
    review_required=True,
    red_required=False,
    acceptance=None,
    test_files=(),
    test_files_may_change=False,
):
    return {
        "goal": "P2b2 test",
        "acceptance": acceptance
        or [
            {"id": "A1", "type": "positive", "given": "g1", "expect": "e1"},
            {"id": "A2", "type": "negative", "given": "g2", "expect": "e2"},
        ],
        "must_not_break": [],
        "allowed_paths": list(allowed),
        "forbidden_paths": list(forbidden),
        "test_commands": list(test_commands),
        "test_files": list(test_files),
        "test_files_may_change": test_files_may_change,
        "test_files_reason": "test" if test_files_may_change else "",
        "red_required": red_required,
        "verification_mode": verification_mode,
        "review_required": review_required,
    }


def setup_task(
    root,
    *,
    kind="change",
    allowed=("plugin/**",),
    forbidden=(),
    test_commands=("pytest",),
    verification_mode="test",
    review_required=True,
    red_required=False,
    acceptance=None,
    entries=None,
    files=None,
    fp_sha="fp",
    head="head1",
    review_status="pass",
    bundle_text="# Review Bundle\n\n## 需求\n\nx\n",
    evidence=None,
    test_files=(),
    test_files_may_change=False,
):
    """建立 active mode、confirmed 契约、bundle/review 与证据。"""
    make_repo(root)
    for rel in test_files:
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("original\n", encoding="utf-8")
    mode = state.new_mode(root, kind, "s", head)
    state.write_mode(root, mode)
    value = contract_mod.validate(
        draft(
            allowed=allowed,
            forbidden=forbidden,
            test_commands=test_commands,
            verification_mode=verification_mode,
            review_required=review_required,
            red_required=red_required,
            acceptance=acceptance,
            test_files=test_files,
            test_files_may_change=test_files_may_change,
        )
    )
    value.update(
        {
            "schema_version": 1,
            "task_id": mode["task_id"],
            "phase": "red",
            "confirmed_at": time.time(),
            "baseline_head": head,
        }
    )
    value["test_files_baseline"] = state.test_files_baseline(root, value)
    value["confirmed_hash"] = state.contract_hash(value)
    state.write_contract(root, value)

    bundle_sha = None
    if bundle_text is not None:
        bundle_path = state_dir(root) / "review-bundle.md"
        bundle_path.write_text(bundle_text, encoding="utf-8")
        bundle_sha = hashlib.sha256(bundle_path.read_bytes()).hexdigest()

    if review_status is not None and bundle_sha is not None:
        verdict = "PASS" if review_status == "pass" else (
            "BLOCK" if review_status in ("block", "need_context", "escalated") else None
        )
        blockers = 0
        if review_status in ("block", "escalated"):
            blockers = 1
        state.store(root).write(
            state.REVIEW,
            {
                "schema_version": 1,
                "task_id": mode["task_id"],
                "contract_hash": value.get("hash"),
                "round": 1,
                "context_round": 0,
                "bundle_sha256": bundle_sha,
                "diff_sha256": fp_sha,
                "verdict": verdict,
                "blockers": blockers,
                "status": review_status,
                "read_files": None,
                "bundle_bytes": len(bundle_text.encode("utf-8")),
                "need_context": ["x.py"] if review_status == "need_context" else [],
                "large_bundle": False,
            },
        )

    if evidence is None:
        now = time.time()
        if verification_mode == "test":
            evidence = [
                {
                    "id": "e%d" % (i + 1),
                    "kind": "test",
                    "test_id": command,
                    "command": command,
                    "outcome": "pass",
                    "diff_sha256": fp_sha,
                    "git_head": head,
                    "timestamp": now,
                    "output_summary": "ok",
                }
                for i, command in enumerate(test_commands)
            ]
        else:
            evidence = [
                {
                    "id": "e1",
                    "kind": "check",
                    "test_id": "check",
                    "command": "manual",
                    "outcome": "pass",
                    "diff_sha256": fp_sha,
                    "git_head": head,
                    "timestamp": now,
                    "output_summary": "checked",
                }
            ]
    for item in evidence:
        state.store(root).append(state.EVIDENCE, item)

    return mode, value, {
        "diff_sha256": fp_sha,
        "git_head": head,
        "files": files or {},
        "entries": entries or [],
    }


def write_review(root, **overrides):
    review = state.read_json(root, state.REVIEW) or {
        "schema_version": 1,
        "round": 1,
        "context_round": 0,
        "read_files": None,
        "need_context": [],
        "large_bundle": False,
    }
    review.update(overrides)
    state.store(root).write(state.REVIEW, review)
    return review


def append_evidence(root, **overrides):
    item = {
        "id": "e-extra",
        "kind": "test",
        "test_id": "pytest",
        "command": "pytest",
        "outcome": "pass",
        "diff_sha256": "fp",
        "git_head": "head1",
        "timestamp": time.time(),
        "output_summary": "ok",
    }
    item.update(overrides)
    state.store(root).append(state.EVIDENCE, item)
    return item
