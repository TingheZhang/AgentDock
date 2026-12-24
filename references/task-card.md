# Task card and progress self-check

Use this for long-running work that may be compacted, resumed, or drift into
side branches. The card is a short working record inside the Backlog task. It
holds links and state only: formal decisions stay in Basic Memory, results stay
in their original evidence, and L5 handoff is unchanged.

## Write the card

Append a complete card to the task's implementation notes. The newest card is
the current one, so carry every still-valid line forward, including closed
branches. Appending keeps the earlier cards as history.

```bash
backlog task edit <task-id> --append-notes "$(cat card.md)"
```

In PowerShell, use `--append-notes (Get-Content -Raw card.md)`.

```text
### 任务卡
目标：<一句话> · <已批准版本/链接>
当前假设：
最近证据：<结论 + 路径或提交号>
下一步：<一个动作，回答哪个科研问题>
运行中作业：<主机 + 作业 ID，或“无”>
已关闭支线：<支线：结论 · 证据 · 重开条件>
无新证据轮次：0
上次/下次双模型检查：
更新时间：<带时区>
```

`### Task card` is accepted as well, and field names may use the project's
language. Keep the card under 1,800 characters; the hook truncates longer ones.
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
`agent/<who>-<task-id>` (such as `agent/opus-t12-review`) and shows its newest
card. On any other branch it lists the tasks in progress and does not guess.
Outside a Backlog project it prints nothing. It never blocks a session.

Without the hook, read the newest card in the task yourself. In both cases,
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
        "matcher": "resume|compact",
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
hook only reminds the agent; an outdated card is shown as it was written.
