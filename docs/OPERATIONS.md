# Operations

This guide describes the example user services included in this checkout. Adapt
the registry and user paths to the host where the checkout will run.

## Layout and endpoints

Set PLATFORM_ROOT to the root of the AgentDock checkout, the directory that
contains platform/, docs/, and references/. The registry at
platform/ports.json is the runtime source for project directories and UI ports.
Create it from platform/ports.example.json and configure it for the host.

| Endpoint | Source |
|---|---|
| Project boards | Each project's ui_port in ports.json |
| Aggregate dashboard | dashboard_port in ports.json |
| Knowledge service | Configured unit; the example uses port 8421 |
| Basic Memory MCP | Configured unit; the example uses port 8765 |

The health probe checks an active project board's /api/config response and
validates its JSON identity. Retired projects are checked at /. It checks the
dashboard at / and probes the loopback and configured bind addresses. The
project supervisor owns project-scoped recovery.

When a board shows no tasks, check that its registry path points to the
directory where the task is stored and that the directory has its Backlog
configuration. When notes are missing from a project panel, check that the
project's knowledge.note_subdirs entry matches the note path below the
configured notes root.

## Network exposure

The example units and registry default to 127.0.0.1. The boards, reader and
Basic Memory have no login, so prefer an SSH tunnel. To expose one on a trusted
network anyway:

- Boards and dashboard: add addresses to bind_ip in ports.json. Open them by
  IP address, or list DNS names (such as Tailscale MagicDNS names) in
  AGENTDOCK_ALLOWED_HOSTS, comma-separated, in agentdock-backlog.service.
- Reader: set AGENTDOCK_READONLY_BIND in agentdock-readonly.service.

The injected knowledge panel links to port 6424 on the same host, so remote
panel links need the reader to be exposed or tunnelled as well.

A project's ui_port is fixed. If another program holds it, bb-ports.sh reports
FAIL and leaves that program running.

## Shell scripts and user units

The repository tracks shell scripts as regular files. A checkout may not have
the executable bit set. Shell scripts use LF line endings, enforced by
.gitattributes.

From the repository root, install the health-check wrapper at the path used by
agentdock-healthcheck.service. Keep bb-ports.sh, the Backlog supervisor, and
backlog_health.py inside platform/. The health-check script calls the Python
probe from that checkout.

    cd /path/to/AgentDock
    export PLATFORM_ROOT="$(pwd -P)"
    export HOME_DIR="$HOME"

    mkdir -p "$HOME_DIR/.config/systemd/user"
    install -m 0755 "$PLATFORM_ROOT/platform/systemd/agentdock-healthcheck.sh" \
      "$HOME_DIR/.config/systemd/user/agentdock-healthcheck.sh"
    chmod +x "$PLATFORM_ROOT/platform/bb-ports.sh" \
      "$PLATFORM_ROOT/platform/agentdock-backlog-supervise.sh" \
      "$HOME_DIR/.config/systemd/user/agentdock-healthcheck.sh"

Render only the two unit files with the variables they use. Do not run
envsubst on shell scripts because their $VARIABLE expressions must remain for
runtime.

    render_dir="$(mktemp -d)"
    envsubst '$HOME_DIR $PLATFORM_ROOT' \
      < "$PLATFORM_ROOT/platform/systemd/agentdock-backlog.service" \
      > "$render_dir/agentdock-backlog.service"
    envsubst '$HOME_DIR $PLATFORM_ROOT' \
      < "$PLATFORM_ROOT/platform/systemd/agentdock-healthcheck.service" \
      > "$render_dir/agentdock-healthcheck.service"

Check that the unit files have no unresolved path variables and that every
referenced script and Python probe exists. Run the verifier before installing
the units:

    if grep -nE '\$(HOME_DIR|PLATFORM_ROOT)' "$render_dir"/*.service; then
      printf '%s\n' "Unresolved unit variables remain."
      exit 1
    fi
    test -x "$PLATFORM_ROOT/platform/bb-ports.sh"
    test -x "$PLATFORM_ROOT/platform/agentdock-backlog-supervise.sh"
    test -f "$PLATFORM_ROOT/platform/backlog_health.py"
    test -x "$HOME_DIR/.config/systemd/user/agentdock-healthcheck.sh"
    systemd-analyze verify \
      "$render_dir/agentdock-backlog.service" \
      "$render_dir/agentdock-healthcheck.service"

After reviewing the rendered files and backing up any existing units, install
them and reload the user manager:

    install -m 0644 "$render_dir/agentdock-backlog.service" \
      "$HOME_DIR/.config/systemd/user/agentdock-backlog.service"
    install -m 0644 "$render_dir/agentdock-healthcheck.service" \
      "$HOME_DIR/.config/systemd/user/agentdock-healthcheck.service"
    systemctl --user daemon-reload

No timer is included for agentdock-healthcheck.service. It is a oneshot unit.
Run it manually with systemctl --user start agentdock-healthcheck.service, or
invoke it from a separately configured scheduler.

## Health checks and recovery

AGENTDOCK_BACKLOG_STARTUP_GRACE_SEC defaults to 900 seconds and accepts values
from 0 through 1800. The health check allows this grace period after the
Backlog unit starts before reporting its endpoints as unhealthy.

The Python probe at platform/backlog_health.py is read-only. The shell wrapper also checks whether the independent knowledge and Basic
Memory example ports 8421 and 8765 are listening. If either port is absent, it
may restart that service unit. A failed project board is handled by the Backlog
supervisor at project scope; the health-check unit does not restart the entire
Backlog service group.

Use the endpoint configured for each service to confirm HTTP status and
identity. A listening socket or systemctl is-active result alone does not
prove that an endpoint is healthy.

Read recent logs through the user manager:

    journalctl --user -u agentdock-backlog.service --since '15 minutes ago'
    journalctl --user -u agentdock-healthcheck.service --since '15 minutes ago'
    journalctl --user -u agentdock-knowledge.service --since '15 minutes ago'
    journalctl --user -u agentdock-basic-memory.service --since '15 minutes ago'

Keep credentials, runtime state, and rendered host-specific configuration out
of source control and logs.
