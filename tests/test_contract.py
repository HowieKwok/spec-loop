"""P2a 契约校验与哈希单元测试。"""

import copy
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugin" / "scripts"))

from spec_loop import contract, state  # noqa: E402


def draft():
    return {
        "goal": "goal",
        "acceptance": [
            {"id": "A1", "type": "positive", "given": "g", "expect": "e"},
            {"id": "A2", "type": "boundary", "given": "g", "expect": "e"},
        ],
        "must_not_break": ["x"],
        "allowed_paths": ["plugin/**"],
        "forbidden_paths": [],
        "test_commands": ["python -m unittest"],
        "test_files": ["tests/test_x.py"],
        "test_files_may_change": False,
        "red_required": False,
        "verification_mode": "test",
        "review_required": True,
    }


class ContractTest(unittest.TestCase):
    def test_validate_good(self):
        value = contract.validate(draft())
        self.assertEqual(value["goal"], "goal")
        self.assertEqual(len(value["acceptance"]), 2)

    def test_validate_rejects_bad_inputs(self):
        cases = []
        bad = draft()
        bad["acceptance"] = bad["acceptance"][:1]
        cases.append(bad)
        for path in (
            "./**",
            "./",
            "./.git/**",
            ".GIT/config",
            "**/*",
            ".claude/state/spec-loop/x",
            "sub/.git/config",
            "sub/.GIT/**",
        ):
            bad = draft()
            bad["allowed_paths"] = [path]
            cases.append(bad)
        bad = draft()
        bad["allowed_paths"] = ["../x"]
        cases.append(bad)
        for command in (
            "pytest | tail",
            "pytest && true",
            "pytest > out",
            "pytest `touch /tmp/x`",
            "pytest $(touch /tmp/x)",
            "pytest ${HOME}",
            "pytest\nrm -rf /tmp/x",
        ):
            bad = draft()
            bad["test_commands"] = [command]
            cases.append(bad)
        for test_file in ("/etc/passwd", "../x", "sub/.git/config", "tests/*.py"):
            bad = draft()
            bad["test_files"] = [test_file]
            cases.append(bad)
        bad = draft()
        bad["verification_mode"] = "guess"
        cases.append(bad)
        bad = draft()
        bad["test_files_may_change"] = True
        cases.append(bad)
        for value in cases:
            with self.assertRaises(contract.ContractError):
                contract.validate(value)

    def test_forbidden_paths_allow_absolute_and_git(self):
        value = draft()
        value["forbidden_paths"] = ["D:/other/**", ".git/**", "/tmp/x"]
        clean = contract.validate(value)
        self.assertEqual(len(clean["forbidden_paths"]), 3)
        bad = draft()
        bad["forbidden_paths"] = ["../x"]
        with self.assertRaises(contract.ContractError):
            contract.validate(bad)

    def test_draft_red_evidence_is_ignored(self):
        value = draft()
        value["red_evidence_id"] = "forged"
        self.assertIsNone(contract.validate(value)["red_evidence_id"])

    def test_hash_ignores_confirmation_and_baseline(self):
        value = contract.validate(draft())
        before = state.contract_hash(value)
        value["confirmed_at"] = 1
        value["test_files_baseline"] = {"x": "y"}
        value["phase"] = "red"
        value["red_evidence_id"] = "e1"
        value["revision"] = 3
        after = state.contract_hash(value)
        self.assertEqual(before, after)
        changed = copy.deepcopy(value)
        changed["goal"] = "other"
        self.assertNotEqual(before, state.contract_hash(changed))


if __name__ == "__main__":
    unittest.main()
