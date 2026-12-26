---
name: platform-core-ops
description: >-
  Operate and diagnose a multi-project research platform with Backlog boards,
  a read-only notes and Wiki reader, project-scoped code-graph snapshots, and
  approved structured session-handoff transport discovery. Use for platform
  health checks, project registration, service wiring, deployment verification,
  or handoff routing. Also use for research memory synchronization, literature
  evidence, structured handoff, and selective research dialogue retention
  (科研对话原文归档、科研对话原文留存、同行建议与评议归属、决策追溯). Do not use it as permission to mutate production.
---

# Platform core operations

This skill is an operations guide for the integration layer. It is not the
complete platform source tree. Read the applicable project `AGENTS.md` before
editing a project, and treat user-provided authorization as the scope for
mutations. A skill does not grant permission to restart services, edit data, or
write a registry.

## Facts that prevent silent failures

- Basic Memory is the formal knowledge and research-decision source. Wiki is
  an on-demand presentation layer; preserve existing Wiki history and access,
  pause new Wiki creation unless explicitly authorized, and verify uncertain
  Wiki summaries against formal knowledge and original evidence.
- For research-memory synchronization, first read
  [references/literature-sync.md](references/literature-sync.md). Route source
  material to the applicable memory layers, preserve literature identifiers
  and evidence provenance, and validate the candidate before any approved write.
  When the scoped `research_sync` MCP is configured, call `read_sync_context`
  first and follow its candidate contract. For sync call `submit_sync` after
  validation; for readback call `read_sync_receipt`. A pending receipt requires
  human review before publication. Do not use a generic writer to bypass it.
- For remote knowledge or memory synchronization, read
  [references/remote-access.md](references/remote-access.md) before connecting.
  Discover the deployment's approved SSH alias, loopback forward or scoped
  relay. Use its forwarded local endpoint and verify actual protocol identity;
  never assume the server's memory ports are reachable directly.

- A listening socket is not service health. Require an HTTP response and check
  the expected project or service identity.
- The effective user unit is under `~/.config/systemd/user/`; a repository unit
  is only a source file until copied and reloaded by an authorized operation.
- The current target is `agentdock-platform.target`. The Backlog supervisor is
  `agentdock-backlog.service`; reader, knowledge, and Basic Memory are separate
  units.
- Current board ports are registry data. Discover names, ports, bind addresses,
  and project paths from `ports.json`; do not hard-code a project name.
- The project context map is derived from the active registry and current
  project roots; it is not a second Backlog or registry source. Keep the task
  directory, platform code root, notes/Wiki roots, and code-graph scope
  distinct.
- Recovery is project-scoped in the current supervisor. The 2026-10-06 read-only
  unit/source check found the effective `Type=simple` and current `ExecStart`;
  `heal_project` calls `stop <name>` then `start <name>`. This is source and
  unit evidence, not a fault-drill guarantee. With `Restart=always` and
  `KillMode=control-group`, stopping the supervisor/unit can affect the whole
  service group, so zero interruption cannot be claimed. Inspect the service
  tool and restart only the affected project when that is authorized.
- Notes are Markdown source files. The main knowledge SQLite database is
  `wiki/knowledge.db`; each Wiki also has its own `index.db` in its Wiki data
  directory. These stores are distinct and are not automatically synchronized.
- For authorized external Markdown publication, use the atomic staging and
  readback procedure in `references/knowledge.md`. Validate the complete
  candidate as strict UTF-8 with `scripts/check_note.py` before publishing.

## Safe workflow

1. Read the applicable project and platform `AGENTS.md` and identify the
   owning repository, task ID, and allowed files.
2. Inspect the live unit and registry before choosing a command. Use `--help`
   for the installed `bb-ports.sh` interface; do not assume a release's CLI.
3. For a new project, use one registry path only: run the current
   `bb-ports.sh add <name> <path> <group> <port>` after confirming its help and
   authorization, then add the project's knowledge mapping through the
   approved registry workflow. Do not hand-add the same project first: `add`
   rejects duplicate names.
4. Verify loopback upstream and each configured proxy address separately with
   HTTP checks. A 200 response still needs an identity/content check. Resolve
   listening PIDs by matching the requested address and port; never select an
   arbitrary `head -1` PID when multiple listeners exist.
5. For changes, verify the real endpoint and record task ID, commit, run or
   deployment evidence, produced artifact/version, and browser or API
   acceptance evidence as applicable. A task status or merge alone is not a
   result. Append the project CHANGELOG according to its contract.
6. For repeatable context checks, first discover whether the platform provides
   `project_context.py` and read that deployment's `--help`. This CLI is
   optional and is not included in this skill package. If present, use the
   configured project lookup and the documented `map`, `provenance`,
   `snapshot`, and read-only `check` commands. If absent, record that the
   check is unavailable and map the project manually from its active registry.
   Never infer a passing snapshot or invent a second root flag. Missing
   baselines, permissions, and unavailable GUI evidence remain
   `NOT_VERIFIED`. Do not follow symlinks or include runtime state, tokens,
   large data, results, or lockbox files.
7. For structured handoff discovery, read
   [references/structured-handoff.md](references/structured-handoff.md) only
   when the request concerns the deployed handoff transport. It documents the
   installed entrypoints and safety boundary; it does not authorize enqueue,
   resend, service changes, or external sharing.
8. For long-running work, keep a task card in the Backlog task and append a new
   one when a round ends, the next step changes, or a side branch closes. After
   compaction or resume, read the newest card and check listed jobs before
   acting. After two finished rounds without new evidence, check the direction
   before starting the next batch. Follow
   [references/task-card.md](references/task-card.md).

## References

- Read [references/registry.md](references/registry.md) before registry or
  project changes.
- Read [references/knowledge.md](references/knowledge.md) before notes, Wiki,
  MCP, or database work.
- Read [references/remote-access.md](references/remote-access.md) before
  reaching a remote memory or knowledge service.
- Read [references/literature-sync.md](references/literature-sync.md) for
  research memory and literature synchronization, including the review-only
  MCP gate and native Codex activation entry.
- Read [references/research-dialogue.md](references/research-dialogue.md)
  before retaining, archiving, or auditing a research dialogue, or before
  deriving a review from one. It covers selective retention, exact-byte
  provenance, and the optional offline provenance check.
- Read [references/task-card.md](references/task-card.md) for long-running
  tasks, recovery after compaction, closing side branches, and installing the
  `SessionStart` hook.
- Read [references/memory-reliability.md](references/memory-reliability.md)
  before backup, recovery rehearsal, consistency checks, or timer acceptance.
- Read [references/known-issues.md](references/known-issues.md) before
  recovery, proxy refresh, or deployment claims.
- Use [scripts/health_check.py](scripts/health_check.py) for transport and
  protocol checks. It is read-only and does not replace page, task ownership,
  or browser acceptance.
- Read [references/project-context.md](references/project-context.md) before
  using an optional project-context utility or preparing a manual project map.
- Use [scripts/check_note.py](scripts/check_note.py) to check strict UTF-8,
  frontmatter, non-empty body, and an optional complete-file SHA-256 before or
  after an authorized note publication.


