"""P1 mode.json 读取与激活判断。"""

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
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _expiry(mode):
    value = mode.get("expires_at")
    if _number(value):
        return float(value)
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return None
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

    updated = mode.get("updated_at")
    expires = mode.get("expires_at")
    if updated is None and expires is None:
        return False
    if updated is not None and not _number(updated):
        return False
    if expires is not None:
        expiry = _expiry(mode)
        if expiry is None:
            return False
    else:
        expiry = float(updated) + TTL_SECONDS

    owner = mode.get("session_id")
    if owner and session_id and owner == session_id:
        return True
    if owner and (not session_id or owner != session_id):
        return False
    now = time.time() if now is None else now
    if expiry is not None and now > expiry:
        return False
    return True
