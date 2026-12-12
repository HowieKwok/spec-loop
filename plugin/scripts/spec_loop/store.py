"""P1 状态存储：原子写、JSONL、跨平台有界锁。"""

import contextlib
import json
import os
import threading
import time

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None

try:
    import msvcrt
except ImportError:  # POSIX
    msvcrt = None

_WINDOWS = os.name == "nt"
_BACKOFF = (0.01, 0.02, 0.05, 0.1, 0.2)


def _try_lock(fh):
    if fcntl is not None:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        return
    fh.seek(0)
    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)


def _unlock(fh):
    if fcntl is not None:
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        return
    fh.seek(0)
    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)


def _retrying(call):
    """Windows 上别的进程/杀毒短暂占用文件时重试；POSIX 只调用一次。"""
    if _WINDOWS:
        for delay in _BACKOFF:
            try:
                return call()
            except PermissionError:
                time.sleep(delay)
    return call()


def _replace(src, dst):
    return _retrying(lambda: os.replace(src, dst))


def replace(src, dst):
    """供队列等模块复用的 Windows 退避替换。"""
    return _replace(src, dst)


def _secure(path, mode):
    try:
        os.chmod(path, mode)
    except OSError:
        pass


class Store:
    """一个目录里的 JSON 文档与 JSONL 日志。"""

    def __init__(self, base):
        self.base = os.path.abspath(base)

    def path(self, *parts):
        return os.path.join(self.base, *parts)

    def ensure(self, *parts):
        directory = self.path(*parts)
        os.makedirs(directory, exist_ok=True)
        _secure(directory, 0o700)
        return directory

    def read(self, name, default=None):
        def load():
            with open(self.path(name), encoding="utf-8") as fh:
                return json.load(fh)

        try:
            return _retrying(load)
        except (FileNotFoundError, ValueError):
            return default

    def write(self, name, obj):
        target = self.path(name)
        directory = os.path.dirname(target)
        os.makedirs(directory, exist_ok=True)
        _secure(directory, 0o700)
        tmp = "%s.%d.%d.tmp" % (target, os.getpid(), threading.get_ident())
        try:
            with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
                json.dump(obj, fh, indent=2, sort_keys=True, ensure_ascii=False)
                fh.write("\n")
                fh.flush()
                os.fsync(fh.fileno())
            _secure(tmp, 0o600)
            _replace(tmp, target)
            _secure(target, 0o600)
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass
        return target

    def append(self, name, record):
        target = self.path(name)
        directory = os.path.dirname(target)
        os.makedirs(directory, exist_ok=True)
        _secure(directory, 0o700)
        with open(target, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
            fh.flush()
            os.fsync(fh.fileno())
        _secure(target, 0o600)

    def read_lines(self, name, limit=None):
        out = []
        try:
            with open(self.path(name), encoding="utf-8") as fh:
                for line in fh:
                    try:
                        record = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(record, dict):
                        out.append(record)
        except OSError:
            return []
        return out[-limit:] if limit else out

    @contextlib.contextmanager
    def locked(self, name="state", timeout=5.0):
        """有界排他锁；拿不到返回 got=False，不无限阻塞。"""
        os.makedirs(self.base, exist_ok=True)
        _secure(self.base, 0o700)
        if fcntl is None and msvcrt is None:
            yield True
            return
        lock_path = self.path(".%s.lock" % name)
        fh = open(lock_path, "a+", encoding="utf-8")
        _secure(lock_path, 0o600)
        if msvcrt is not None:
            # msvcrt.locking 需要锁 1 个字节；空文件先补一个换行。
            fh.seek(0, os.SEEK_END)
            if fh.tell() == 0:
                fh.write("\n")
                fh.flush()
        got = False
        deadline = time.monotonic() + timeout
        try:
            while True:
                try:
                    _try_lock(fh)
                    got = True
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        break
                    time.sleep(0.05)
            yield got
        finally:
            if got:
                _unlock(fh)
            fh.close()
