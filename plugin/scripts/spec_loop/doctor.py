"""P2a doctor：环境、状态、exclude、代理与 launcher 检查。"""

import json
import os
import shutil
import sys
from pathlib import Path

from . import gitread, paths, state
from .common import error_log_path, state_root
from .mode import is_active


def _check(check_id, status, detail):
    return {"id": check_id, "status": status, "detail": detail}


def _tail(path, lines=6):
    try:
        data = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    return data[-lines:]


def run(cwd, env=None):
    env = os.environ if env is None else env
    checks = []

    checks.append(
        _check("python", "ok" if sys.version_info >= (3, 10) else "fail", sys.version.split()[0])
    )

    root = state_root(env)
    try:
        Path(root).mkdir(parents=True, exist_ok=True)
        test = Path(root, ".write-test")
        test.write_text("x", encoding="utf-8")
        test.unlink()
        checks.append(_check("state_root", "ok", root))
    except OSError as exc:
        checks.append(_check("state_root", "fail", "%s: %s" % (root, exc)))

    project = None
    try:
        project = gitread.toplevel(cwd)
    except Exception:
        project = paths.find_git_root(cwd)

    if project:
        mode_file = paths.state_dir(project) / "mode.json"
        mode = None
        if mode_file.exists():
            try:
                mode = json.loads(mode_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                checks.append(_check("mode", "fail", "mode.json is not valid JSON"))
                mode = None
        if not mode_file.exists():
            checks.append(_check("mode", "info", "no mode.json"))
        elif mode is not None:
            if not isinstance(mode, dict):
                checks.append(_check("mode", "fail", "mode.json is not an object"))
            elif not isinstance(mode.get("active"), bool):
                checks.append(_check("mode", "fail", "active must be a boolean"))
            elif mode.get("active") is not True:
                checks.append(_check("mode", "info", "inactive"))
            elif not is_active(mode, mode.get("session_id"), project_root=project):
                checks.append(_check("mode", "fail", "mode schema/project/expiry invalid"))
            else:
                checks.append(_check("mode", "ok", "active task=%s" % mode.get("task_id")))

        contract_file = paths.state_dir(project) / "contract.json"
        contract = None
        if contract_file.exists():
            try:
                contract = json.loads(contract_file.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                checks.append(_check("contract", "fail", "contract.json is not valid JSON"))
                contract = None
        if not contract_file.exists():
            checks.append(_check("contract", "info", "no contract.json"))
        elif contract is not None:
            if not isinstance(contract, dict):
                checks.append(_check("contract", "fail", "contract.json is not an object"))
            elif type(contract.get("schema_version")) is not int or contract["schema_version"] != 1:
                checks.append(_check("contract", "fail", "schema_version != 1"))
            elif not all(contract.get(k) for k in ("goal", "task_id", "hash")):
                checks.append(_check("contract", "fail", "missing goal/task_id/hash"))
            elif state.contract_hash(contract) != contract.get("hash"):
                checks.append(_check("contract", "fail", "hash mismatch"))
            elif contract.get("confirmed_hash") and contract["confirmed_hash"] != contract["hash"]:
                checks.append(_check("contract", "fail", "confirmed_hash mismatch"))
            else:
                checks.append(_check("contract", "ok", "hash=%s" % str(contract.get("hash"))[:12]))

        exclude = paths.exclude_path(project)
        if exclude is None:
            checks.append(_check("exclude", "warn", "git info/exclude not found"))
        else:
            try:
                text = exclude.read_text(encoding="utf-8", errors="replace")
            except OSError:
                text = ""
            lines = [line.strip() for line in text.splitlines()]
            begins = [i for i, line in enumerate(lines) if line == paths.BEGIN]
            ends = [i for i, line in enumerate(lines) if line == paths.END]
            complete = (
                len(begins) == 1
                and len(ends) == 1
                and begins[0] < ends[0]
                and any(line == paths.EXCLUDE_RULE for line in lines[begins[0] + 1 : ends[0]])
            )
            checks.append(_check("exclude", "ok" if complete else "fail", str(exclude)))

        legacy = [
            project / ".claude" / "state" / "contract.json",
            project / ".claude" / "state" / "evidence.json",
            project / ".claude" / "state" / "review-bundle.md",
            project / ".claude" / "state" / "evidence" / "red.log",
        ]
        present = [str(p) for p in legacy if p.exists()]
        checks.append(
            _check("legacy_state", "warn" if present else "ok", "old state: %s" % present if present else "none")
        )
    else:
        checks.append(_check("project", "warn", "not a git worktree"))

    plugin_root = Path(__file__).resolve().parents[2]
    agents = ["adversarial-reviewer.md", "tree-worker.md", "tree-auditor.md"]
    missing = [name for name in agents if not (plugin_root / "agents" / name).is_file()]
    checks.append(
        _check("agents", "ok" if not missing else "fail", "missing: %s" % missing if missing else "3 agents")
    )

    old = [
        Path.home() / ".claude" / "skills" / "trusted-change" / "SKILL.md",
        Path.home() / ".claude" / "skills" / "preflight" / "SKILL.md",
    ]
    present = [str(p) for p in old if p.is_file()]
    checks.append(
        _check("old_skills", "warn" if present else "ok", "duplicate: %s" % present if present else "none")
    )

    launchers = [
        Path.home() / ".claude" / "spec-loop" / "bin" / "spec-loop",
        Path.home() / ".claude" / "spec-loop" / "bin" / "spec-loop.cmd",
    ]
    found = next((str(p) for p in launchers if p.is_file()), shutil.which("spec-loop") or "")
    checks.append(_check("launcher", "ok" if found else "warn", found or "not installed"))

    logs = error_log_path(env)
    tail = _tail(logs)
    checks.append(
        _check("errors_log", "info", "none" if not tail else " | ".join(tail[-6:]))
    )

    ok = all(item["status"] != "fail" for item in checks)
    return {"ok": ok, "checks": checks}
