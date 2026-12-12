"""P0 实测输出形状：钉住探针实际返回并被 Claude Code 接受的 JSON。"""

import json
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
SHAPES = ROOT / "tests" / "fixtures" / "shapes"


def load(name):
    return json.loads((SHAPES / name).read_text(encoding="utf-8"))


class HookShapeTest(unittest.TestCase):
    def test_session_start_context_shape(self):
        out = load("session_start_context.json")
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "SessionStart")
        self.assertEqual(out["hookSpecificOutput"]["additionalContext"], "PROBE-CODEWORD-42")

    def test_subagent_start_context_shape(self):
        out = load("subagent_start_context.json")
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "SubagentStart")
        self.assertEqual(out["hookSpecificOutput"]["additionalContext"], "SUBAGENT-CODEWORD-7")

    def test_pre_tool_use_deny_shape(self):
        out = load("pre_tool_use_deny.json")
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "PreToolUse")
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
        self.assertTrue(out["hookSpecificOutput"]["permissionDecisionReason"])

    def test_stop_block_shape(self):
        out = load("stop_block.json")
        self.assertEqual(out["decision"], "block")
        self.assertTrue(out["reason"])

    def test_subagent_stop_block_shape(self):
        out = load("subagent_stop_block.json")
        self.assertEqual(out["decision"], "block")
        self.assertTrue(out["reason"])

    def test_plain_empty_shape(self):
        self.assertEqual(load("plain_empty.json"), {})


if __name__ == "__main__":
    unittest.main()
