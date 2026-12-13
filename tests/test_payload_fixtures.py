"""P0 实测形状：用脱敏 fixtures 钉住已观测到的 Hook payload 字段。"""

import json
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "payloads"
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
WINPATH = re.compile(r"[A-Za-z]:[\\/]")


def load(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def walk(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key, item
            yield from walk(item)
    elif isinstance(value, list):
        for item in value:
            yield from walk(item)


class PayloadFixtureTest(unittest.TestCase):
    def test_all_fixtures_are_sanitized(self):
        placeholders = {
            "session_id": "<SESSION>",
            "cwd": "<PROJECT>",
            "transcript_path": "<TRANSCRIPT>",
            "agent_transcript_path": "<TRANSCRIPT>",
            "agent_id": "<AGENT_ID>",
            "agentId": "<AGENT_ID>",
            "tool_use_id": "<TOOL_USE_ID>",
            "prompt_id": "<PROMPT_ID>",
        }
        for path in FIXTURES.glob("*.json"):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("AppData", text, path.name)
            self.assertNotIn("spec-loop-probe", text, path.name)
            self.assertNotIn("bb0d368b", text, path.name)
            self.assertIsNone(WINPATH.search(text), path.name)
            self.assertIsNone(UUID.search(text), path.name)
            payload = load(path.name)
            for key, value in walk(payload):
                if key in placeholders:
                    self.assertEqual(value, placeholders[key], f"{path.name}:{key}")
            self.assertTrue(path.name.endswith(".json"))

    def test_event_names(self):
        for path in FIXTURES.glob("*.json"):
            payload = load(path.name)
            self.assertIn("hook_event_name", payload, path.name)
            self.assertIn("session_id", payload, path.name)

    def test_subagent_start_has_ids_but_no_prompt(self):
        payload = load("subagent_start.json")
        self.assertEqual(payload["hook_event_name"], "SubagentStart")
        self.assertTrue(payload.get("agent_id"))
        self.assertTrue(payload.get("agent_type"))
        self.assertNotIn("prompt", payload)

    def test_subagent_stop_has_last_message_and_flag(self):
        payload = load("subagent_stop.json")
        self.assertEqual(payload["hook_event_name"], "SubagentStop")
        self.assertIn("last_assistant_message", payload)
        self.assertIs(payload["stop_hook_active"], False)

    def test_stop_has_last_message_and_flag(self):
        payload = load("stop.json")
        self.assertEqual(payload["hook_event_name"], "Stop")
        self.assertIn("last_assistant_message", payload)
        self.assertIs(payload["stop_hook_active"], False)
        active = load("stop_hook_active.json")
        self.assertIs(active["stop_hook_active"], True)

    def test_post_tool_failure_has_error_no_exit_code(self):
        payload = load("post_tool_use_failure_bash.json")
        self.assertEqual(payload["hook_event_name"], "PostToolUseFailure")
        self.assertEqual(payload["tool_name"], "Bash")
        self.assertIn("error", payload)
        self.assertNotIn("tool_response", payload)
        self.assertNotIn("exit_code", payload)

    def test_subagent_tool_use_carries_agent_id(self):
        payload = load("pre_tool_use_agent_read.json")
        self.assertEqual(payload["hook_event_name"], "PreToolUse")
        self.assertEqual(payload["tool_name"], "Read")
        self.assertTrue(payload.get("agent_id"))
        self.assertTrue(payload.get("agent_type"))

    def test_agent_tool_response_has_agent_identity(self):
        payload = load("post_tool_use_agent.json")
        self.assertEqual(payload["tool_name"], "Agent")
        response = payload["tool_response"]
        self.assertIn("agentId", response)
        self.assertIn("agentType", response)
        if "toolsUsed" in response:
            self.assertIsInstance(response["toolsUsed"], list)

    def test_subagent_write_carries_agent_id(self):
        pre = load("pre_tool_use_agent_write.json")
        post = load("post_tool_use_agent_write.json")
        self.assertEqual(pre["tool_name"], "Write")
        self.assertEqual(post["tool_name"], "Write")
        self.assertTrue(pre.get("agent_id"))
        self.assertTrue(post.get("agent_id"))

    def test_subagent_stop_hook_active_fixture(self):
        active = load("subagent_stop_hook_active.json")
        self.assertIs(active["stop_hook_active"], True)

    def test_declared_fields_present(self):
        self.assertEqual(load("session_start.json")["source"], "startup")
        self.assertEqual(load("session_start_resume.json")["source"], "resume")
        self.assertIn("agent_transcript_path", load("subagent_stop.json"))
        self.assertIn("duration_ms", load("post_tool_use_write.json"))
        self.assertIn("tool_use_id", load("pre_tool_use_write.json"))

    def test_notebook_edit_fields(self):
        pre = load("pre_tool_use_notebookedit.json")
        post = load("post_tool_use_notebookedit.json")
        for payload in (pre, post):
            self.assertEqual(payload["tool_name"], "NotebookEdit")
            self.assertIn("notebook_path", payload["tool_input"])
            self.assertIn("cell_id", payload["tool_input"])
            self.assertIn("new_source", payload["tool_input"])
        self.assertIn("updated_file", post["tool_response"])


if __name__ == "__main__":
    unittest.main()
