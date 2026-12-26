# Changelog

## 2026-12-26 — selective research dialogue retention

- Add a short guide, `references/research-dialogue.md`, for selective retention
  of research dialogue: minimum-scope selection, exact-byte versions, roles,
  separate claim, verification and decision-authority checks, corrections, and
  private pointers for sensitive originals. Link it from the skill and
  literature-sync; raw dialogue stays out of gateways, public Git and handoff.
- Add an optional offline, standard-library check, `scripts/check_dialogue.py`
  (Python 3.9+). It reads private selected source text embedded in an archive and
  a manifest verified against an independent pin, and prints counts only.
- Document that the checker verifies structure, not real authority or truth.

## 2026-12-24 — task card recovery after compaction

- Add a task card convention in Backlog notes: goal, evidence, next step, jobs,
  closed branches with reopen conditions, and periodic-check times.
- Add `scripts/task_card.py`, a read-only `SessionStart` hook for Codex and
  Claude Code that shows the newest card after compaction or resume.
- Add a self-check after two finished rounds without new evidence. Existing
  periodic independent reviews are unchanged.

## 2026-12-24 — board exposure, handoff retry, and port ownership fixes

- Reader, board proxy, Basic Memory unit and example registry now default to
  loopback. Remote access needs an SSH tunnel or an explicit bind address.
- Project boards always go through `kb-proxy.py`, which rejects cross-origin
  requests and unknown host names (`AGENTDOCK_ALLOWED_HOSTS` adds names).
  This is not a login: hosts that can reach a non-loopback bind can still write.
- Notes and Wiki pages no longer render `javascript:` and similar links.
- The handoff gate recovers when a page was stored but its ledger write was
  lost; the outbox client stops after `--max-attempts` and can be requeued.
- `bb-ports.sh` stops only processes it started and fails when a registered
  port is taken, instead of silently moving to the next port.

## 2026-12-21 — remote memory SSH access guidance

- Route remote memory and knowledge tasks through the deployment's approved
  SSH loopback tunnel or scoped relay, preserving backend authentication and
  write approval. Add portable discovery, verification and reconnection guidance.

## 2026-12-20 — research memory synchronization candidate package

- Add layered research-memory and literature evidence routing, project and
  source version binding, identifier matching, pending evidence and bounded handoff.
- Add a review-only stdio MCP validation and immutable local candidate entry.
- Add automatic intent routing through the native Codex skill catalog and typed
  skill activation; require actual candidate receipt and explicit project scope.
- Document the separation between candidate staging and approved backend
  publication, and the remaining implicit activation and writer coverage limits.

## 2026-12-20 — configurable memory reliability and knowledge governance

- Add Linux working-tree, Git history, and SQLite backup and restore tools with
  explicit mount identity, independent manifests, and private recovery targets.
- Add read-only consistency reports and guidance for actual timer acceptance.
- Preserve verified SQLite extension dependencies and reachable linked worktree
  history in companion snapshots.
- Clarify Basic Memory formal authority and Wiki's on-demand presentation role;
  pause new Wiki creation unless authorized, retaining historical pages and services.

## 2026-12-14 — portable health, note validation, and skill installation

- Added strict UTF-8 note validation guidance and a read-only validator.
- Fixed standalone skill context references and documented portable handoff
  client installation.
- Replaced fixed socket-only Backlog checks with bounded HTTP probes from the registry, including active-board /api/config validation, dashboard checks, and startup grace.
- Kept Backlog recovery scoped per project and made bind-alias failures visible without restarting a healthy loopback service.

## 2026-12-10 — external note publication guidance

- Documented MCP-first note mutations, same-filesystem staging, device/hash
  checks, atomic publication, and bounded readback verification.
- Recorded the open-writer versus watcher replacement race and clarified that
  local writeback gates require verification of the installed implementation.

## 2026-10-06 — repaired package

- Fixed invalid YAML frontmatter and removed unsupported `agent_created`.
- Added the missing registry, knowledge, known-issues, and health-check
  resources.
- Corrected the current target name, isolated recovery behavior, project-add
  duplicate handling, SQLite path distinction, and code-graph snapshot scope.
- Added read-only HTTP/MCP checks with negative controls and explicit limits.
- Tightened MCP lifecycle checking, removed guessed default endpoints, and
  rejected non-positive timeouts and incomplete tools/list responses.
- Added JSON-RPC version/error validation, finite-response scope, and invalid
  URL/NaN/Inf timeout handling.

## 2026-10-06 — governance repair on current main

- **Base:** `a2613d3d614812dec612ac1cee4f51c8929be9f3` (GitHub `main` at
  review start).
- Replaced the duplicate `tools/health_check.py` implementation with a
  compatibility delegator to `scripts/health_check.py`; legacy `--deep` now
  warns and requires explicit targets.
- Corrected current target and supervisor wording, added a historical marker to
  superseded review material, and removed tracked usernames, absolute local
  paths, and real IPs in favor of placeholders.
- Verification: quick validation, Python compile, canonical and legacy help /
  self-test, explicit-target negative controls, and a generic local MCP
  protocol probe. Deployment-specific evidence remains outside this package.

## 2026-10-06 — unit boundary clarification

- Added sanitized read-only supervisor/unit evidence at
  the prior review artifact, including effective
  `Type=simple`/`ExecStart`, MainPID association, stop/start and signal/exit
  branches, and source hashes with the limitation that disk hashes do not
  prove every running child loaded that revision.
- Documented the real unit boundary: `Restart=always` plus
  `KillMode=control-group` means a unit/supervisor stop can affect the whole
  service group; no fault drill was run and zero interruption is not claimed.
- Documented that `bb-ports.sh do_start <project>` still refreshes and starts
  the shared dashboard after the selected project, so project recovery has a
  possible shared-dashboard impact.
- README now gives the concrete WorkBuddy path
  `~/.workbuddy/skills/platform-core-ops/` and quotes placeholder URLs.
## 2026-11-07 — structured handoff export

- Added the generic loopback structured-handoff gate adapter, configuration
  example, focused tests, handoff reference, and sanitized acceptance summary.
- Updated the platform skill to discover structured handoff routing without
  granting external-send or production-mutation permission.
- Export contains no deployment credentials, tokens, databases, raw sessions,
  runtime logs, private host addresses, or absolute user paths.

## 2026-11-07 — portable client follow-up

- Added the durable single-worker outbox client and mock regression coverage
  for enqueue, ACK/retry, status, owner binding, and gate readback workflows.
- Disabled ambient HTTP proxy use for loopback gate calls and documented
  generic token-file, workspace preparation, tunnel, and bounded-worker rules.

## 2026-11-07 - AgentDock debranding follow-up

- Removed the remaining legacy vendor-specific public paths and historical
  artifacts; retained the original LICENSE attribution unchanged.
- Clarified that systemd unit templates must be rendered with real absolute
  paths before installation, and documented the old-unit-to-AgentDock-unit
  migration order.


## 2026-12-21 - Windows background SSH guidance

- Document hidden, supervised SSH forwarding on Windows, shared tunnel lifetime, reconnect and real endpoint verification.


## On-demand SSH memory access

- Add portable stdio MCP client and operator-side loopback relay. Each supported service request runs one bounded SSH command, with no permanent local tunnel. Keep the read-only Knowledge policy, SSH trust, backend authorization and formal research-sync review.
