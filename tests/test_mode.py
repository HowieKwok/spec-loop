"""P2b2 mode：updated_at/expires_at 严格激活与写入刷新。"""

import pathlib
import sys
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugin" / "scripts"))

from spec_loop import state  # noqa: E402
from spec_loop.mode import TTL_SECONDS, is_active  # noqa: E402
from spec_loop.paths import state_dir  # noqa: E402


def mode(now, **overrides):
    base = {
        "schema_version": 1,
        "active": True,
        "project_root": "/root",
        "updated_at": now,
        "expires_at": now + 3600,
        "session_id": None,
    }
    base.update(overrides)
    return base


class ModeStrictnessTest(unittest.TestCase):
    def test_missing_updated_at_is_inactive_with_future_expiry(self):
        now = 1000.0
        value = mode(now)
        value.pop("updated_at")
        self.assertFalse(is_active(value, "s", now=now, project_root="/root"))

    def test_non_finite_timestamps_are_inactive(self):
        now = 1000.0
        bad = [
            mode(now, updated_at=float("nan")),
            mode(now, updated_at=float("inf")),
            mode(now, expires_at=float("nan")),
            mode(now, expires_at=float("inf")),
            mode(now, expires_at=float("-inf")),
        ]
        for value in bad:
            self.assertFalse(is_active(value, "s", now=now, project_root="/root"), value)

    def test_invalid_iso_expiry_is_inactive(self):
        now = 1000.0
        self.assertFalse(
            is_active(
                mode(now, expires_at="999999-01-01T00:00:00"),
                "s",
                now=now,
                project_root="/root",
            )
        )

    def test_oversized_integer_timestamp_is_inactive(self):
        now = 1000.0
        self.assertFalse(
            is_active(mode(now, updated_at=10 ** 400), "s", now=now, project_root="/root")
        )

    def test_owner_session_is_exempt_from_idle_expiry(self):
        now = 1000.0
        old = now - 13 * 3600
        self.assertTrue(
            is_active(mode(old, session_id="s"), "s", now=now, project_root="/root")
        )

    def test_non_owner_session_expired_is_inactive(self):
        now = 1000.0
        old = now - 13 * 3600
        self.assertFalse(
            is_active(mode(old, session_id="s"), "other", now=now, project_root="/root")
        )

    def test_write_mode_refreshes_updated_and_expires(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            value = state.new_mode(root, "change", "s", "head")
            value["created_at"] = 1
            value["updated_at"] = 1
            value["expires_at"] = 2
            state.write_mode(root, value)
            stored = state.read_mode(root)
            self.assertGreater(stored["updated_at"], 1)
            self.assertGreaterEqual(stored["expires_at"], stored["updated_at"] + TTL_SECONDS - 5)

    def test_archive_task_id_dotdot_does_not_escape(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            value = state.new_mode(root, "change", "s", "head")
            value["task_id"] = ".."
            state.write_mode(root, value)
            (state_dir(root) / "contract.json").write_text("{}", encoding="utf-8")
            state.archive_task(root)
            archives = list((state_dir(root) / "archive").glob("*/contract.json"))
            self.assertEqual(len(archives), 1, archives)
            self.assertNotEqual(archives[0].parent.name, "..")


if __name__ == "__main__":
    unittest.main()
