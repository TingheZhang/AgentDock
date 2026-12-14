#!/usr/bin/env bash
# agentdock-backlog-supervise.sh -- supervise Backlog.md project boards and dashboard
# with isolated, per-project self-healing (eliminating cascading whole-platform restarts).
#
# Architecture:
#   1. Reads projects, ports, and bind IP dynamically from ports.json.
#   2. Periodically probes every project UI and dashboard from loopback.
#   3. If a project's loopback endpoint fails, it restarts
#      ONLY that specific project via `bb-ports.sh start|stop <name>`.
#   4. Other projects are not restarted when one project's loopback probe fails.
#   5. Circuit breaker: if a project fails 3 times consecutively, it cools down for
#      60s to prevent rapid flapping/thrashing, keeping the rest of the platform stable.
#   6. Clean shutdown: handles SIGTERM / SIGINT by cleanly stopping all children and
#      exiting with code 0 so systemd recognizes a clean stop.

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PLATFORM="${PLATFORM_ROOT:+$PLATFORM_ROOT/platform}"
[[ -n "$PLATFORM" ]] || PLATFORM="$(cd "$SCRIPT_DIR" && pwd)"
BB="$PLATFORM/bb-ports.sh"
if [[ -n "${AGENTDOCK_REGISTRY:-}" ]]; then REGISTRY="$AGENTDOCK_REGISTRY"; else REGISTRY="$PLATFORM/ports.json"; fi
if [[ -n "${PYTHON_BIN:-}" ]]; then :; else PYTHON_BIN=python3; fi
HEALTH="$PLATFORM/backlog_health.py"
if [[ ! -r "$REGISTRY" || ! -r "$HEALTH" ]]; then
  echo "supervise: ERROR: registry or health probe is not readable" >&2
  exit 2
fi
STATE="$PLATFORM/.state"
PIDS="$STATE/pids"
LOGDIR="$STATE/logs"
POLL_INTERVAL=5
MAX_RETRIES=3
COOL_DOWN_SEC=60

log() { printf '%s supervise: %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" >&2; }

# Run bb-ports.sh with output directed to a log file
bb_run() {
  local action="$1"; shift
  local out="$LOGDIR/supervise-$action.log"
  mkdir -p "$LOGDIR"
  /bin/bash "$BB" "$action" "$@" > "$out" 2>&1
  local rc=$?
  sed 's/^/  /' "$out" >&2
  return $rc
}

read_projects() {
  "$PYTHON_BIN" -c '
import json, sys
try:
    with open(sys.argv[1], encoding="utf-8") as stream:
        cfg = json.load(stream)
    projects = cfg["projects"]
    if not isinstance(projects, list):
        raise ValueError("projects must be a list")
    for project in projects:
        name, port = project.get("name"), project.get("ui_port")
        if not isinstance(name, str) or not name.strip() or any(ord(c) < 32 for c in name):
            raise ValueError("invalid project name")
        if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
            raise ValueError("invalid project ui_port")
        print(chr(9).join((name, str(port))))
except Exception as exc:
    sys.stderr.write("invalid project registry: " + str(exc))
    sys.exit(1)
' "$REGISTRY"
}

read_dashboard_port() {
  "$PYTHON_BIN" -c '
import json, sys
try:
    cfg = json.load(open(sys.argv[1]))
    print(cfg.get("dashboard_port") or "")
except Exception:
    print("")
' "$REGISTRY"
}

DPORT="$(read_dashboard_port)"

project_probe() {
  "$PYTHON_BIN" "$HEALTH" project --registry "$REGISTRY" --name "$1" --timeout 5
}

project_probe_loopback() {
  "$PYTHON_BIN" "$HEALTH" project --registry "$REGISTRY" --name "$1" --timeout 5 --loopback-only
}

dashboard_probe_loopback() {
  "$PYTHON_BIN" "$HEALTH" dashboard --registry "$REGISTRY" --timeout 5 --loopback-only
}

probe_loopback_state() {
  "$PYTHON_BIN" -c 'import json,sys; d=json.load(sys.stdin); v=d.get("loopback_healthy");
if not isinstance(d,dict) or not isinstance(v,bool): raise ValueError("missing boolean loopback_healthy")
print("1" if v else "0")' <<< "$1" 2>/dev/null
}

probe_all_ok() {
  "$PYTHON_BIN" -c 'import json,sys; d=json.load(sys.stdin); v=d.get("healthy");
if not isinstance(d,dict) or not isinstance(v,bool): raise ValueError("missing boolean healthy")
print("1" if v else "0")' <<< "$1" 2>/dev/null
}

heal_project() {
  local name="$1" port="$2"
  log "ISOLATED HEAL: project '$name' on port $port is unhealthy. Restarting ONLY this project..."
  bb_run stop "$name"
  sleep 1
  bb_run start "$name"
  sleep 3
  local new_probe
  new_probe="$(project_probe_loopback "$name")"
  if [[ "$(probe_loopback_state "$new_probe")" == "1" ]]; then
    log "ISOLATED HEAL: project '$name' recovered (validated endpoint)"
    return 0
  else
    log "WARNING: project '$name' failed endpoint validation: $new_probe"
    return 1
  fi
}

heal_dashboard() {
  local dport="$1"
  log "ISOLATED HEAL: dashboard on port $dport is unhealthy. Restarting dashboard..."
  bb_run stop dashboard
  sleep 1
  bb_run start dashboard
  sleep 3
  local new_probe new_state
  new_probe="$(dashboard_probe_loopback 2>"$LOGDIR/dashboard-probe.stderr")"
  new_state="$(probe_loopback_state "$new_probe" || true)"
  if [[ "$new_state" == "1" ]]; then
    log "ISOLATED HEAL: dashboard on port $dport successfully recovered (HTTP 200)"
    return 0
  else
    log "WARNING: dashboard restart failed loopback validation: ${new_probe:-$(cat "$LOGDIR/dashboard-probe.stderr" 2>/dev/null)}"
    return 1
  fi
}

do_stop() {
  log "stopping all children"
  bb_run stop
}

case "${1:-run}" in
  stop)
    do_stop
    exit 0
    ;;

  run)
    log "starting via $BB start"
    if ! bb_run start; then
      log "ERROR: bb-ports.sh start failed"
      exit 1
    fi

    sleep 3
    log "platform started, entering isolated supervision loop (poll every ${POLL_INTERVAL}s)"

    TRAP=0
    on_term() { TRAP=1; log "received SIGTERM, will clean up and exit 0"; }
    on_int()  { TRAP=1; log "received SIGINT, will clean up and exit 0"; }
    trap on_term TERM
    trap on_int  INT

    declare -A FAIL_COUNT
    declare -A LAST_HEAL_TIME

    while [[ "$TRAP" -eq 0 ]]; do
      _waited=0
      while [[ "$_waited" -lt "$POLL_INTERVAL" && "$TRAP" -eq 0 ]]; do
        sleep 1
        _waited=$((_waited + 1))
      done
      [[ "$TRAP" -ne 0 ]] && break

      now=$(date +%s)

      # Check each project individually
      while IFS=$'\t' read -r name port; do
        [[ -n "$name" && -n "$port" ]] || continue
        [[ "$TRAP" -ne 0 ]] && break

        project_status="$(project_probe "$name" 2>"$LOGDIR/probe-$name.stderr")"
        probe_rc=$?
        local_loopback="$(probe_loopback_state "$project_status" || true)"
        local_all="$(probe_all_ok "$project_status" || true)"
        if [[ "$probe_rc" -gt 1 || ( "$local_loopback" != "0" && "$local_loopback" != "1" ) || ( "$local_all" != "0" && "$local_all" != "1" ) ]]; then
          probe_error="$(cat "$LOGDIR/probe-$name.stderr" 2>/dev/null)"
          log "ERROR: project probe returned invalid evidence for '$name'; no restart requested: ${probe_error:-$project_status}"
          continue
        fi

        if [[ "$local_loopback" == "1" ]]; then
          FAIL_COUNT["$name"]=0
          if [[ "$local_all" != "1" ]]; then
            log "WARN: configured bind host failed for '$name'; loopback is healthy, so no project restart was requested: $project_status"
          fi
          continue
        fi

        [[ "$TRAP" -ne 0 ]] && break

        # Failure detected
        retries="${FAIL_COUNT[$name]:-0}"
        last_time="${LAST_HEAL_TIME[$name]:-0}"
        elapsed=$(( now - last_time ))

        if [[ "$retries" -ge "$MAX_RETRIES" && "$elapsed" -lt "$COOL_DOWN_SEC" ]]; then
          continue
        fi

        if [[ "$retries" -ge "$MAX_RETRIES" && "$elapsed" -ge "$COOL_DOWN_SEC" ]]; then
          FAIL_COUNT["$name"]=0
          retries=0
        fi

        log "DEFECT DETECTED on project '$name' (port $port): loopback endpoint unhealthy (attempt $((retries + 1))/$MAX_RETRIES)"
        FAIL_COUNT["$name"]=$(( retries + 1 ))
        LAST_HEAL_TIME["$name"]=$now

        heal_project "$name" "$port"

        if [[ "${FAIL_COUNT[$name]}" -ge "$MAX_RETRIES" ]]; then
          log "WARNING: project '$name' reached max retries ($MAX_RETRIES). Cooling down for ${COOL_DOWN_SEC}s to prevent thrashing. Other projects remain active."
        fi
      done < <(read_projects)

      [[ "$TRAP" -ne 0 ]] && break

      # Check dashboard
      if [[ -n "$DPORT" ]]; then
        dash_probe="$(dashboard_probe_loopback 2>"$LOGDIR/dashboard-probe.stderr")"
        dash_state="$(probe_loopback_state "$dash_probe" || true)"
        if [[ "$dash_state" == "1" ]]; then
          FAIL_COUNT["dashboard"]=0
        elif [[ "$dash_state" != "0" ]]; then
          dash_error="$(cat "$LOGDIR/dashboard-probe.stderr" 2>/dev/null)"
          log "ERROR: dashboard probe returned invalid evidence; no restart requested: ${dash_error:-$dash_probe}"
        else
          if [[ "$TRAP" -eq 0 ]]; then
            d_retries="${FAIL_COUNT[dashboard]:-0}"
            d_last="${LAST_HEAL_TIME[dashboard]:-0}"
            d_elapsed=$(( now - d_last ))

            if [[ "$d_retries" -lt "$MAX_RETRIES" || "$d_elapsed" -ge "$COOL_DOWN_SEC" ]]; then
              if [[ "$d_retries" -ge "$MAX_RETRIES" ]]; then
                FAIL_COUNT["dashboard"]=0
                d_retries=0
              fi
              log "DEFECT DETECTED on dashboard (port $DPORT): loopback endpoint unhealthy (attempt $((d_retries + 1))/$MAX_RETRIES)"
              FAIL_COUNT["dashboard"]=$(( d_retries + 1 ))
              LAST_HEAL_TIME["dashboard"]=$now
              heal_dashboard "$DPORT"
            fi
          fi
        fi
      fi
    done

    do_stop
    log "exited cleanly on signal"
    exit 0
    ;;

  *)
    echo "Usage: $0 {run|stop}" >&2
    exit 2
    ;;
esac
