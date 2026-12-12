"""生成 P0 审查包：需求、契约、git status/diff、未跟踪文件内容、测试证据。

只写 .claude/state/review-bundle.md；不修改工作树。
"""

import json
import pathlib
import subprocess

ROOT = pathlib.Path(__file__).resolve().parents[2]
STATE = ROOT / ".claude" / "state"
LIMIT = 120 * 1024


def run(args):
    return subprocess.run(args, cwd=str(ROOT), text=True, capture_output=True)


def text_file(path):
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if b"\x00" in data[:4096]:
        return None
    return data.decode("utf-8", errors="replace")


def main():
    contract = (STATE / "contract.json").read_text(encoding="utf-8")
    evidence = (STATE / "evidence.json").read_text(encoding="utf-8")
    status = run(["git", "status", "--porcelain=v1", "-uall"]).stdout
    diff = run(["git", "diff", "HEAD", "--", "."]).stdout

    parts = [
        "# P0 Review Bundle\n\n",
        "## 需求\n\n",
        "实施 spec-loop 插件 P0：插件/市场骨架、最小 fail-open Hook 入口、结构测试、"
        "真实 Hook payload 探针与 verified-behaviour 文档。不实现 P1+ 的锁/队列、CLI、"
        "门禁、任务树；不改 Fluxen；不做 git 写操作。\n\n",
        "## 契约\n\n```json\n",
        contract,
        "\n```\n\n## git status\n\n```text\n",
        status,
        "```\n\n## git diff HEAD\n\n```diff\n",
        diff,
        "\n```\n\n## 未跟踪/新增文件\n\n",
    ]

    seen = set()
    for line in status.splitlines():
        if not line.startswith("?? "):
            continue
        rel = line[3:].strip()
        if rel in seen or rel.startswith(".claude/state/"):
            continue
        seen.add(rel)
        path = ROOT / rel
        content = text_file(path)
        if content is None:
            parts.append(f"### {rel}\n\n（二进制或不可读，略）\n\n")
            continue
        parts.append(f"### {rel}\n\n```text\n{content}\n```\n\n")

    parts += ["## 测试证据\n\n```json\n", evidence, "\n```\n"]

    bundle = "".join(parts)
    if len(bundle.encode("utf-8")) > LIMIT:
        raise SystemExit("review bundle exceeds 120 KiB; split the review")
    target = STATE / "review-bundle.md"
    target.write_text(bundle, encoding="utf-8")
    print(f"wrote {target} ({len(bundle.encode('utf-8'))} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
