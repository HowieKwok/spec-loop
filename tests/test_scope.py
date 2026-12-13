"""P2b2 路径范围：glob 匹配与保守重叠。"""

import os
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugin" / "scripts"))

from spec_loop import scope  # noqa: E402


class ScopeMatchTest(unittest.TestCase):
    def test_exact_and_directory_prefix(self):
        self.assertTrue(scope.matches("README.md", "README.md"))
        self.assertTrue(scope.matches("src", "src/a.py"))
        self.assertFalse(scope.matches("src", "src2/a.py"))

    def test_single_star_does_not_cross_slash(self):
        self.assertTrue(scope.matches("plugin/*.py", "plugin/a.py"))
        self.assertFalse(scope.matches("plugin/*.py", "plugin/sub/a.py"))

    def test_double_star_is_recursive_and_zero_or_more(self):
        self.assertTrue(scope.matches("plugin/**", "plugin"))
        self.assertTrue(scope.matches("plugin/**", "plugin/a.py"))
        self.assertTrue(scope.matches("plugin/**", "plugin/a/b.py"))
        self.assertTrue(scope.matches("plugin/**/test_*.py", "plugin/a/test_x.py"))
        self.assertTrue(scope.matches("plugin/**/test_*.py", "plugin/test_x.py"))

    def test_matches_any_and_state_path(self):
        self.assertTrue(scope.matches_any(["tests/**", "README.md"], "README.md"))
        self.assertFalse(scope.matches_any(["tests/**"], "plugin/a.py"))
        self.assertTrue(scope.is_state_path(".claude/state/spec-loop/mode.json"))
        self.assertFalse(scope.is_state_path(".claude/state/spec-loop-other/x"))


class ScopeSubsetTest(unittest.TestCase):
    def test_literal_and_directory_semantics(self):
        self.assertTrue(scope.is_subset("src/a.py", "src"))
        self.assertTrue(scope.is_subset("src/a.py/b.py", "src/a.py"))
        self.assertFalse(scope.is_subset("src2/a.py", "src"))

    def test_recursive_container(self):
        self.assertTrue(scope.is_subset("plugin/a/**", "plugin/**"))
        self.assertTrue(scope.is_subset("plugin", "plugin/**"))
        self.assertTrue(scope.is_subset("plugin/**", "plugin/**"))

    def test_globs_and_ambiguous_containers_are_conservative(self):
        self.assertFalse(scope.is_subset("plugin*", "plugin/**"))
        self.assertFalse(scope.is_subset("plugin/a", "plugin/*"))
        self.assertFalse(scope.is_subset("other/**/x", "plugin/**"))

    def test_empty_inputs_are_not_subsets(self):
        self.assertFalse(scope.is_subset("", "plugin/**"))
        self.assertFalse(scope.is_subset("plugin/a", ""))

    def test_case_folding_follows_platform(self):
        if os.name == "nt":
            self.assertTrue(scope.is_subset("Plugin/a/**", "plugin/**"))
        else:
            self.assertFalse(scope.is_subset("Plugin/a/**", "plugin/**"))


class ScopeOverlapTest(unittest.TestCase):
    def test_disjoint_prefixes_do_not_overlap(self):
        self.assertFalse(scope.may_overlap("plugin/scripts/**", "tests/**"))
        self.assertFalse(scope.may_overlap("plugin/**", "tests/**"))

    def test_same_or_nested_prefix_overlaps(self):
        self.assertTrue(scope.may_overlap("plugin/**", "plugin/scripts/**"))
        self.assertTrue(scope.may_overlap("plugin/scripts/**", "plugin/scripts/cli.py"))
        self.assertTrue(scope.may_overlap("plugin/*.py", "plugin/a.py"))

    def test_two_globs_with_same_prefix_are_conservatively_overlapping(self):
        self.assertTrue(scope.may_overlap("plugin/*.py", "plugin/*.md"))

    def test_case_folding_follows_platform(self):
        if os.name == "nt":
            self.assertTrue(scope.matches("Plugin/**", "plugin/a.py"))
        else:
            self.assertFalse(scope.matches("Plugin/**", "plugin/a.py"))


if __name__ == "__main__":
    unittest.main()
