# Task card and progress self-check

Use this for long-running work that may be compacted, resumed, or drift into
side branches. The card is a short working record inside the Backlog task. It
holds links and state only: formal decisions stay in Basic Memory, results stay
in their original evidence, and L5 handoff is unchanged.

## Write the card

Append a full snapshot to the task's implementation notes. Re-read the task
before writing. Give each snapshot a unique Revision (for example a UUID).
Use Parent: ROOT for the first versioned snapshot, then name the revision you
actually worked from. Never rebase stale work by simply naming the latest ID.
There is no lock on Backlog writes. Re-read after appending to detect conflicts.
The hook detects visible forks, not updates lost by the storage layer.

```bash
backlog task edit <task-id> --append-notes "$(cat card.md)"
```

In PowerShell, use `--append-notes (Get-Content -Raw card.md)`.

```text
### 任务卡
Revision: experiment-a-001
Parent: ROOT
目标：<一句话> · <已批准版本/链接>
当前假设：
最近证据：<结论 + 路径或提交号>
下一步：<一个动作，回答哪个科研问题>
运行中作业：<主机 + 作业 ID，或“无”>
已关闭支线：<支线：结论 · 证据 · 重开条件>
无新证据轮次：0
上次/下次双模型检查：
更新时间：<带时区>
<!-- TASK-CARD:END -->
```

Use the heading above or `### Task card`, followed by Revision and Parent.
Include one nonempty 目标 (Goal) and 下一步 (Next) and finish with the exact
end marker on its own line. Use plain text outside Markdown fences. Keep
each card below 1,600 characters. The hook treats old unversioned cards,
truncated text and a complete snapshot followed by a partial write as
reference only. To migrate, verify the approved goal and current job state
and append a complete first version with Parent: ROOT.

If two sessions branch from the same revision, no next action is selected.
Reconcile all open revisions against the approved goal and evidence, and
append a new complete snapshot with e.g. `Parent: v2a,v2b`. Duplicate IDs,
missing parents and malformed delimited records require manual reconciliation
using the Backlog CLI. Only In Progress tasks with a unique valid head can
resume automatically. Done and cancelled tasks show status and at most a short
evidence excerpt. Keep still-valid job IDs and closed branches on every update.
Do not include credentials or patient-level data.

Append a new card when:

- a round ends, the next step changes, or a job is submitted or finishes;
- a side branch opens (record the point to return to) or closes;
- the user changes the goal, or a periodic check is completed.

A side branch is closed only with a conclusion, its evidence, and the new
evidence that would justify reopening it. Do not reopen it for any other reason
unless the user asks.

## Self-check after two rounds without new evidence

A round is one batch of work that has finished and whose results were read.

- New evidence resets the counter to 0. Negative results, a ruled-out
  hypothesis, and a confirmed key limitation all count as new evidence.
- Commands run, files written, and code refactored do not count by themselves.
- Waiting for a running job is not a round.

When the counter reaches 2, the main agent checks its own direction before
starting the next batch: name the scientific question the batch answers and the
result that would change the plan. If there is none, return to the approved
goal, close the branch, or ask the user. Record the outcome and reset the
counter to 0.

This self-check does not call an external model, does not replace or reschedule
the project's periodic independent reviews, and never interrupts a running job.

## After compaction or resume

[scripts/task_card.py](../scripts/task_card.py) is a read-only `SessionStart`
hook for Codex and Claude Code. It finds the task from a branch named
`agent/<who>-<task-id>` (such as `agent/opus-t12-review`) and shows its verified
revision. On any other branch it lists the tasks in progress and does not guess.
Outside a Backlog project it prints nothing. It never blocks a session.

Without the hook, check the revision chain in the task yourself. In both cases,
follow the user's latest instruction first, and query the real state of listed
jobs before submitting or repeating one.

## Install the hook

A skill cannot run itself after compaction, so each client needs the hook once.
Merge the entry into the existing file and keep all other hooks. Use the
absolute path of the installed skill.

- Codex: `~/.codex/hooks.json`, then review and trust it in `/hooks`.
- Claude Code: the `hooks` key in `~/.claude/settings.json`.

```json
{
  "hooks": {
    "SessionStart": [
      {
        "matcher": "^(resume|compact)$",
        "hooks": [
          {
            "type": "command",
            "command": "python3 \"/path/to/platform-core-ops/scripts/task_card.py\"",
            "timeout": 15
          }
        ]
      }
    ]
  }
}
```

On Windows use `python` when `python3` is not available. To verify, compact a
session in a worktree whose task has a card, then ask for the next step. The
hook only reminds the agent; verify job status and goals against authoritative sources.

## Recovery tests

Run `python -B tests/test_task_card.py` for isolated fixtures. On a host with Git
and Backlog CLI on PATH, run
`AGENTDOCK_TEST_BACKLOG=1 python3 -B tests/test_task_card_backlog.py -v`.
The integration test creates a temporary Git project, appends a late conflicting
snapshot, reconciles both revisions, and verifies the Done status via the CLI.
For a client smoke test use synthetic data only. Change a random value in Next
after the first turn, compact, then ask for Goal and Next with no tools. Check
that the exact new value appears in the hook output and in the response.
