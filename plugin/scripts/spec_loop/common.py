"""P1 公共层：UTF-8、状态根、错误日志、truthy。"""

import json
import os
import time
import traceback

HOME_ENV = "SPEC_LOOP_HOME"


def truthy(value):
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


def state_root(env=None):
    """用户级状态根；测试用 SPEC_LOOP_HOME 覆盖。"""
    env = os.environ if env is None else env
    root = env.get(HOME_ENV) or os.path.join(os.path.expanduser("~"), ".claude", "spec-loop")
    return os.path.abspath(root)


def error_log_path(env=None):
    return os.path.join(state_root(env), "errors.log")


def record_error(env=None, text=None):
    """追加一条错误；写日志失败也吞掉，绝不阻断 Hook。"""
    try:
        path = error_log_path(env)
        directory = os.path.dirname(path)
        os.makedirs(directory, exist_ok=True)
        try:
            os.chmod(directory, 0o700)
        except OSError:
            pass
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("--- %s pid=%s\n" % (time.strftime("%Y-%m-%dT%H:%M:%S"), os.getpid()))
            fh.write(text if text is not None else traceback.format_exc())
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    except Exception:
        pass


def json_dumps(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)
