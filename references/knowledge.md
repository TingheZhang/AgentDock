# Notes, Wiki, and MCP boundaries

Basic Memory is the formal knowledge and research-decision source, with the
Markdown notes directory as its authoritative source files. Research numbers
must remain traceable to original evidence and scope. Wiki serves on-demand
presentation; consult Basic Memory for conflicts or unverified versions.
Pause new Wiki creation unless reauthorized, retain historical content and
existing access. The main
TencentDB Agent Memory SQLite database is `wiki/knowledge.db`; the Wiki engine
keeps a separate `index.db` in each Wiki data directory for page/search index
state. Do not substitute one for the other or repair a stale copy by writing
to an unverified path.

The reader is read-only. A note or Wiki change is a separate authorized
operation and may require an explicit ingest or index step. Do not claim that
notes, Wiki pages, code snapshots, and tasks automatically propagate.

For remote deployments, first discover the authorized SSH tunnel or relay and
validate the local forwarded endpoint as described in
[remote-access.md](remote-access.md). Retain the backend's existing authentication
and knowledge-write approval boundary. A remote listening port is not an access contract.

For Basic Memory MCP, initialize first and retain the returned session header.
Then send the `notifications/initialized` notification and call `tools/list`
with the negotiated `MCP-Protocol-Version` and session. A bare `tools/list`
request is not a valid health check. For JSON-RPC responses, require a
successful `result` with the expected protocol/capability fields; an HTTP 200
error envelope is a failure. See the [MCP lifecycle specification](https://modelcontextprotocol.io/specification/2025-03-26/basic/lifecycle)
for the protocol sequence and version negotiation. The bundled probe accepts
one finite JSON response or finite SSE data response; it is not a long-lived
stream client.

For Wiki or reader APIs, check the project and Wiki identity in the response.
Transport success does not prove attribution, freshness, or page correctness.
Do not expose service keys or bearer tokens in logs.

When notes overlap or ownership is disputed, follow the applicable project
`AGENTS.md` and existing ownership contract. Do not invent a locking service;
coordinate writes through the existing repository/agent workflow.

## External note publication

For an authorized note mutation, initialize the Basic Memory MCP session first
and prefer `write_note`/`edit_note`. Before publishing a local Markdown file,
run the bundled read-only validator:

```bash
python scripts/check_note.py candidate.md --json
read -r EXPECTED_SHA256 _ < trusted-manifest.sha256
python scripts/check_note.py candidate.md --sha256 "${EXPECTED_SHA256:?set EXPECTED_SHA256 from a trusted source manifest}" --json
```

Set `EXPECTED_SHA256` from a trusted source, such as a verified transfer
manifest or approved release digest. Do not compute the expected value from the
same file being checked. The validator rejects invalid UTF-8, a Unicode
replacement character, unclosed frontmatter delimiters, an empty body, and a
mismatched expected whole-file hash. It checks the presence of frontmatter
delimiters, but does not parse YAML syntax or validate fields. Use it against
the complete candidate before publishing and against the published file after
readback. Review literal escape sequences such as
`\\r\\n` in headings: they are ordinary text unless the caller converts
them into actual line breaks.

For filesystem publication, write the complete candidate to a same-filesystem
staging name that is not a Markdown watcher target. Validate `st_dev`, strict
UTF-8, expected bytes, and the SHA-256 before using `os.replace`. Retain a
verified backup and preserve the existing frontmatter and permalink unless an
authorized edit explicitly changes them. An open writer file descriptor can
outlive a watcher’s replacement; version checks and append-only writes do not
make that race safe.

After publication, compare the disk file's expected hash and body, including
the ending or a predeclared canary. Then use bounded readback/index checks and
confirm the project/path identity, complete note body or its SHA-256, and final
text. MCP may canonicalize frontmatter, so compare both frontmatter and body
according to the operation. A stale index is separate from the source file:
never overwrite a newer disk file with older indexed content. Record actual
errors when readback/index remains unverified; do not infer causes from a
timeout. Keep existing permalinks where possible. A full rebuild requires its
own stability check. Any local writeback gate is deployment-specific, not an
upstream setting; verify the installed implementation and live configuration
before relying on it.
