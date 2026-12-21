# On-demand remote memory access

Use the deployment's approved, already authenticated SSH alias. Both backends may remain bound to server loopback. The optional on-demand stdio MCP adapter runs a short, noninteractive SSH command for each supported service request. It opens no local forwarding socket, and needs no scheduled tunnel or background SSH session. Client startup may initialize MCP; this can make brief SSH calls even before a user asks a memory question. A client must support stdio MCP tools and install the adapter before the Skill can use it.

## Installation

An authorized operator installs `tools/memory-access/ssh_http_relay.py` on the platform host and creates an operator-owned configuration file with the approved loopback endpoints. Example (replace the illustrative port numbers with deployment values):

```json
{"basic_url":"http://127.0.0.1:19001/mcp","knowledge_url":"http://127.0.0.1:19002","knowledge_allow_write":false}
```

Keep the configuration private and avoid putting credentials in it. Install `scripts/ssh_memory_adapter.py` with the Skill on each authorized client. Configure two stdio MCP servers in the client's native settings, using the actual Python executable and installed local and remote paths. Example Codex TOML:

```toml
[mcp_servers.basic_memory_remote]
command = "python"
args = ["/path/to/ssh_memory_adapter.py", "--service", "basic", "--ssh-host", "approved-host", "--remote-relay", "/approved/ssh_http_relay.py", "--remote-config", "/approved/relay.json"]

[mcp_servers.knowledge_remote]
command = "python"
args = ["/path/to/ssh_memory_adapter.py", "--service", "knowledge", "--ssh-host", "approved-host", "--remote-relay", "/approved/ssh_http_relay.py", "--remote-config", "/approved/relay.json"]
```

On Windows, use the installed absolute Python path and correctly escaped TOML paths. The adapter suppresses the OpenSSH console window. SSH host verification and noninteractive authentication must already work. The Skill cannot install credentials or configure every Agent client automatically. Use the client's corresponding stdio MCP settings in other Agents.

## Use and verification

- For Basic Memory, use its native MCP tools through the configured server. Verify project identity with a scoped read. Research synchronization still uses the approved review gateway and a pending receipt remains subject to human review.
- For Knowledge, use `knowledge_request` with the documented method, exact route, JSON body and service ID if required. The default relay permits `GET /health` and explicit POST reads for Wiki list/get, raw and page listing/reading, graph/search, and code-graph list/get. A protected operation still requires the backend's existing authorization. Do not enable Wiki creation without authorization. An explicitly permitted synthetic test can enable `ONDEMAND_KNOWLEDGE_ALLOW_WRITE=1` and use a separately scoped key through the client's `KNOWLEDGE_SERVICE_KEY` environment variable, with the operator-side test config explicitly enabling mutations. Never copy live secrets into tool parameters or MCP configuration arguments.
- The adapter does not replay a failed or ambiguous write. Check the original receipt or read back the requested note before deciding whether a new operation is needed. An expired MCP session requires reconnecting the client.
- The adapter's operation allowlist is a guard against misuse of its own interface. An authorized unrestricted SSH shell can access the loopback services independently. SSH access and existing project writing rules remain necessary.
- Do not treat a successful SSH connection as a successful operation. Confirm actual service responses, readback and the scoped result. No local listening socket is required in this mode.

Clients lacking stdio MCP may use a separately approved, loopback-only forwarding connection while they are in use, with the same authentication and verification rules. Do not start an additional permanent tunnel merely because an older Skill describes one. Do not reopen the remote service on an external interface. Before removing an existing tunnel, verify all affected local clients have migrated and save a rollback configuration.
