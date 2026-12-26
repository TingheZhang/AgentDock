"""Opt-in integration test with the installed Backlog CLI and a disposable Git repo."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "task_card.py"


@unittest.skipUnless(os.environ.get("AGENTDOCK_TEST_BACKLOG") == "1", "requires Backlog CLI")
class BacklogRecoveryTests(unittest.TestCase):
    def test_backlog_recovery(self):
        cli = shutil.which("backlog")
        self.assertIsNotNone(cli, "Install backlog on PATH before running this integration test")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        env = dict(os.environ, HOME=tmp.name, USERPROFILE=tmp.name, GIT_CONFIG_NOSYSTEM="1", CI="1", NO_COLOR="1")

        def run(*args, data=b""):
            result = subprocess.run(args, cwd=root, input=data, capture_output=True, timeout=15, env=env)
            self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace")[:500])
            return result.stdout

        def append(revision, parent, action):
            note = (f"### Task card\nRevision: {revision}\nParent: {parent}\n"
                    f"Goal: verify controls\nNext: {action}\n<!-- TASK-CARD:END -->")
            run(cli, "task", "edit", "1", "--append-notes", note)

        def context(source):
            event = {"cwd": tmp.name, "hook_event_name": "SessionStart", "source": source}
            output = run(sys.executable, "-I", "-B", str(SCRIPT), data=json.dumps(event).encode())
            return json.loads(output)["hookSpecificOutput"]["additionalContext"]

        run("git", "init", "-q", "-b", "agent/test-t1")
        run("git", "config", "--local", "user.name", "Synthetic")
        run("git", "config", "--local", "user.email", "synthetic@example.invalid")
        run(cli, "init", "Synthetic", "--defaults")
        run(cli, "task", "create", "Synthetic", "-s", "In Progress")
        append("a", "ROOT", "first")
        append("b", "a", "second")
        self.assertIn("Next: second", context("compact"))
        append("old", "a", "stale")
        conflict = context("resume")
        self.assertIn("ambiguous", conflict)
        self.assertNotIn("Next:", conflict)
        append("m", "b,old", "resolved")
        self.assertIn("Next: resolved", context("compact"))
        run(cli, "task", "edit", "1", "-s", "Done")
        closed = context("resume")
        self.assertIn("do not resume", closed)
        self.assertNotIn("Next:", closed)


if __name__ == "__main__":
    unittest.main()
