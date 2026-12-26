# Research memory and literature synchronization

Use this workflow for natural-language requests to sync research memory, update the literature layer, record literature evidence, or read back a review receipt. Resolve the project from the actual project context. Read its AGENTS.md, current memory entry and authoritative evidence first.

For an authorized remote platform, consult [remote-access.md](remote-access.md)
and its private deployment profile. Use the documented SSH-backed scoped review
relay when available, or an authorized local staging workflow. Do not invent a
remote relay command or bypass the gate with a generic memory writer. The
portable local entry below remains available for a reviewed local manifest.

When a source derives from a research dialogue, first read
[research-dialogue.md](research-dialogue.md). It governs selective retention,
exact-byte provenance, roles, and the rule that raw dialogue never enters this
gate. Only sanitized, authorized derivatives may be submitted here.

| Layer | Responsibility |
|---|---|
| L0 | Navigation and links |
| L1 | Current state and next actions |
| L2 | Literature and external evidence |
| L3 | Internal experiments, negative results, decisions and hypotheses |
| L4 | Historical records and original evidence |
| L5 | Temporary structured session handoff in ai-memory |

Classify each source item, possibly in several layers, preserving original paths, source versions and the connection to the existing evidence. Basic Memory is the formal authority. L5 remains temporary. Wiki is an on-demand reader. Do not automatically promote unverified evidence, overwrite existing literature or change research decisions. Extract DOI, PMID or traceable link, title/year, author claim, relevant evidence, position, scope/limitations, verification status, explicit claim/GAP/experiment association and Mendeley ID if actually present. Unknown fields remain absent. Bibliographic access alone does not establish full-text verification. Conflicts and unknown sources remain pending; duplicate DOI variants retain individual source spans.

## Review-only MCP entry

Create a private manifest in a trusted local directory with the complete source and current canonical L2 Markdown. Use paths relative to the manifest directory, separate from the pending directory, and SHA-256 values independently verified from the approved source versions. Example (placeholders must be replaced):

```json
{
  "project": "example-project",
  "source_id": "approved-source-id",
  "source": "source.md",
  "l2": "literature.md",
  "source_sha256": "REPLACE_WITH_APPROVED_HASH",
  "l2_sha256": "REPLACE_WITH_APPROVED_HASH",
  "pending_dir": "pending"
}
```

Canonical literature sections use headings such as `### LIT-EXAMPLE-0001` and explicit DOI, PMID, title or source lines. Use UTF-8 with distinct nonempty source lines, disambiguating repeated literal lines before validation. The validator conservatively treats explicit HTTP links as citation candidates. Semantic evidence verification, ambiguous references, and new stable IDs require review.

```bash
python scripts/research_memory_sync.py --manifest private-manifest.json
```

This stdio MCP service exposes `read_sync_context`, `validate_sync`, `submit_sync`, and `read_sync_receipt`. Read context first. The returned context supplies trusted project, source ID, SHA-256 values, source and L2. Agent candidate JSON must have exactly `project`, `source_id`, `source_sha256`, `l2_sha256`, `mentions`, and `routes`. Mentions are objects with `excerpt` (literal whole source line), `fields` (literal substrings of that line), and `evidence_state: "pending_review"`. Allowed fields are title, year, author_claim, relevant_content, position, limitations, association, source_type, verification_date, and mendeley_id. Each route is `{ "excerpt": "literal source line", "layer": "L2" }`; cover every nonempty line and associate each mention with L2. For L5, provide at most one <=512-character structured handoff line. No citations means an empty mentions list and normal non-L2 routing. `validate_sync` does not write. `submit_sync` creates one immutable local pending JSON per source ID/version; exact replay returns the existing receipt, changed evidence requires review. A receipt is `pending_review`, never a formal knowledge publication. The program does not publish to Basic Memory or ai-memory and does not expose generic write tools. Use `--read-only` for a receipt-only MCP session; the native readback entry selects this automatically.

After review and authorization, use [knowledge.md](knowledge.md) for formal Basic Memory publication and [structured-handoff.md](structured-handoff.md) for bounded L5 handoff. Preserve links to the verified source and candidate receipt. Read back actual backend changes and record Git/CHANGELOG as authorized. Do not upload raw session transcripts. Direct MCP writes and filesystem uploads remain separate paths; this gate applies only to calls routed through it.

## Codex native activation

Requires Python 3.11+ and a Codex version exposing the native `skills/list`, `thread/start`, `turn/start` app-server protocol with typed skill input. Install the skill according to the repository README, or put it in the trusted project's `.agents/skills/platform-core-ops/`. Select the exact installed candidate. If the native catalog has several enabled copies of the same skill, resolve the duplicate using normal client configuration before invoking; the entry fails closed rather than guessing.

Run from the research project with the installed skill directory selected, for example:

```bash
skill_dir="$HOME/.codex/skills/platform-core-ops"
python "$skill_dir/scripts/native_research_sync.py" \
  --workspace . --skill "$skill_dir/SKILL.md" --manifest private-manifest.json \
  --request "Sync research memory and record literature evidence"
```

Set `--skill` to the exact native catalog path, and optionally `--codex` to an installed executable. If intentionally testing an isolated copy, `--disable-skill` can name a specific duplicate `SKILL.md` to disable for this invocation only. The client recognizes sync/readback intent, scans the native catalog, adds the native `type:skill` input to a fresh thread and requires an actual gated receipt. User text contains no injected skill body. Use a trusted workspace and review its configuration before running; the native client may create a project trust entry as part of its normal behavior. This is a client-driven native activation path. Autonomous model selection from a bare prompt and platform-wide direct-writer enforcement are not established. Only the local review-candidate stage is included here; production adapters must use the authorized existing workflows.
