"""M3b：规模与性能基准（宽松上限，记录实测耗时）。"""

import pathlib
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
TESTS = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "plugin" / "scripts"))
sys.path.insert(0, str(TESTS))

from p2b2_support import draft, setup_task  # noqa: E402
from spec_loop import bundle, contract as contract_mod, fingerprint, state, tree  # noqa: E402


class PerfBaselineTest(unittest.TestCase):
    def test_tree_checks_20_nodes_8_paths_baseline(self):
        contract_value = contract_mod.validate(draft(allowed=("plugin/**",)))
        nodes = []
        for i in range(20):
            nodes.append(
                {
                    "id": "n%02d" % i,
                    "parent": None,
                    "covers": ["A1", "A2"],
                    "allowed_paths": [
                        "plugin/n%02d/p%d.py" % (i, j) for j in range(8)
                    ],
                    "status": "pending",
                    "attempts": 0,
                    "evidence_ids": [],
                }
            )
        value = {
            "schema_version": 1,
            "nodes": nodes,
            "edges": [],
        }
        started = time.perf_counter()
        checks, findings = tree.checks(
            value, contract_value, [], include_evidence=False
        )
        elapsed = time.perf_counter() - started
        failed = [item for item in checks if item["status"] == "fail"]
        self.assertEqual(failed, [], findings)
        self.assertLess(elapsed, 2.0)
        print("tree.checks 20x8: %.3fs" % elapsed, file=sys.stderr)

    def test_bundle_near_limits_baseline(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            setup_task(root)
            state.write_requirement(root, "perf bundle requirement\n")
            big = "U" * (120 * 1024) + "\nSENTINEL-UNTRACKED\n"
            (root / "big.bin").write_text(big, encoding="utf-8")
            ctx = "C" * (60 * 1024) + "\nSENTINEL-CONTEXT\n"
            (root / "ctx.txt").write_text(ctx, encoding="utf-8")
            diff = (
                "diff --git a/x b/x\n"
                + "D" * (250 * 1024 - 100)
                + "\nSENTINEL-DIFF\n"
            )

            def fake_run(args, _root):
                if args and args[0] == "diff":
                    return diff
                if args and args[0] == "status":
                    return "?? big.bin\0"
                raise AssertionError(args)

            started = time.perf_counter()
            with mock.patch.object(bundle.gitread, "run_readonly", fake_run), \
                    mock.patch.object(
                        bundle.gitread, "head", lambda _root: "head1"
                    ):
                result = bundle.build(
                    root,
                    context_paths=("ctx.txt",),
                    max_diff=bundle.HARD_DIFF,
                    max_untracked=bundle.HARD_UNTRACKED,
                    max_context=bundle.HARD_CONTEXT,
                )
            elapsed = time.perf_counter() - started
            self.assertTrue(result["review"]["large_bundle"])
            text = pathlib.Path(result["bundle"]).read_text(encoding="utf-8")
            self.assertIn("SENTINEL-DIFF", text)
            self.assertIn("SENTINEL-UNTRACKED", text)
            self.assertIn("SENTINEL-CONTEXT", text)
            self.assertLess(elapsed, 5.0)
            print("bundle near hard limits: %.3fs" % elapsed, file=sys.stderr)

            with self.assertRaises(bundle.BundleError):
                bundle.build(root, max_diff=bundle.HARD_DIFF + 1)

    def test_fingerprint_large_changed_set_baseline(self):
        with tempfile.TemporaryDirectory() as d:
            root = pathlib.Path(d)
            entries = []
            for i in range(400):
                rel = "plugin/f%03d.py" % i
                path = root / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("value = %d\n" % i, encoding="utf-8")
                entries.append({"status": " M", "path": rel, "old": None})
            started = time.perf_counter()
            with mock.patch.object(
                fingerprint.gitread, "head", lambda _root: "head1"
            ):
                first = fingerprint.code_fingerprint(root, entries=entries)
                second = fingerprint.code_fingerprint(root, entries=entries)
            elapsed = time.perf_counter() - started
            self.assertEqual(len(first["files"]), 400)
            self.assertEqual(first["diff_sha256"], second["diff_sha256"])
            self.assertLess(elapsed, 3.0)
            print("fingerprint 400 entries x2: %.3fs" % elapsed, file=sys.stderr)

    def test_hard_limits_unchanged(self):
        self.assertEqual(tree.MAX_NODES, 20)
        self.assertEqual(tree.MAX_DEPTH, 3)
        self.assertEqual(tree.MAX_CHILDREN, 8)
        self.assertEqual(bundle.DEFAULT_DIFF, 128 * 1024)
        self.assertEqual(bundle.DEFAULT_UNTRACKED, 64 * 1024)
        self.assertEqual(bundle.DEFAULT_CONTEXT, 32 * 1024)
        self.assertEqual(bundle.HARD_DIFF, 256 * 1024)
        self.assertEqual(bundle.HARD_UNTRACKED, 128 * 1024)
        self.assertEqual(bundle.HARD_CONTEXT, 64 * 1024)


if __name__ == "__main__":
    unittest.main()
