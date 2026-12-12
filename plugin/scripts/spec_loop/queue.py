"""P1 PostToolUse 队列：入队、排空一次、坏条目丢弃。"""

import itertools
import json
import os
import time

from .store import replace

QUEUEABLE = frozenset({"PostToolUse", "PostToolUseFailure"})
_SEQ = itertools.count()


def _secure(path, mode):
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def queueable(event):
    """只有答案恒为 {} 的事件可以入队。"""
    return event in QUEUEABLE


def enqueue(queue_dir, payload):
    tmp = None
    try:
        os.makedirs(queue_dir, exist_ok=True)
        _secure(queue_dir, 0o700)
        name = "%020d-%08d-%06d.json" % (time.time_ns(), os.getpid(), next(_SEQ))
        target = os.path.join(queue_dir, name)
        tmp = target + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(payload, fh, ensure_ascii=False)
            fh.flush()
            os.fsync(fh.fileno())
        _secure(tmp, 0o600)
        replace(tmp, target)
        _secure(target, 0o600)
        return True
    except (OSError, TypeError, ValueError, RecursionError):
        return False
    finally:
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass


def drain(queue_dir, handler, max_events=200, budget=5.0, on_error=None):
    """按文件名（时间）排空；先删除再执行，最多执行一次。返回实际执行条数。"""
    done = 0
    deadline = time.monotonic() + budget
    while done < max_events and time.monotonic() < deadline:
        try:
            names = sorted(
                n
                for n in os.listdir(queue_dir)
                if n.endswith(".json") and os.path.isfile(os.path.join(queue_dir, n))
            )
        except OSError:
            return done
        if not names:
            return done
        for name in names:
            path = os.path.join(queue_dir, name)
            try:
                with open(path, encoding="utf-8") as fh:
                    payload = json.load(fh)
            except (OSError, ValueError, RecursionError):
                payload = None
            try:
                os.remove(path)
            except OSError:
                continue
            if isinstance(payload, dict):
                try:
                    handler(payload)
                except Exception:
                    if on_error is not None:
                        on_error()
                done += 1
            if done >= max_events or time.monotonic() >= deadline:
                return done
    return done
