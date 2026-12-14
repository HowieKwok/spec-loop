"""P1 Hook 运行时：UTF-8、kill switch、mode no-op、锁+队列、fail-open、errors.log。"""

import json
import os
import sys
import time

from .common import record_error, truthy
from .mode import is_active, read_mode
from .paths import project_root, state_dir
from .queue import drain, enqueue, queueable
from .store import Store

# 锁等待与排空预算必须分别小于 hooks.json 的 timeout；测试钉住不变式。
WAITS = {
    "SessionStart": 5.0,
    "SubagentStart": 5.0,
    "PostToolUse": 3.0,
    "PostToolUseFailure": 3.0,
    "SubagentStop": 10.0,
    "Stop": 15.0,
}
DRAINS = {
    "PostToolUse": 5.0,
    "PostToolUseFailure": 5.0,
    "SubagentStop": 4.0,
    "Stop": 6.0,
}
TIMEOUTS = {
    "SessionStart": 10.0,
    "SubagentStart": 10.0,
    "PreToolUse": 5.0,
    "PostToolUse": 20.0,
    "PostToolUseFailure": 20.0,
    "SubagentStop": 20.0,
    "Stop": 40.0,
}


def _read_stdin(stdin):
    buffer = getattr(stdin, "buffer", None)
    if buffer is not None:
        return buffer.read().decode("utf-8", errors="replace")
    return stdin.read()


def _write(stdout, out):
    stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
    stdout.flush()


def _noop(_payload):
    return {}


def _timed_out(payload, env, handler, event):
    record_error(env, "LOCK_TIMEOUT %s\n" % event)
    enriched = dict(payload)
    enriched["_spec_loop_lock_timeout"] = True
    out = handler(enriched) or {}
    return out if isinstance(out, dict) else {}


def _drain_with_budget(queue_dir, handler, budget, env, event, log=True):
    drain(
        queue_dir,
        handler,
        budget=budget,
        on_error=lambda: record_error(env),
    )
    if not log:
        return
    try:
        remaining = sum(
            1
            for name in os.listdir(queue_dir)
            if name.endswith(".json")
        )
    except FileNotFoundError:
        # 目录尚未创建就是空队列，属于正常路径，不记错误。
        return
    except OSError as exc:
        # 队列不可读不是“无剩余”，必须留证据，否则预算耗尽不可观测。
        record_error(
            env, "DRAIN_BUDGET %s queue unreadable: %s\n" % (event, exc)
        )
        return
    if remaining:
        record_error(
            env, "DRAIN_BUDGET %s remaining=%d\n" % (event, remaining)
        )


def _drain_pair(queue_dir, handler, payload, event, budget, env):
    """handler 前后两次排空共享同一个总预算。"""
    deadline = time.monotonic() + budget
    _drain_with_budget(
        queue_dir,
        handler,
        max(0.0, deadline - time.monotonic()),
        env,
        event,
        log=False,
    )
    try:
        return handler(payload) or {}
    finally:
        _drain_with_budget(
            queue_dir,
            handler,
            max(0.0, deadline - time.monotonic()),
            env,
            event,
        )


def process(payload, env, handler=None, freeze=None):
    """按事件类型走锁/队列；P3 通过 handler/freeze 接真实处理器。"""
    root = project_root(payload, env)
    if root is None:
        return {}
    event = payload.get("hook_event_name", "")
    mode = read_mode(root)
    active = is_active(mode, payload.get("session_id"), project_root=root)
    if not active:
        # SessionStart 需要给“另一会话有活跃任务”的提示，不能在这里早退。
        if event == "SessionStart" and isinstance(mode, dict) and mode.get("active") is True:
            pass
        else:
            return {}
    handler = handler or _noop
    store = Store(state_dir(root))
    queue_dir = str(state_dir(root) / "queue")

    if queueable(event):
        if freeze is not None:
            try:
                prepared = freeze(payload)
            except Exception:
                record_error(env)
                return {}
            if isinstance(prepared, dict):
                if prepared.get("_spec_loop_skip_queue"):
                    return {}
                payload = prepared
        with store.locked("state", timeout=WAITS.get(event, 3.0)) as got:
            if not got:
                if enqueue(queue_dir, payload):
                    return {}
                record_error(env, "spec-loop: enqueue failed\n")
                return {}
            out = _drain_pair(
                queue_dir, handler, payload, event, DRAINS.get(event, 5.0), env
            )
            return out if isinstance(out, dict) else {}

    if event in ("SubagentStop", "Stop"):
        with store.locked("state", timeout=WAITS.get(event, 10.0)) as got:
            if not got:
                if event == "Stop":
                    return _timed_out(payload, env, handler, event)
                record_error(env, "LOCK_TIMEOUT %s\n" % event)
                return {}
            out = _drain_pair(
                queue_dir, handler, payload, event, DRAINS.get(event, 2.0), env
            )
            return out if isinstance(out, dict) else {}

    if event in ("SessionStart", "SubagentStart"):
        with store.locked("state", timeout=WAITS.get(event, 5.0)) as got:
            if not got:
                return _timed_out(payload, env, handler, event)
            out = handler(payload) or {}
            return out if isinstance(out, dict) else {}

    if event == "PreToolUse":
        # PreToolUse 只读状态，不拿锁，避免拖慢每次工具调用。
        out = handler(payload) or {}
        return out if isinstance(out, dict) else {}

    return {}


def handle(payload, env):
    from . import handlers

    return process(
        payload,
        env,
        handler=lambda item: handlers.handle(item, env),
        freeze=lambda item: handlers.freeze(item, env),
    )


def main(argv=None, stdin=None, stdout=None, env=None):
    stdin = sys.stdin if stdin is None else stdin
    stdout = sys.stdout if stdout is None else stdout
    env = os.environ if env is None else env
    if truthy(env.get("SPEC_LOOP_DISABLE")):
        try:
            _read_stdin(stdin)
        except Exception:
            pass
        _write(stdout, {})
        return 0
    try:
        raw = _read_stdin(stdin)
        payload = json.loads(raw) if raw.strip() else {}
        if not isinstance(payload, dict):
            payload = {}
        out = handle(payload, env) or {}
        if not isinstance(out, dict):
            out = {}
    except Exception:
        record_error(env)
        out = {}
    _write(stdout, out)
    return 0
