"""P2a CLI：arm/off/clean/status/doctor 与 contract。"""

import argparse
import json
import os
import shutil
import sys
from pathlib import Path

from . import bundle as bundle_mod
from . import common, contract, doctor, evidence as evidence_mod, gitread, paths
from . import gate as gate_mod
from . import report as report_mod
from . import review as review_mod
from . import state
from . import tree as tree_mod


class CliError(RuntimeError):
    pass


def _project(cwd, required=True):
    try:
        return gitread.toplevel(cwd)
    except Exception:
        root = paths.find_git_root(cwd)
        if root is not None:
            return root
        if required:
            raise CliError("not a git worktree: %s" % cwd)
        return None


def _print(stdout, obj):
    stdout.write(json.dumps(obj, ensure_ascii=False, indent=2) + "\n")
    stdout.flush()


def _goal(args):
    if args.goal:
        return args.goal
    if args.goal_file:
        try:
            return Path(args.goal_file).read_text(encoding="utf-8")
        except OSError as exc:
            raise CliError("cannot read --goal-file: %s" % exc)
    raise CliError("arm requires --goal or --goal-file")


def _legacy_state(root):
    paths_to_check = [
        root / ".claude" / "state" / "contract.json",
        root / ".claude" / "state" / "evidence.json",
        root / ".claude" / "state" / "review-bundle.md",
        root / ".claude" / "state" / "evidence" / "red.log",
    ]
    return [str(p) for p in paths_to_check if p.exists()]


def cmd_arm(args, env, stdout):
    cwd = args.cwd or os.getcwd()
    root = _project(cwd)
    head = gitread.head(root)
    dirty = gitread.status_lines(root)
    if dirty and not args.allow_dirty:
        raise CliError("worktree is dirty; commit/stash or pass --allow-dirty")
    goal = _goal(args).strip()
    if not goal:
        raise CliError("goal may not be empty")
    session = args.session or env.get("CLAUDE_CODE_SESSION_ID") or None
    store = state.store(root)
    with store.locked("state", timeout=5.0) as got:
        if not got:
            raise CliError("state is busy; retry")
        existing = state.read_mode(root)
        if existing and existing.get("active") and not args.takeover:
            raise CliError("an active task already exists; pass --takeover to replace")
        state.archive_task(root)
        state.ensure_state(root)
        paths.ensure_exclude(root)
        state.write_requirement(root, goal + "\n")
        mode = state.new_mode(root, args.kind, session, head)
        if dirty:
            mode["baseline_dirty"] = dirty
        legacy = _legacy_state(root)
        if legacy:
            mode["legacy_state"] = legacy
        state.write_mode(root, mode)
    _print(stdout, mode if args.json else {"armed": True, "task_id": mode["task_id"], "active": True})
    return 0


def cmd_off(args, env, stdout):
    root = _project(args.cwd or os.getcwd())
    if not state.read_mode(root):
        raise CliError("no mode.json in this project")
    with state.store(root).locked("state", timeout=5.0) as got:
        if not got:
            raise CliError("state is busy; retry")
        mode = state.read_mode(root)
        if not mode:
            raise CliError("no mode.json in this project")
        mode["active"] = False
        state.write_mode(root, mode)
    _print(stdout, {"active": False, "task_id": mode.get("task_id")})
    return 0


def cmd_resume(args, env, stdout):
    root = _project(args.cwd or os.getcwd())
    session = args.session or env.get("CLAUDE_CODE_SESSION_ID")
    # live 探测必须在 resume 的 state 锁内执行，避免检查与切换之间的 claim 竞态。
    guard = (
        None
        if args.allow_live_workers
        else (lambda: tree_mod.live_workers(root))
    )
    result = state.resume_task(
        root, session, force=args.force, live_guard=guard
    )
    mode = result["mode"]
    reclaim = None
    if mode.get("kind") == "tree":
        tree_path = paths.state_dir(root) / state.TREE
        if not tree_path.is_file():
            reclaim = {
                "reclaimed": [],
                "agents": [],
                "count": 0,
                "skipped": "tree.json not found",
            }
        else:
            try:
                reclaim = tree_mod.reclaim(root, session_id=session)
            except Exception as exc:
                reclaim = {
                    "error": "%s: %s" % (type(exc).__name__, exc)
                }
    payload = {
        "resumed": result["resumed"],
        "task_id": mode.get("task_id"),
        "session_id": mode.get("session_id"),
        "previous_session": result.get("previous_session"),
        "kind": mode.get("kind"),
        "reclaim": reclaim,
    }
    if args.json:
        _print(stdout, payload)
    else:
        stdout.write(
            "resumed=%s task=%s session=%s previous=%s kind=%s\n"
            % (
                payload["resumed"],
                payload["task_id"],
                payload["session_id"],
                payload["previous_session"],
                payload["kind"],
            )
        )
        if reclaim is not None:
            if reclaim.get("skipped"):
                stdout.write("reclaim skipped: %s\n" % reclaim["skipped"])
            else:
                stdout.write(
                    "reclaimed: %s\n"
                    % (
                        ", ".join(reclaim.get("reclaimed") or [])
                        or "(none)"
                    )
                )
            if reclaim.get("error"):
                stdout.write("reclaim error: %s\n" % reclaim["error"])
        stdout.flush()
    return 1 if reclaim and reclaim.get("error") else 0


def cmd_clean(args, env, stdout):
    root = _project(args.cwd or os.getcwd())
    mode = state.read_mode(root)
    if mode and mode.get("active") and not args.force:
        raise CliError("task is active; pass --force to clean")
    directory = paths.state_dir(root)
    if not args.yes:
        stdout.write("would remove %s (pass --yes)\n" % directory)
        stdout.flush()
        return 1
    if directory.exists():
        shutil.rmtree(directory)
    removed_exclude = False
    if args.remove_exclude:
        removed_exclude = paths.remove_exclude(root)
    _print(stdout, {"removed": str(directory), "remove_exclude": removed_exclude})
    return 0 if (not args.remove_exclude or removed_exclude) else 1


def cmd_status(args, env, stdout):
    root = paths.find_git_root(args.cwd or os.getcwd())
    if root is None:
        summary = {
            "active": False,
            "kind": None,
            "task_id": None,
            "project_root": None,
            "session_id": None,
            "phase": None,
            "stage": None,
            "goal": None,
            "allowed_paths": 0,
            "test_commands": 0,
            "test_command": None,
            "fingerprint_checked": False,
            "evidence": {"pass": 0, "fail": 0, "unknown": 0},
            "ownership_conflicts": {"count": 0, "paths": []},
            "review": {"status": None, "round": None, "context_round": None, "need_context": []},
            "gate": {"result": None, "needs_user_decision": None},
            "tree": {"nodes": 0, "status": {}},
        }
    else:
        summary = state.status_summary(root)
    if args.json:
        _print(stdout, summary)
    else:
        stdout.write(
            "active=%s kind=%s task=%s phase=%s stage=%s\n"
            % (summary.get("active"), summary.get("kind"), summary.get("task_id"), summary.get("phase"), summary.get("stage"))
        )
        if summary.get("evidence"):
            stdout.write("evidence=%s\n" % summary["evidence"])
        if summary.get("review", {}).get("status"):
            stdout.write("review=%s\n" % summary["review"]["status"])
        if summary.get("gate", {}).get("result"):
            stdout.write("gate=%s\n" % summary["gate"]["result"])
        conflicts = summary.get("ownership_conflicts") or {}
        if conflicts.get("count"):
            stdout.write("ownership_conflicts=%s\n" % conflicts["count"])
        stdout.flush()
    return 0


def cmd_doctor(args, env, stdout):
    result = doctor.run(args.cwd or os.getcwd(), env)
    if args.json:
        _print(stdout, result)
    else:
        for item in result["checks"]:
            stdout.write("[%s] %s: %s\n" % (item["status"], item["id"], item["detail"]))
        stdout.flush()
    return 0 if result["ok"] else 1


def _contract_root(args):
    return _project(args.cwd or os.getcwd())


def cmd_contract_init(args, env, stdout):
    root = _contract_root(args)
    text = None
    if args.stdin_json:
        text = sys.stdin.read()
    draft = contract.load_draft(path=args.file, text=text)
    result = contract.init(root, draft)
    _print(stdout, result)
    return 0


def cmd_contract_confirm(args, env, stdout):
    root = _contract_root(args)
    result = contract.confirm(root, yes=args.yes)
    _print(stdout, result)
    return 0


def cmd_contract_set_red(args, env, stdout):
    root = _contract_root(args)
    result = contract.set_red(root, args.evidence_id)
    _print(stdout, result)
    return 0


def cmd_contract_show(args, env, stdout):
    root = _contract_root(args)
    value = state.read_contract(root)
    if value is None:
        raise CliError("contract.json not found")
    _print(stdout, value)
    return 0


def cmd_evidence_list(args, env, stdout):
    root = _project(args.cwd or os.getcwd())
    items = evidence_mod.list_items(root, args.limit)
    if args.json:
        _print(
            stdout,
            {
                "counts": evidence_mod.summary(root),
                "items": [
                    {
                        "id": item.get("id"),
                        "kind": item.get("kind"),
                        "test_id": item.get("test_id"),
                        "command": item.get("command"),
                        "outcome": item.get("outcome"),
                    }
                    for item in items
                ],
            },
        )
    else:
        for item in items:
            stdout.write(
                "%s %s %s %s\n"
                % (item.get("id"), item.get("kind"), item.get("outcome"), item.get("command"))
            )
        stdout.flush()
    return 0


def cmd_evidence_record(args, env, stdout):
    root = _project(args.cwd or os.getcwd())
    item = evidence_mod.record_check(
        root,
        args.kind,
        args.outcome,
        args.summary,
        session_id=env.get("CLAUDE_CODE_SESSION_ID"),
    )
    _print(stdout, item)
    return 0


def cmd_bundle_build(args, env, stdout):
    root = _project(args.cwd or os.getcwd())
    result = bundle_mod.build(
        root,
        context_paths=args.context or (),
        max_diff=args.max_diff * 1024,
        max_untracked=args.max_untracked * 1024,
        max_context=args.max_context * 1024,
        session_id=env.get("CLAUDE_CODE_SESSION_ID"),
    )
    _print(stdout, result)
    return 0


def cmd_review_record(args, env, stdout):
    root = _project(args.cwd or os.getcwd())
    if args.file:
        try:
            text = Path(args.file).read_text(encoding="utf-8")
        except OSError as exc:
            raise CliError("cannot read review file: %s" % exc)
    elif args.stdin_text:
        text = sys.stdin.read()
    else:
        raise CliError("review record requires --file or --stdin")
    result = review_mod.record(
        root, text, agent_id=args.agent, session_id=env.get("CLAUDE_CODE_SESSION_ID")
    )
    _print(stdout, result)
    return 0


def cmd_review_reset(args, env, stdout):
    root = _project(args.cwd or os.getcwd())
    session = env.get("CLAUDE_CODE_SESSION_ID")
    result = review_mod.reset(
        root,
        reason=args.reason,
        yes=args.yes,
        actor=session or "cli",
        session_id=session,
        env=env,
    )
    _print(stdout, result)
    return 0


def _print_checks(stdout, checks):
    for item in checks:
        stdout.write("[%s] %s: %s\n" % (item.get("status"), item.get("id"), item.get("detail")))


def cmd_gate(args, env, stdout):
    root = _project(args.cwd or os.getcwd())
    result = gate_mod.run(root, session_id=env.get("CLAUDE_CODE_SESSION_ID"))
    if args.json:
        _print(stdout, result)
    else:
        _print_checks(stdout, result.get("checks", []))
        if result.get("reason"):
            stdout.write("reason: %s\n" % result["reason"])
        stdout.write("gate: %s\n" % result.get("result"))
        stdout.flush()
    return 0 if result.get("result") == "pass" else 1


def cmd_verify(args, env, stdout):
    root = _project(args.cwd or os.getcwd())
    result = gate_mod.check(root, session_id=env.get("CLAUDE_CODE_SESSION_ID"))
    if args.json:
        _print(stdout, result)
    else:
        _print_checks(stdout, result.get("checks", []))
        if result.get("reason"):
            stdout.write("reason: %s\n" % result["reason"])
        stdout.write("verify: %s\n" % result.get("result"))
        stdout.flush()
    return 0 if result.get("result") == "pass" else 1


def cmd_gate_show(args, env, stdout):
    root = _project(args.cwd or os.getcwd())
    result = gate_mod.show(root)
    if args.json:
        _print(stdout, result)
    else:
        _print_checks(stdout, result.get("checks", []))
        stdout.write("gate: %s\n" % result.get("result"))
        stdout.flush()
    return 0


def cmd_report_build(args, env, stdout):
    root = _project(args.cwd or os.getcwd())
    result = report_mod.build(root)
    if args.json:
        _print(stdout, result)
    else:
        stdout.write("report: %s\n" % result["path"])
        stdout.write("gate: %s\n" % result.get("gate_result"))
        stdout.write("review: %s\n" % result.get("review_status"))
        stdout.flush()
    return 0


def _tree_payload(args):
    if args.file:
        try:
            text = Path(args.file).read_text(encoding="utf-8")
        except OSError as exc:
            raise CliError("cannot read tree payload: %s" % exc)
    elif args.stdin_json:
        text = sys.stdin.read()
    else:
        raise CliError("tree init requires --file or --stdin-json")
    try:
        return json.loads(text)
    except ValueError as exc:
        raise CliError("tree payload is not valid JSON: %s" % exc)


def cmd_tree_init(args, env, stdout):
    root = _project(args.cwd or os.getcwd())
    result = tree_mod.init(
        root,
        _tree_payload(args),
        dry_run=args.dry_run,
        session_id=env.get("CLAUDE_CODE_SESSION_ID"),
    )
    if args.json:
        _print(stdout, result)
    else:
        _print_checks(stdout, result.get("checks", []))
        stdout.write("tree init: %s%s\n" % (result.get("result"), " (dry-run)" if result.get("dry_run") else ""))
        stdout.flush()
    return 0 if result.get("result") == "pass" else 1


def cmd_tree_status(args, env, stdout):
    root = _project(args.cwd or os.getcwd())
    result = tree_mod.status(root)
    if args.json:
        _print(stdout, result)
    else:
        stdout.write(
            "active=%s kind=%s nodes=%s audit=%s%s semantic=%s%s\n"
            % (
                result.get("active"),
                result.get("kind"),
                result.get("nodes"),
                result.get("audit_result"),
                " (stale)" if result.get("audit_stale") else "",
                result.get("semantic_result") or "missing",
                " (stale)" if result.get("semantic_stale") else "",
            )
        )
        for item in result.get("blocked") or []:
            stdout.write(
                "blocked: %s waiting_for=%s\n"
                % (
                    item.get("id"),
                    ", ".join(str(x) for x in item.get("waiting_for") or []),
                )
            )
        if result.get("lease_expired"):
            stdout.write(
                "lease_expired: %s\n"
                % ", ".join(str(x) for x in result["lease_expired"])
            )
        if result.get("attempts_exhausted"):
            stdout.write(
                "attempts_exhausted: %s\n"
                % ", ".join(str(x) for x in result["attempts_exhausted"])
            )
        stdout.flush()
    return 0


def cmd_tree_reclaim(args, env, stdout):
    root = _project(args.cwd or os.getcwd())
    result = tree_mod.reclaim(
        root, session_id=env.get("CLAUDE_CODE_SESSION_ID")
    )
    if args.json:
        _print(stdout, result)
    else:
        stdout.write(
            "reclaimed: %s\n"
            % (", ".join(result.get("reclaimed") or []) or "(none)")
        )
        stdout.flush()
    return 0


def cmd_tree_audit(args, env, stdout):
    root = _project(args.cwd or os.getcwd())
    result = tree_mod.audit(root, session_id=env.get("CLAUDE_CODE_SESSION_ID"))
    if args.json:
        _print(stdout, result)
    else:
        _print_checks(stdout, result.get("checks", []))
        if result.get("findings"):
            stdout.write("findings: %s\n" % "; ".join(result["findings"]))
        stdout.write("tree audit: %s\n" % result.get("result"))
        stdout.flush()
    return 0 if result.get("result") == "pass" else 1


def cmd_tree_close(args, env, stdout):
    root = _project(args.cwd or os.getcwd())
    result = tree_mod.close(root, session_id=env.get("CLAUDE_CODE_SESSION_ID"))
    if args.json:
        _print(stdout, result)
    else:
        stdout.write("tree closed; kind=%s; archived=%s\n" % (result.get("kind"), result.get("archived")))
        stdout.flush()
    return 0


def build_parser():
    parser = argparse.ArgumentParser(prog="spec-loop")
    parser.add_argument("--cwd", help=argparse.SUPPRESS)
    sub = parser.add_subparsers(dest="command", required=True)

    arm = sub.add_parser("arm", help="start a task")
    arm.add_argument("--goal")
    arm.add_argument("--goal-file")
    arm.add_argument("--kind", choices=("change", "tree"), default="change")
    arm.add_argument("--allow-dirty", action="store_true")
    arm.add_argument("--takeover", action="store_true")
    arm.add_argument("--session")
    arm.add_argument("--json", action="store_true")
    arm.set_defaults(func=cmd_arm)

    off = sub.add_parser("off", help="deactivate without deleting state")
    off.set_defaults(func=cmd_off)

    resume = sub.add_parser(
        "resume", help="resume an active task under this session"
    )
    resume.add_argument("--force", action="store_true")
    resume.add_argument("--allow-live-workers", action="store_true")
    resume.add_argument("--session")
    resume.add_argument("--json", action="store_true")
    resume.set_defaults(func=cmd_resume)

    clean = sub.add_parser("clean", help="delete local state")
    clean.add_argument("--yes", action="store_true")
    clean.add_argument("--force", action="store_true")
    clean.add_argument("--remove-exclude", action="store_true")
    clean.set_defaults(func=cmd_clean)

    status = sub.add_parser("status", help="show compact state")
    status.add_argument("--json", action="store_true")
    status.set_defaults(func=cmd_status)

    doc = sub.add_parser("doctor", help="check environment and state")
    doc.add_argument("--json", action="store_true")
    doc.set_defaults(func=cmd_doctor)

    con = sub.add_parser("contract", help="contract operations")
    csub = con.add_subparsers(dest="contract_command", required=True)
    ci = csub.add_parser("init")
    source = ci.add_mutually_exclusive_group()
    source.add_argument("--file")
    source.add_argument("--stdin-json", action="store_true")
    ci.set_defaults(func=cmd_contract_init)
    cc = csub.add_parser("confirm")
    cc.add_argument("--yes", action="store_true")
    cc.set_defaults(func=cmd_contract_confirm)
    cs = csub.add_parser("set-red")
    cs.add_argument("evidence_id")
    cs.set_defaults(func=cmd_contract_set_red)
    cshow = csub.add_parser("show")
    cshow.set_defaults(func=cmd_contract_show)

    ev = sub.add_parser("evidence", help="evidence operations")
    evsub = ev.add_subparsers(dest="evidence_command", required=True)
    evlist = evsub.add_parser("list")
    evlist.add_argument("--json", action="store_true")
    evlist.add_argument("--limit", type=int)
    evlist.set_defaults(func=cmd_evidence_list)
    evrec = evsub.add_parser("record")
    evrec.add_argument("--kind", required=True)
    evrec.add_argument("--outcome", required=True)
    evrec.add_argument("--summary", required=True)
    evrec.set_defaults(func=cmd_evidence_record)

    bun = sub.add_parser("bundle", help="review bundle")
    bsub = bun.add_subparsers(dest="bundle_command", required=True)
    bbuild = bsub.add_parser("build")
    bbuild.add_argument("--context", action="append")
    bbuild.add_argument("--max-diff", type=int, default=128)
    bbuild.add_argument("--max-untracked", type=int, default=64)
    bbuild.add_argument("--max-context", type=int, default=32)
    bbuild.set_defaults(func=cmd_bundle_build)

    rev = sub.add_parser("review", help="review result")
    rsub = rev.add_subparsers(dest="review_command", required=True)
    rrecord = rsub.add_parser("record")
    source = rrecord.add_mutually_exclusive_group()
    source.add_argument("--file")
    source.add_argument("--stdin", dest="stdin_text", action="store_true")
    rrecord.add_argument("--agent")
    rrecord.set_defaults(func=cmd_review_record)
    rreset = rsub.add_parser("reset")
    rreset.add_argument("--yes", action="store_true")
    rreset.add_argument("--reason")
    rreset.set_defaults(func=cmd_review_reset)

    gate = sub.add_parser("gate", help="run delivery gate")
    gate.add_argument("--json", action="store_true")
    gate.set_defaults(func=cmd_gate)
    gsub = gate.add_subparsers(dest="gate_command")
    gshow = gsub.add_parser("show")
    gshow.add_argument("--json", action="store_true")
    gshow.set_defaults(func=cmd_gate_show)

    verify = sub.add_parser("verify", help="read-only gate evaluation")
    verify.add_argument("--json", action="store_true")
    verify.set_defaults(func=cmd_verify)

    rep = sub.add_parser("report", help="delivery report")
    rsub = rep.add_subparsers(dest="report_command", required=True)
    rbuild = rsub.add_parser("build")
    rbuild.add_argument("--json", action="store_true")
    rbuild.set_defaults(func=cmd_report_build)

    tree = sub.add_parser("tree", help="task tree")
    tsub = tree.add_subparsers(dest="tree_command", required=True)
    tinit = tsub.add_parser("init")
    source = tinit.add_mutually_exclusive_group()
    source.add_argument("--file")
    source.add_argument("--stdin-json", action="store_true")
    tinit.add_argument("--dry-run", action="store_true")
    tinit.add_argument("--json", action="store_true")
    tinit.set_defaults(func=cmd_tree_init)
    tstatus = tsub.add_parser("status")
    tstatus.add_argument("--json", action="store_true")
    tstatus.set_defaults(func=cmd_tree_status)
    taudit = tsub.add_parser("audit")
    taudit.add_argument("--json", action="store_true")
    taudit.set_defaults(func=cmd_tree_audit)
    treclaim = tsub.add_parser("reclaim")
    treclaim.add_argument("--json", action="store_true")
    treclaim.set_defaults(func=cmd_tree_reclaim)
    tclose = tsub.add_parser("close")
    tclose.add_argument("--json", action="store_true")
    tclose.set_defaults(func=cmd_tree_close)
    return parser


def main(argv=None, env=None, stdout=None, stderr=None, stdin=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    env = os.environ if env is None else env
    stdout = sys.stdout if stdout is None else stdout
    stderr = sys.stderr if stderr is None else stderr
    if stdin is not None:
        sys.stdin = stdin
    try:
        args = build_parser().parse_args(argv)
        return args.func(args, env, stdout)
    except (CliError, contract.ContractError, gitread.GitError, ValueError, OSError) as exc:
        stderr.write("spec-loop: %s\n" % exc)
        stderr.flush()
        return 2
    except Exception:
        common.record_error(env)
        stderr.write("spec-loop: unexpected error (see errors.log)\n")
        stderr.flush()
        return 1
