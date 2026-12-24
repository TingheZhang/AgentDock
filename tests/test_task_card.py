"""Task card recovery hook."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "task_card.py"
TASK = """---
id: TASK-{id}
title: '{title}'
status: {status}
---

## Description

### Task card
decoy outside the notes

## Implementation Notes

<!-- SECTION:NOTES:BEGIN -->
{notes}
<!-- SECTION:NOTES:END -->

## Final Summary
"""


class TaskCardTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.tasks = self.root / ".backlog" / "tasks"
        self.tasks.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)

    def branch(self, name):
        subprocess.run(["git", "symbolic-ref", "HEAD", f"refs/heads/{name}"], cwd=self.root, check=True)

    def task(self, number, notes="", status="In Progress", title="标题"):
        (self.tasks / f"task-{number} - x.md").write_text(
            TASK.format(id=number, title=title, status=status, notes=notes), encoding="utf-8")

    def run_hook(self, cwd=None, raw=None):
        event = {"cwd": str(cwd or self.root), "hook_event_name": "SessionStart", "source": "compact"}
        out = subprocess.run([sys.executable, "-B", str(SCRIPT)], capture_output=True, timeout=20,
                             input=json.dumps(event).encode() if raw is None else raw)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(out.stderr, b"")
        if not out.stdout:
            return ""
        result = json.loads(out.stdout)["hookSpecificOutput"]
        self.assertEqual(result["hookEventName"], "SessionStart")
        return result["additionalContext"]

    def test_newest_card_of_the_branch_task(self):
        self.task(12, "### 任务卡\n下一步：旧\n\nother\n\n### 任务卡\n下一步：新\n已关闭支线：A\n\n### Log\nnoise")
        self.task(1, "### Task card\nwrong task")
        self.task(12.1, "### Task card\nwrong subtask")
        sub = self.root / "src"
        sub.mkdir()
        for name in ("agent/opus-t12-review", "agent/codex-task-12", "agent/a-b-t12"):
            with self.subTest(branch=name):
                self.branch(name)
                text = self.run_hook(sub)
                self.assertIn("下一步：新\n已关闭支线：A", text)
                self.assertIn("TASK-12 (In Progress): 标题", text)
                for absent in ("旧", "noise", "decoy", "wrong"):
                    self.assertNotIn(absent, text)

    def test_unknown_task_is_listed_not_guessed(self):
        self.task(1, "### Task card\nprivate next step")
        self.task(2, status="Done", title="finished")
        for name in ("main", "feature/t1", "agent/x-t1-t2", "agent/x-t99", "agent/gpt4-cleanup"):
            with self.subTest(branch=name):
                self.branch(name)
                text = self.run_hook()
                self.assertIn("- TASK-1:", text)
                self.assertNotIn("private next step", text)
                self.assertNotIn("finished", text)

    def test_missing_and_oversized_cards(self):
        self.branch("agent/x-t3")
        self.task(3, "plain notes")
        self.assertIn("has no task card", self.run_hook())
        self.task(3, "### Task card\n" + "长" * 9000)
        text = self.run_hook()
        self.assertIn("[truncated", text)
        self.assertLess(len(text), 2500)

    def test_failures_never_block(self):
        self.assertIn("Task card unavailable", self.run_hook(raw=b"not json"))
        self.assertIn("Task card unavailable", self.run_hook(raw=b"[]"))
        with tempfile.TemporaryDirectory() as empty:
            self.assertEqual(self.run_hook(empty), "")


if __name__ == "__main__":
    unittest.main()
