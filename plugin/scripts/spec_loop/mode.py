"""P1 mode.json 读取与激活判断。"""

import math
import time
from datetime import datetime
from pathlib import Path

from .paths import state_dir
from .store import Store

TTL_SECONDS = 12 * 3600


def read_mode(root):
    value = Store(state_dir(root)).read("mode.json")
    return value if isinstance(value, dict) else None


def _number(value):
    # bool 是 int 子类；NaN/Infinity 与超出 float 范围的整数都不能当时间戳。
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(float(value))
    except (OverflowError, ValueError):
        return False


def _expiry(mode):
    value = mode.get("expires_at")
    if _number(value):
        return float(value)
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
        except (ValueError, OverflowError, OSError):
            return None
        return parsed if math.isfinite(parsed) else None
    return None


def is_active(mode, session_id, now=None, project_root=None):
    if not isinstance(mode, dict) or mode.get("active") is not True:
        return False
    if type(mode.get("schema_version")) is not int or mode["schema_version"] != 1:
        return False
    root_value = mode.get("project_root")
    if not isinstance(root_value, str) or not root_value.strip():
        return False
    if project_root:
        try:
            if Path(root_value).resolve() != Path(project_root).resolve():
                return False
        except (OSError, TypeError, ValueError):
            return False

    # updated_at 是必需字段；缺它时即使 expires_at 在未来也不能激活。
    updated = mode.get("updated_at")
    if not _number(updated):
        return False
    expires = mode.get("expires_at")
    if expires is not None:
        expiry = _expiry(mode)
        if expiry is None:
            return False
    else:
        expiry = float(updated) + TTL_SECONDS

    owner = mode.get("session_id")
    if owner and session_id and owner == session_id:
        # 方案约定：原会话不受空闲过期影响，避免长任务中途被守卫丢掉。
        # 显式 expires_at 仍会随每次成功写状态刷新（见 state.write_mode）。
        return True
    if owner and (not session_id or owner != session_id):
        return False
    now = time.time() if now is None else now
    if expiry is not None and now > expiry:
        return False
    return True
