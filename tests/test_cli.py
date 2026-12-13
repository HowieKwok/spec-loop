"""P2a CLI：arm/off/clean/status/doctor 与 contract。"""

import hashlib
import io
import json
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "plugin" / "scripts"))

from spec_loop import cli, fingerprint, state  # noqa: E402
from spec_loop.paths import state_dir  # noqa: E402


def fake_repo(root: pathlib.Path) -> None:
    (root / ".git").mkdir()
    (root / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (root / ".git" / "info").mkdir()


def draft():
    return {
        "goal": "P2a test",
        "acceptance": [
            {"id": "A1", "type": "positive", "given": "g", "expect": "e"},
            {"id": "A2", "type": "negative", "given": "g", "expect": "e"},
        ],
        "must_not_break": [],
        "allowed_paths": ["plugin/**"],
        "forbidden_paths": [],
        "test_commands": ["python -m unittest"],
        "test_files": [],
        "test_files_may_change": False,
        "red_required": False,
        "verification_mode": "test",
        "review_required": True,
    }


def review_sha(value):
    return hashlib.sha256(state.canonical(value).encode("utf-8")).hexdigest()


class CliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        fake_repo(self.root)
        self.env = {
            "SPEC_LOOP_HOME": str(self.root / "home"),
            "CLAUDE_CODE_SESSION_ID": "s1",
        }
        # 可控指纹；测试通过修改 self.fp 模拟工作树/HEAD 变化。
        self.fp = {"diff_sha256": "d1", "git_head": "abc123"}
        self.patches = [
            mock.patch.object(cli.gitread, "toplevel", lambda _cwd: self.root),
            mock.patch.object(cli.gitread, "head", lambda _root: "abc123"),
            mock.patch.object(cli.gitread, "status_lines", lambda _root: []),
            mock.patch.object(
                fingerprint, "code_fingerprint", lambda _root: dict(self.fp)
            ),
        ]
        for patch in self.patches:
            patch.start()

    def tearDown(self):
        for patch in reversed(self.patches):
            patch.stop()
        self.tmp.cleanup()

    def call(self, argv, stdin=None):
        out = io.StringIO()
        err = io.StringIO()
        code = cli.main(["--cwd", str(self.root)] + argv, env=self.env, stdout=out, stderr=err, stdin=stdin)
        return code, out.getvalue(), err.getvalue()

    def arm(self):
        code, out, err = self.call(["arm", "--goal", "test goal", "--json"])
        self.assertEqual(code, 0, err)
        return json.loads(out)

    def gate_pass(self, task_id, contract_hash, **extra):
        """构造与当前指纹匹配的 gate pass 记录。"""
        value = {
            "result": "pass",
            "task_id": task_id,
            "contract_hash": contract_hash,
            "diff_sha256": self.fp["diff_sha256"],
            "git_head": self.fp["git_head"],
        }
        value.update(extra)
        return value

    def write_bundle(self, text):
        """写磁盘审查包并返回其 sha256。"""
        path = state_dir(self.root) / "review-bundle.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def test_arm_writes_mode_requirement_and_exclude(self):
        mode = self.arm()
        self.assertTrue(mode["active"])
        self.assertEqual(mode["project_root"], str(self.root.resolve()))
        self.assertEqual(mode["session_id"], "s1")
        self.assertTrue((state_dir(self.root) / "requirement.md").is_file())
        exclude = (self.root / ".git" / "info" / "exclude").read_text(encoding="utf-8")
        self.assertIn("# spec-loop:begin", exclude)

    def test_arm_dirty_tree_requires_allow_dirty(self):
        with mock.patch.object(cli.gitread, "status_lines", lambda _root: [" M x"]):
            code, _, err = self.call(["arm", "--goal", "g"])
        self.assertEqual(code, 2)
        self.assertIn("dirty", err)
        with mock.patch.object(cli.gitread, "status_lines", lambda _root: [" M x"]):
            code, out, err = self.call(["arm", "--goal", "g", "--allow-dirty", "--json"])
        self.assertEqual(code, 0, err)
        mode = json.loads(out)
        self.assertEqual(mode["baseline_dirty"], [" M x"])

    def test_arm_requires_takeover(self):
        self.arm()
        code, _, err = self.call(["arm", "--goal", "again"])
        self.assertEqual(code, 2)
        self.assertIn("active task", err)
        code, _, err = self.call(["arm", "--goal", "again", "--takeover"])
        self.assertEqual(code, 0, err)

    def test_takeover_archives_old_contract_and_evidence(self):
        first = self.arm()
        with mock.patch("sys.stdin", io.StringIO(json.dumps(draft()))):
            self.call(["contract", "init", "--stdin-json"])
        self.call(["contract", "confirm", "--yes"])
        state.store(self.root).append(state.EVIDENCE, {"id": "e1", "outcome": "fail"})
        state.write_text(self.root, "review-text.md", "review text\n")
        code, out, err = self.call(["arm", "--goal", "second", "--takeover", "--json"])
        self.assertEqual(code, 0, err)
        second = json.loads(out)
        self.assertNotEqual(first["task_id"], second["task_id"])
        self.assertFalse((state_dir(self.root) / "contract.json").exists())
        archive = state_dir(self.root) / "archive" / first["task_id"]
        self.assertTrue((archive / "contract.json").exists())
        self.assertTrue((archive / "evidence.jsonl").exists())
        self.assertTrue((archive / "review-text.md").exists())

    def test_unarmed_commands_do_not_create_state(self):
        code, _, err = self.call(["off"])
        self.assertEqual(code, 2)
        self.assertIn("no mode", err)
        with mock.patch("sys.stdin", io.StringIO(json.dumps(draft()))):
            code, _, err = self.call(["contract", "init", "--stdin-json"])
        self.assertEqual(code, 2)
        code, _, err = self.call(["contract", "confirm", "--yes"])
        self.assertEqual(code, 2)
        code, _, err = self.call(["contract", "set-red", "e1"])
        self.assertEqual(code, 2)
        self.assertFalse(state_dir(self.root).exists())

    def test_arm_warns_about_legacy_state(self):
        legacy = self.root / ".claude" / "state" / "contract.json"
        legacy.parent.mkdir(parents=True, exist_ok=True)
        legacy.write_text("{}", encoding="utf-8")
        mode = self.arm()
        self.assertTrue(mode.get("legacy_state"))

    def test_contract_init_confirm_set_red_and_status(self):
        self.arm()
        with mock.patch("sys.stdin", io.StringIO(json.dumps(draft()))):
            code, out, err = self.call(["contract", "init", "--stdin-json"])
        self.assertEqual(code, 0, err)
        contract = json.loads(out)
        self.assertEqual(contract["phase"], "init")
        self.assertIsNone(contract["confirmed_at"])
        self.assertTrue(contract["hash"])

        code, out, err = self.call(["status", "--json"])
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["stage"], "contract")

        code, out, err = self.call(["contract", "confirm", "--yes"])
        self.assertEqual(code, 0, err)
        self.assertIsNotNone(json.loads(out)["confirmed_at"])

        state.store(self.root).append(state.EVIDENCE, {"id": "e1", "outcome": "fail"})
        code, out, err = self.call(["contract", "set-red", "e1"])
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["red_evidence_id"], "e1")

        code, out, err = self.call(["status", "--json"])
        self.assertEqual(code, 0, err)
        summary = json.loads(out)
        self.assertTrue(summary["active"])
        self.assertEqual(summary["phase"], "red")
        self.assertEqual(summary["stage"], "change")

    def test_status_stage_tracks_flow(self):
        mode = self.arm()
        with mock.patch("sys.stdin", io.StringIO(json.dumps(draft()))):
            self.call(["contract", "init", "--stdin-json"])
        contract = state.read_contract(self.root)
        task_id = mode["task_id"]
        contract_hash = contract["hash"]
        self.call(["contract", "confirm", "--yes"])
        self.assertEqual(
            json.loads(self.call(["status", "--json"])[1])["stage"], "change"
        )
        # Stop Hook 自动写 gate 的失败快照不应推进阶段。
        state.store(self.root).write(
            state.GATE, {"result": "fail", "contract_hash": contract_hash}
        )
        self.assertEqual(
            json.loads(self.call(["status", "--json"])[1])["stage"], "change"
        )
        # 旧任务/旧契约的产物不应推进阶段。
        state.store(self.root).write(
            state.REVIEW,
            {"status": "pass", "task_id": "old", "contract_hash": "old"},
        )
        state.store(self.root).write(
            state.GATE, {"result": "pass", "contract_hash": "old"}
        )
        self.assertEqual(
            json.loads(self.call(["status", "--json"])[1])["stage"], "change"
        )
        bundle_b1 = self.write_bundle("b1")
        review_b1 = {
            "status": "pass",
            "task_id": task_id,
            "contract_hash": contract_hash,
            "bundle_sha256": bundle_b1,
        }
        state.store(self.root).write(state.REVIEW, review_b1)
        self.assertEqual(
            json.loads(self.call(["status", "--json"])[1])["stage"], "review"
        )
        state.store(self.root).write(
            state.GATE,
            self.gate_pass(
                task_id,
                contract_hash,
                review_bundle_sha256=bundle_b1,
                review_sha256=review_sha(review_b1),
            ),
        )
        self.assertEqual(
            json.loads(self.call(["status", "--json"])[1])["stage"], "gate"
        )
        # 仅磁盘审查包变化，review.json 与 gate.json 不变，也应退回 review。
        self.write_bundle("b2")
        self.assertEqual(
            json.loads(self.call(["status", "--json"])[1])["stage"], "review"
        )
        # 重建 bundle 后 review 回到 pending，stage 应退回 review。
        bundle_b2 = self.write_bundle("b2")
        state.store(self.root).write(
            state.REVIEW,
            {
                "status": "pending",
                "task_id": task_id,
                "contract_hash": contract_hash,
                "bundle_sha256": bundle_b2,
            },
        )
        self.assertEqual(
            json.loads(self.call(["status", "--json"])[1])["stage"], "review"
        )
        review_b2 = {
            "status": "pass",
            "task_id": task_id,
            "contract_hash": contract_hash,
            "bundle_sha256": bundle_b2,
        }
        state.store(self.root).write(state.REVIEW, review_b2)
        state.store(self.root).write(
            state.GATE,
            self.gate_pass(
                task_id,
                contract_hash,
                review_bundle_sha256=bundle_b2,
                review_sha256=review_sha(review_b2),
            ),
        )
        state.write_text(self.root, state.REPORT, "# report\n")
        self.assertEqual(
            json.loads(self.call(["status", "--json"])[1])["stage"], "report"
        )

    def test_status_stage_returns_to_contract_after_reinit(self):
        mode = self.arm()
        with mock.patch("sys.stdin", io.StringIO(json.dumps(draft()))):
            self.call(["contract", "init", "--stdin-json"])
        contract = state.read_contract(self.root)
        self.call(["contract", "confirm", "--yes"])
        bundle_b1 = self.write_bundle("b1")
        review = {
            "status": "pass",
            "task_id": mode["task_id"],
            "contract_hash": contract["hash"],
            "bundle_sha256": bundle_b1,
        }
        state.store(self.root).write(state.REVIEW, review)
        state.store(self.root).write(
            state.GATE,
            self.gate_pass(
                mode["task_id"],
                contract["hash"],
                review_bundle_sha256=bundle_b1,
                review_sha256=review_sha(review),
            ),
        )
        state.write_text(self.root, state.REPORT, "# report\n")
        self.assertEqual(
            json.loads(self.call(["status", "--json"])[1])["stage"], "report"
        )
        # 同草案重新 init：哈希不变但未确认，stage 必须回到 contract。
        with mock.patch("sys.stdin", io.StringIO(json.dumps(draft()))):
            self.call(["contract", "init", "--stdin-json"])
        reinit = state.read_contract(self.root)
        self.assertEqual(reinit["hash"], contract["hash"])
        self.assertIsNone(reinit["confirmed_at"])
        self.assertEqual(
            json.loads(self.call(["status", "--json"])[1])["stage"], "contract"
        )

    def test_status_stage_missing_review_required_matches_gate(self):
        mode = self.arm()
        with mock.patch("sys.stdin", io.StringIO(json.dumps(draft()))):
            self.call(["contract", "init", "--stdin-json"])
        self.call(["contract", "confirm", "--yes"])
        contract = state.read_contract(self.root)
        # 手工模拟缺键的旧状态；hash 字段保持原值，仅验证 stage 语义。
        contract.pop("review_required")
        state.store(self.root).write(state.CONTRACT, contract)
        state.store(self.root).write(
            state.GATE,
            self.gate_pass(mode["task_id"], contract["hash"]),
        )
        self.assertEqual(
            json.loads(self.call(["status", "--json"])[1])["stage"], "gate"
        )
        state.write_text(self.root, state.REPORT, "# report\n")
        self.assertEqual(
            json.loads(self.call(["status", "--json"])[1])["stage"], "report"
        )

    def test_status_stage_expires_gate_when_review_changes(self):
        mode = self.arm()
        draft_no_review = dict(draft())
        draft_no_review["review_required"] = False
        with mock.patch("sys.stdin", io.StringIO(json.dumps(draft_no_review))):
            self.call(["contract", "init", "--stdin-json"])
        contract = state.read_contract(self.root)
        self.call(["contract", "confirm", "--yes"])
        bundle_b1 = self.write_bundle("b1")
        review = {
            "status": "pending",
            "task_id": mode["task_id"],
            "contract_hash": contract["hash"],
            "bundle_sha256": bundle_b1,
        }
        state.store(self.root).write(state.REVIEW, review)
        state.store(self.root).write(
            state.GATE,
            self.gate_pass(
                mode["task_id"],
                contract["hash"],
                review_bundle_sha256=bundle_b1,
                review_sha256=review_sha(review),
            ),
        )
        self.assertEqual(
            json.loads(self.call(["status", "--json"])[1])["stage"], "gate"
        )
        state.write_text(self.root, state.REPORT, "# report\n")
        self.assertEqual(
            json.loads(self.call(["status", "--json"])[1])["stage"], "report"
        )
        # 重建 bundle 会重写 review.json；bundle_sha 不变也不得显示 gate/report。
        changed = dict(review, updated_at=1.0, revision=2)
        state.store(self.root).write(state.REVIEW, changed)
        self.assertEqual(
            json.loads(self.call(["status", "--json"])[1])["stage"], "review"
        )

    def test_status_stage_expires_gate_after_worktree_change(self):
        mode = self.arm()
        with mock.patch("sys.stdin", io.StringIO(json.dumps(draft()))):
            self.call(["contract", "init", "--stdin-json"])
        contract = state.read_contract(self.root)
        self.call(["contract", "confirm", "--yes"])
        bundle_b1 = self.write_bundle("b1")
        review = {
            "status": "pass",
            "task_id": mode["task_id"],
            "contract_hash": contract["hash"],
            "bundle_sha256": bundle_b1,
        }
        state.store(self.root).write(state.REVIEW, review)
        state.store(self.root).write(
            state.GATE,
            self.gate_pass(
                mode["task_id"],
                contract["hash"],
                review_bundle_sha256=bundle_b1,
                review_sha256=review_sha(review),
            ),
        )
        self.assertEqual(
            json.loads(self.call(["status", "--json"])[1])["stage"], "gate"
        )
        # 工作树出现新改动后旧 gate 过期。
        self.fp["diff_sha256"] = "d2"
        self.assertEqual(
            json.loads(self.call(["status", "--json"])[1])["stage"], "review"
        )
        # HEAD 变化同样使 gate 过期。
        self.fp["diff_sha256"] = "d1"
        self.fp["git_head"] = "def456"
        self.assertEqual(
            json.loads(self.call(["status", "--json"])[1])["stage"], "review"
        )

    def test_status_stage_degrades_when_fingerprint_fails(self):
        mode = self.arm()
        with mock.patch("sys.stdin", io.StringIO(json.dumps(draft()))):
            self.call(["contract", "init", "--stdin-json"])
        contract = state.read_contract(self.root)
        self.call(["contract", "confirm", "--yes"])
        bundle_sha = self.write_bundle("b1")
        review = {
            "status": "pass",
            "task_id": mode["task_id"],
            "contract_hash": contract["hash"],
            "bundle_sha256": bundle_sha,
        }
        state.store(self.root).write(state.REVIEW, review)
        state.store(self.root).write(
            state.GATE,
            self.gate_pass(
                mode["task_id"],
                contract["hash"],
                review_bundle_sha256=bundle_sha,
                review_sha256=review_sha(review),
            ),
        )
        # 指纹不可用时保守退回，不崩溃也不误报 gate。
        with mock.patch.object(
            fingerprint, "code_fingerprint", side_effect=RuntimeError("boom")
        ):
            self.assertEqual(
                json.loads(self.call(["status", "--json"])[1])["stage"], "review"
            )

    def test_status_stage_report_without_review(self):
        mode = self.arm()
        draft_no_review = dict(draft())
        draft_no_review["review_required"] = False
        with mock.patch("sys.stdin", io.StringIO(json.dumps(draft_no_review))):
            self.call(["contract", "init", "--stdin-json"])
        contract = state.read_contract(self.root)
        self.call(["contract", "confirm", "--yes"])
        state.store(self.root).write(
            state.GATE,
            self.gate_pass(mode["task_id"], contract["hash"]),
        )
        self.assertEqual(
            json.loads(self.call(["status", "--json"])[1])["stage"], "gate"
        )
        state.write_text(self.root, state.REPORT, "# report\n")
        self.assertEqual(
            json.loads(self.call(["status", "--json"])[1])["stage"], "report"
        )

    def test_second_task_does_not_inherit_contract(self):
        self.arm()
        with mock.patch("sys.stdin", io.StringIO(json.dumps(draft()))):
            self.call(["contract", "init", "--stdin-json"])
        self.call(["contract", "confirm", "--yes"])
        self.call(["off"])
        self.call(["arm", "--goal", "second"])
        self.assertFalse((state_dir(self.root) / "contract.json").exists())
        code, out, err = self.call(["status", "--json"])
        self.assertEqual(code, 0, err)
        self.assertIsNone(json.loads(out)["phase"])
        self.assertIsNone(json.loads(out)["stage"])
        self.assertTrue((state_dir(self.root) / "archive").exists())

    def test_contract_hash_stable_across_confirm_and_red(self):
        self.arm()
        with mock.patch("sys.stdin", io.StringIO(json.dumps(draft()))):
            _, out, _ = self.call(["contract", "init", "--stdin-json"])
        initial = json.loads(out)["hash"]
        self.assertEqual(json.loads(out)["revision"], 1)
        _, out, _ = self.call(["contract", "confirm", "--yes"])
        confirmed = json.loads(out)
        self.assertEqual(confirmed["hash"], initial)
        self.assertEqual(confirmed["confirmed_hash"], initial)
        self.assertEqual(confirmed["revision"], 2)
        state.store(self.root).append(state.EVIDENCE, {"id": "e1", "outcome": "fail"})
        _, out, _ = self.call(["contract", "set-red", "e1"])
        after = json.loads(out)
        self.assertEqual(after["hash"], initial)
        self.assertEqual(after["confirmed_hash"], initial)
        self.assertEqual(after["revision"], 3)

    def test_set_red_rejects_missing_or_passing_evidence(self):
        self.arm()
        with mock.patch("sys.stdin", io.StringIO(json.dumps(draft()))):
            self.call(["contract", "init", "--stdin-json"])
        self.call(["contract", "confirm", "--yes"])
        code, _, err = self.call(["contract", "set-red", "missing"])
        self.assertEqual(code, 2)
        state.store(self.root).append(state.EVIDENCE, {"id": "pass", "outcome": "pass"})
        code, _, err = self.call(["contract", "set-red", "pass"])
        self.assertEqual(code, 2)

    def test_set_red_requires_confirmed_contract(self):
        self.arm()
        with mock.patch("sys.stdin", io.StringIO(json.dumps(draft()))):
            self.call(["contract", "init", "--stdin-json"])
        code, _, err = self.call(["contract", "set-red", "e1"])
        self.assertEqual(code, 2)
        self.assertIn("confirmed", err)

    def test_project_rejects_non_git_dir(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(
                cli.gitread, "toplevel", side_effect=cli.gitread.GitError("not a git worktree")
            ):
                with self.assertRaises(cli.CliError):
                    cli._project(d)

    def test_git_error_is_reported(self):
        with mock.patch.object(
            cli.gitread, "head", side_effect=cli.gitread.GitError("fatal: no HEAD")
        ):
            code, _, err = self.call(["arm", "--goal", "g"])
        self.assertEqual(code, 2)
        self.assertIn("no HEAD", err)

    def test_contract_confirm_requires_yes(self):
        self.arm()
        with mock.patch("sys.stdin", io.StringIO(json.dumps(draft()))):
            self.call(["contract", "init", "--stdin-json"])
        code, _, err = self.call(["contract", "confirm"])
        self.assertEqual(code, 2)
        self.assertIn("--yes", err)

    def test_contract_rejects_broad_path_and_shell_command(self):
        self.arm()
        bad = draft()
        bad["allowed_paths"] = ["**"]
        with mock.patch("sys.stdin", io.StringIO(json.dumps(bad))):
            code, _, err = self.call(["contract", "init", "--stdin-json"])
        self.assertEqual(code, 2)
        self.assertIn("too broad", err)
        bad = draft()
        bad["test_commands"] = ["pytest | tail"]
        with mock.patch("sys.stdin", io.StringIO(json.dumps(bad))):
            code, _, err = self.call(["contract", "init", "--stdin-json"])
        self.assertEqual(code, 2)
        self.assertIn("simple command", err)

    def test_off_and_clean(self):
        self.arm()
        code, out, err = self.call(["off"])
        self.assertEqual(code, 0, err)
        self.assertFalse(json.loads(out)["active"])
        code, _, err = self.call(["clean"])
        self.assertEqual(code, 1)
        self.assertTrue(state_dir(self.root).exists())
        code, out, err = self.call(["clean", "--yes", "--remove-exclude"])
        self.assertEqual(code, 0, err)
        self.assertFalse(state_dir(self.root).exists())
        exclude = (self.root / ".git" / "info" / "exclude").read_text(encoding="utf-8")
        self.assertNotIn("# spec-loop:begin", exclude)

    def test_clean_refuses_active_without_force(self):
        self.arm()
        code, _, err = self.call(["clean", "--yes"])
        self.assertEqual(code, 2)
        self.assertIn("--force", err)
        self.assertTrue(state_dir(self.root).exists())

    def test_status_does_not_create_state(self):
        code, out, err = self.call(["status", "--json"])
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)["active"], False)
        self.assertFalse(state_dir(self.root).exists())

    def test_doctor_json(self):
        code, out, err = self.call(["doctor", "--json"])
        self.assertIn(code, (0, 1), err)
        data = json.loads(out)
        self.assertIn("checks", data)
        self.assertTrue(any(item["id"] == "python" for item in data["checks"]))

    def test_doctor_reports_invalid_mode_and_legacy_state(self):
        self.arm()
        mode = state.read_mode(self.root)
        mode["schema_version"] = True
        state.write_mode(self.root, mode)
        legacy = self.root / ".claude" / "state" / "contract.json"
        legacy.parent.mkdir(parents=True, exist_ok=True)
        legacy.write_text("{}", encoding="utf-8")
        code, out, err = self.call(["doctor", "--json"])
        self.assertEqual(code, 1, err)
        checks = {item["id"]: item for item in json.loads(out)["checks"]}
        self.assertEqual(checks["mode"]["status"], "fail")
        self.assertEqual(checks["legacy_state"]["status"], "warn")

    def test_doctor_reports_invalid_json_and_contract_schema(self):
        self.arm()
        (state_dir(self.root) / "mode.json").write_text("{bad", encoding="utf-8")
        code, out, err = self.call(["doctor", "--json"])
        self.assertEqual(code, 1)
        checks = {item["id"]: item for item in json.loads(out)["checks"]}
        self.assertEqual(checks["mode"]["status"], "fail")
        self.assertIn("JSON", checks["mode"]["detail"])

        self.call(["arm", "--goal", "again", "--takeover"])
        with mock.patch("sys.stdin", io.StringIO(json.dumps(draft()))):
            self.call(["contract", "init", "--stdin-json"])
        raw = json.loads((state_dir(self.root) / "contract.json").read_text(encoding="utf-8"))
        raw["schema_version"] = True
        state.store(self.root).write(state.CONTRACT, raw)
        code, out, err = self.call(["doctor", "--json"])
        self.assertEqual(code, 1)
        checks = {item["id"]: item for item in json.loads(out)["checks"]}
        self.assertEqual(checks["contract"]["status"], "fail")


if __name__ == "__main__":
    unittest.main()
