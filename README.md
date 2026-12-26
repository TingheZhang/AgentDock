# platform-core-ops

The repository contains the AgentDock platform integration and the portable
`platform-core-ops` skill. The standalone skill includes `SKILL.md`,
`references/`, and `scripts/`. The structured-handoff client has one source
in `tools/dual-memory-remote-pilot/outbox_client.py`. Installation copies that
same script to `scripts/outbox_client.py` so its examples work from the skill
directory. `tools/health_check.py` remains a legacy compatibility entry point.

For server and unit installation, see [docs/OPERATIONS.md](docs/OPERATIONS.md).
The skill itself does not authorize service restarts, registry writes, note
writes, or ingestion.

For configurable Linux memory backups, Git history and SQLite recovery,
read-only consistency checks and natural timer acceptance, see
[references/memory-reliability.md](references/memory-reliability.md). The
server-side tools are in `tools/memory-reliability/`; install and schedule them
only after verifying the actual source, private target and restore rehearsal.
Backup data and deployment configuration remain private.

For layered research-memory and literature synchronization, see
[references/literature-sync.md](references/literature-sync.md). The skill package
includes a project-bound review-only stdio MCP validator and a native Codex
app-server activation entry. They stage evidence candidates for human review;
authorized formal publication and structured handoff still use their existing
platform paths. No backend addresses, project data or credentials are shipped.

For selective retention of research dialogue, exact-byte provenance, and the
optional offline provenance check, see
[references/research-dialogue.md](references/research-dialogue.md). The checker is
[scripts/check_dialogue.py](scripts/check_dialogue.py) (standard library,
Python 3.9+, offline, read-only). It reads a private manifest and an archive that
embeds selected source text; keep those and the pin outside the installed skill,
the tests and Git. Any tests of it must use only synthetic fixtures.

For remote deployments with memory and knowledge services bound to the server's
loopback interface, follow [references/remote-access.md](references/remote-access.md).
The skill discovers the deployment's approved SSH tunnel or relay; other Agent
clients should use its verified local endpoint rather than assume direct access
to a remote service port.

## Install the skill

Run these commands from the repository root. They copy the handoff client from
its canonical source into the installed skill package.

For Codex:

```bash
install_dir="${HOME}/.codex/skills/platform-core-ops"
mkdir -p "$install_dir"
cp SKILL.md "$install_dir/"
cp -a references scripts "$install_dir/"
cp tools/dual-memory-remote-pilot/outbox_client.py "$install_dir/scripts/outbox_client.py"
```

For WorkBuddy:

```bash
install_dir="$HOME/.workbuddy/skills/platform-core-ops"
mkdir -p "$install_dir"
cp SKILL.md "$install_dir/"
cp -a references scripts "$install_dir/"
cp tools/dual-memory-remote-pilot/outbox_client.py "$install_dir/scripts/outbox_client.py"
```

Other clients can use the same files from this repository, or install the
same `SKILL.md`, references, scripts, and canonical handoff client into their
documented skills directory. Set `install_dir` to the selected install path
(the Codex path below is shown; use the WorkBuddy path when appropriate):

```bash
install_dir="${HOME}/.codex/skills/platform-core-ops"
python "$install_dir/scripts/outbox_client.py" --help
```
## Validate the package

```bash
python scripts/health_check.py --help
python scripts/health_check.py --self-test
python -B -m unittest discover -s tests -p "test_skill_package.py"
python -B -m unittest discover -s tests -p "test_research_sync.py"
python -B -m unittest discover -s tests -p "test_check_dialogue.py"
```

For a local note candidate, the read-only validator checks strict UTF-8,
frontmatter, a non-empty body, and optionally the complete file SHA-256:

```bash
python scripts/check_note.py candidate.md --json
read -r EXPECTED_SHA256 _ < trusted-manifest.sha256
python scripts/check_note.py published.md --sha256 "${EXPECTED_SHA256:?set EXPECTED_SHA256 from a trusted source manifest}" --json
```

The hash passed to the validator should come from a trusted source, such as a
verified transfer manifest or approved release digest. Do not compute the
expected value from the same file being checked.

For a deployment with a board, proxy, and MCP endpoint, provide the actual
configured URLs and unit name:

```bash
python scripts/health_check.py --json \
  --url "${LOOPBACK_URL:?set the configured loopback URL}" \
  --url "${PROXY_URL:?set the configured proxy URL}" \
  --mcp-url "${MCP_URL:?set the configured MCP URL}" \
  --unit "${READER_UNIT:?set the deployed reader unit}"
```

The health script is a read-only transport/protocol diagnostic. A successful
check does not establish browser layout, task ownership, Wiki freshness, or
acceptance of a separate workflow. Check the returned project identity.

Older callers may run `python tools/health_check.py --deep`. That entry point
delegates to the same implementation, warns that `--deep` is a legacy alias,
and requires explicit targets. It does not define default endpoints.
