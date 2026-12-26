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


EOC = "<!-- TASK-CARD:END -->\n"


def card(rev, parent, nxt="n", extra="", end=True):
    return (f"### Task card\nRevision: {rev}\nParent: {parent}\nGoal: g\nNext: {nxt}\n{extra}"
            + (EOC if end else ""))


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

    def run_hook(self, cwd=None, raw=None, source="compact"):
        event = {"cwd": str(cwd or self.root), "hook_event_name": "SessionStart", "source": source}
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

    def versioned(self, *cards, status="In Progress", tail=""):
        self.branch("agent/x-t5")
        self.task(5, "\n".join(cards) + tail, status=status)
        return self.run_hook()

    def test_versioned_chain_picks_head_and_ignores_fences(self):
        fake = "```\n" + card("z", "ROOT", "FAKE") + "```\n~~~\n### Task card\nRevision: y\n~~~\n"
        text = self.versioned(card("a", "ROOT", "old"), fake, card("b", "a", "newest"))
        self.assertIn("Next: newest", text)
        self.assertNotIn("FAKE", text)
        self.assertNotIn("Reference only", text)

    def test_ambiguity_refuses_every_action(self):
        cases = {
            "fork": [card("a", "ROOT", "A1"), card("b", "a", "A2"), card("c", "a", "A3")],
            "duplicate": [card("a", "ROOT", "A1"), card("a", "a", "A2")],
            "missing parent": [card("a", "ROOT", "A1"), card("b", "nope", "A2")],
            "partial merge": [card("a", "ROOT", "A1"), card("b", "a", "A2"), card("c", "a", "A3"),
                              card("d", "b", "A4"), card("e", "ROOT", "A5")],
            "malformed": [card("a", "ROOT", "A1"), "### Task card\nRevision: b\nParent: a\nGoal: g\nNext:\n" + EOC],
        }
        for name, cards in cases.items():
            with self.subTest(name):
                text = self.versioned(*cards)
                self.assertIn("ambiguous", text)
                self.assertNotIn("Next:", text)

    def test_explicit_merge_covering_all_heads(self):
        text = self.versioned(card("a", "ROOT"), card("b", "a"), card("c", "a"), card("m", "b, c", "merged"))
        self.assertIn("Next: merged", text)
        self.assertNotIn("ambiguous", text)

    def test_incomplete_tail_is_reference_only(self):
        text = self.versioned(card("a", "ROOT", "last good"), tail="\n" + card("b", "a", "half", end=False))
        self.assertIn("Warning: incomplete", text)
        self.assertIn("Reference only", text)
        self.assertIn("last good", text)
        self.assertNotIn("half", text)

    def test_legacy_never_newer_than_versioned(self):
        text = self.versioned(card("a", "ROOT", "versioned"), "### 任务卡\n下一步：legacy\n")
        self.assertIn("Next: versioned", text)
        self.assertIn("Reference only", text)
        self.assertNotIn("下一步：legacy", text)
        self.assertIn("Reference only", self.run_legacy())

    def run_legacy(self):
        self.task(5, "### Task card\nNext: old style")
        return self.run_hook()

    def test_closed_tasks_show_status_and_evidence_only(self):
        for status in ("Done", "Cancelled"):
            with self.subTest(status):
                text = self.versioned(card("a", "ROOT", "SECRET", "Evidence: tests pass\nJobs: 99\n"), status=status)
                self.assertIn(f"({status})", text)
                self.assertIn("Acceptance evidence: tests pass", text)
                for absent in ("SECRET", "Jobs", "Before continuing"):
                    self.assertNotIn(absent, text)

    def test_only_in_progress_is_resumed(self):
        text = self.versioned(card("a", "ROOT", "wait"), status="To Do")
        self.assertIn("do not resume automatically", text)
        self.assertIn("Reference only", text)

    def test_resume_uses_current_revision_after_repaired_tail(self):
        self.branch("agent/test-t5")
        notes = card("a", "ROOT", "old") + card("b", "a", "partial", end=False) + card("c", "a", "verified")
        self.task(5, notes)
        text = self.run_hook(source="resume")
        self.assertIn("Next: verified", text)
        self.assertNotIn("Reference only", text)
        self.assertNotIn("partial", text)

    def test_example_and_comment_inside_a_card(self):
        example = "~~~~text\n" + card("fake", "ROOT", "decoy") + "~~~~\n<!-- log -->\nJobs: 174/83\n"
        text = self.versioned(card("v1", "ROOT", "real", example))
        self.assertIn("Next: real", text)
        self.assertIn("Jobs: 174/83", text)
        self.assertNotIn("decoy", text)

    def test_cancelled_task_with_no_card(self):
        self.branch("agent/test-t7")
        self.task(7, status="Canceled")
        text = self.run_hook()
        self.assertIn("do not resume", text)
        self.assertNotIn("append", text)

    def test_stale_session_and_nested_repo(self):
        root = card("base", "ROOT")
        text = self.versioned(root, card("new", "base", "11am"), card("late", "base", "10am"))
        self.assertIn("new, late", text)
        self.assertNotIn("10am", text)
        self.assertNotIn("11am", text)
        nested = self.root / "nested"
        subprocess.run(["git", "init", "-q", str(nested)], check=True)
        self.assertEqual(self.run_hook(nested), "")

    def test_chinese_goal_and_next_step(self):
        body = "### 任务卡\nRevision: v1\nParent: ROOT\n目标：验证对照\n下一步：先核对结果\n" + EOC
        text = self.versioned(body)
        self.assertIn("下一步：先核对结果", text)
        self.assertNotIn("Reference only", text)

    def test_failures_never_block(self):
        self.assertIn("Task card unavailable", self.run_hook(raw=b"not json"))
        self.assertIn("Task card unavailable", self.run_hook(raw=b"[]"))
        with tempfile.TemporaryDirectory() as empty:
            self.assertEqual(self.run_hook(empty), "")


if __name__ == "__main__":
    unittest.main()
