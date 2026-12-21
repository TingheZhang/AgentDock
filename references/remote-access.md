# Remote memory and knowledge access

When working with a remote platform, discover its private deployment profile and approved host alias, service ports, local forwarding ports, and scoped review relay. These values vary by deployment. A remote memory service may listen only on the server loopback interface. Prefer the existing authorized tunnel or relay; if none is available, obtain the missing deployment connection details before proceeding.

## Establish or reuse SSH forwarding

Use an already authenticated, host-key-verified SSH connection. For two services, one loopback-only tunnel may look like this (set all variables to the approved deployment values):

```bash
ssh -N -T -o BatchMode=yes -o ExitOnForwardFailure=yes \
  -o ServerAliveInterval=30 -o ServerAliveCountMax=3 \
  -o GatewayPorts=no \
  -L "127.0.0.1:${LOCAL_MEMORY_PORT}:127.0.0.1:${REMOTE_MEMORY_PORT}" \
  -L "127.0.0.1:${LOCAL_KNOWLEDGE_PORT}:127.0.0.1:${REMOTE_KNOWLEDGE_PORT}" \
  "$APPROVED_SSH_ALIAS"
```

Reuse an existing supervised tunnel when present; verify local port ownership and loopback binding before starting another. Configure the Agent's Basic Memory MCP URL to the forwarded endpoint, typically `http://127.0.0.1:<local-memory-port>/mcp`. The forwarded knowledge HTTP base URL is typically `http://127.0.0.1:<local-knowledge-port>`; use its documented API prefix. Preserve the backend's existing authentication; never copy secrets into prompts, command arguments, or public documentation. SSH authenticates the remote connection, while backend authorization and the project's write approval still govern operations. A local forwarded endpoint must be accessible only from the intended client host; local users/processes retain whatever permissions the backend grants.

## Validate before syncing

- Check the tunnel's real local listen address and owner. A listening socket by itself is insufficient.
- For MCP, perform initialize, initialized notification and tools/list with the negotiated headers; then perform a scoped read of the intended project and confirm the result. Follow [knowledge.md](knowledge.md) for protocol and write verification.
- For the knowledge endpoint, validate its documented health and project identity with existing authorization. A protected operation should reject missing or invalid authorization. Do not test production mutation without approval.
- For a remote research-memory candidate, discover the deployment's authorized staged request manifest and scoped SSH relay using its private profile. Follow [literature-sync.md](literature-sync.md); the public local gate stages review candidates and does not ship a remote server or deployment-specific relay command. Formal publication and temporary handoff still require their approved procedures.
- If the tunnel fails, restore the approved connection and revalidate project identity before retrying. Retain the original request/receipt ID to avoid duplicate writes. Report unavailable connection details or stale source bindings explicitly. Do not reopen backend listeners or silently switch to a direct remote address.

No host aliases, private ports, credentials, or project data are included in the public Skill. Keep machine-specific connection settings in the private deployment profile and client configuration.


## Windows background tunnel behavior

An SSH local forward must stay connected while clients use the forwarded endpoints. One supervised SSH connection can carry multiple forwards and serve authorized local Agents without invoking a model. Reuse it instead of starting one process per request.

An interactive Windows scheduled task that directly launches `ssh.exe` may create a console window at startup or reconnect. Where supported, use an approved GUI-subsystem launcher (for example, `pythonw.exe` with `subprocess.CREATE_NO_WINDOW`, `SW_HIDE`, and a blocking wait that returns the child's exit code). Preserve the exact approved SSH arguments, explicit loopback bindings, batch mode, forwarding failure behavior, keepalives and the existing supervised restart/logon configuration. Only stop an owned tunnel process when necessary and verify afterward that the real listeners are loopback-only, the process has no visible main window, and the actual service endpoints answer. Keep bounded troubleshooting logs private. Avoid duplicate tunnels, bypassing host-key checks, or creating a visible console on every retry.
