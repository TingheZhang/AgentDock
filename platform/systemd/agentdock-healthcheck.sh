#!/usr/bin/env bash
# Registry-driven health check. Project recovery stays with the supervisor.
set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PLATFORM_DIR="${PLATFORM_ROOT:+$PLATFORM_ROOT/platform}"
[[ -n "$PLATFORM_DIR" ]] || PLATFORM_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
REGISTRY="${AGENTDOCK_REGISTRY:-$PLATFORM_DIR/ports.json}"
PYTHON_BIN="${PYTHON_BIN:-python3}"
HEALTH="$PLATFORM_DIR/backlog_health.py"
BACKLOG_UNIT="${AGENTDOCK_BACKLOG_UNIT:-agentdock-backlog.service}"
STARTUP_GRACE="${AGENTDOCK_BACKLOG_STARTUP_GRACE_SEC:-900}"

log() { printf '%s healthcheck: %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" >&2; }
port_listening() {
  grep -qE "$1 " <<< "$SS_SNAPSHOT"
}

if [[ ! -r "$REGISTRY" || ! -r "$HEALTH" ]]; then
  log "ERROR: registry or health probe is not readable (registry=$REGISTRY)"
  exit 2
fi
SS_READY=0
SS_SNAPSHOT=""
if ! command -v ss >/dev/null 2>&1; then
  log "ERROR: ss is unavailable; skipping checks for independent services to avoid false restarts"
  fail=1
elif SS_SNAPSHOT="$(ss -tln 2>/dev/null)"; then
  SS_READY=1
else
  log "ERROR: ss failed; skipping checks for independent services to avoid false restarts"
  fail=1
fi
[[ -n "${fail:-}" ]] || fail=0

# The timer never restarts the Backlog group. The supervisor probes individual
# projects and owns project-scoped recovery.
probe_output="$("$PYTHON_BIN" "$HEALTH" healthcheck \
  --registry "$REGISTRY" --unit "$BACKLOG_UNIT" --startup-grace "$STARTUP_GRACE")"
probe_status=$?
if [[ -n "$probe_output" ]]; then
  log "Backlog probe: $probe_output"
fi
if [[ "$probe_status" -eq 1 ]]; then
  log "ERROR: configured Backlog endpoint is unhealthy; scoped supervisor owns recovery"
  fail=1
elif [[ "$probe_status" -ne 0 ]]; then
  log "ERROR: Backlog health probe failed with status $probe_status"
  fail=1
elif grep -q '"healthy": false' <<< "$probe_output"; then
  log "WARN: endpoint failures are within startup grace; health is not yet passed"
fi

# Keep the existing recovery policy for the two independent services.
if [[ "$SS_READY" -eq 1 ]] && ! port_listening ':8421'; then
  log "8421 DOWN -> restart agentdock-knowledge"
  systemctl --user restart agentdock-knowledge.service || fail=1
fi
if [[ "$SS_READY" -eq 1 ]] && ! port_listening ':8765'; then
  log "8765 DOWN -> restart agentdock-basic-memory"
  systemctl --user restart agentdock-basic-memory.service || fail=1
fi

if [[ "$fail" -eq 0 && ! "$probe_output" =~ '"healthy": false' ]]; then
  log "health checks passed"
fi
exit "$fail"
