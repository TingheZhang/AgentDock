#!/usr/bin/env python3
"""Read-only health probes for registry-driven project boards and dashboard."""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

MAX_CONFIG_BYTES = 65536
DEFAULT_STARTUP_GRACE = 900
MAX_STARTUP_GRACE = 1800
DEFAULT_TIMEOUT = 5.0


class HealthError(Exception):
    """Raised when health probe configuration or telemetry is invalid."""


def load_registry(path):
    try:
        with open(path, "r", encoding="utf-8") as stream:
            config = json.load(stream)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise HealthError(f"cannot read registry: {exc}") from exc

    if not isinstance(config, dict):
        raise HealthError("registry must be a JSON object")

    projects = config.get("projects")
    if not isinstance(projects, list):
        raise HealthError("registry projects must be a list")

    seen_names = set()
    seen_ports = set()
    for project in projects:
        if not isinstance(project, dict):
            raise HealthError("each project entry must be an object")
        name = project.get("name")
        port = project.get("ui_port")
        if (
            not isinstance(name, str)
            or not name.strip()
            or any(ord(char) < 32 for char in name)
        ):
            raise HealthError("each project requires a nonempty printable string name")
        if name in seen_names:
            raise HealthError(f"duplicate project name: {name}")
        seen_names.add(name)
        if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
            raise HealthError(f"project {name!r} has an invalid ui_port")
        if port in seen_ports:
            raise HealthError(f"duplicate project port: {port}")
        seen_ports.add(port)
        if not isinstance(project.get("retired", False), bool):
            raise HealthError(f"project {name!r} has an invalid retired flag")

    dashboard = config.get("dashboard_port")
    if dashboard is not None and (
        not isinstance(dashboard, int)
        or isinstance(dashboard, bool)
        or not 1 <= dashboard <= 65535
    ):
        raise HealthError("dashboard_port must be an integer from 1 to 65535")
    if dashboard in seen_ports:
        raise HealthError("dashboard_port duplicates a project ui_port")

    hosts = config.get("bind_ip") or "127.0.0.1"
    if isinstance(hosts, str):
        hosts = hosts.split(",")
    if not isinstance(hosts, list):
        raise HealthError("bind_ip must be a string or list of strings")

    normalized_hosts = []
    for host in ["127.0.0.1", *hosts]:
        if (
            not isinstance(host, str)
            or not host.strip()
            or any(ord(char) < 32 for char in host)
        ):
            raise HealthError("bind_ip contains an invalid host")
        host = host.strip()
        if host not in normalized_hosts:
            normalized_hosts.append(host)

    return {**config, "_probe_hosts": normalized_hosts}


def get_response(url, timeout, limit=MAX_CONFIG_BYTES):
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    # Local/private service probes should not be intercepted by environment proxies.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=timeout) as response:
            return response.status, response.read(limit + 1)
    except urllib.error.HTTPError as exc:
        return exc.code, b""
    except (TimeoutError, OSError, urllib.error.URLError):
        return 0, b""


def is_config_healthy(url, timeout):
    status, body = get_response(url, timeout)
    if status != 200:
        return False, status, "http"
    if len(body) > MAX_CONFIG_BYTES:
        return False, status, "response_too_large"
    try:
        config = json.loads(body.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        return False, status, "invalid_json"
    if not isinstance(config, dict):
        return False, status, "invalid_config_shape"
    project_name = config.get("projectName")
    if not isinstance(project_name, str) or not project_name.strip():
        return False, status, "missing_project_name"
    return True, status, "ok"


def is_page_healthy(url, timeout):
    status, _body = get_response(url, timeout)
    return status == 200, status, "ok" if status == 200 else "http"


def probe_hosts(hosts, port, route, timeout, checker):
    urls = {host: f"http://{host}:{port}{route}" for host in hosts}
    results = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, len(hosts))) as pool:
        futures = {
            host: pool.submit(checker, url, timeout)
            for host, url in urls.items()
        }
        for host, future in futures.items():
            healthy, status, reason = future.result()
            results[host] = {
                "healthy": healthy,
                "status": status,
                "reason": reason,
            }
    return results


def project_result(project, hosts, timeout, loopback_only=False):
    route = "/" if project.get("retired", False) else "/api/config"
    checker = is_page_healthy if route == "/" else is_config_healthy
    probe_hosts_list = ["127.0.0.1"] if loopback_only else hosts
    probe = probe_hosts(probe_hosts_list, project["ui_port"], route, timeout, checker)
    return {
        "name": project["name"],
        "port": project["ui_port"],
        "route": route,
        "loopback_healthy": probe["127.0.0.1"]["healthy"],
        "hosts": probe,
    }


def dashboard_result(port, hosts, timeout, loopback_only=False):
    probe_hosts_list = ["127.0.0.1"] if loopback_only else hosts
    probe = probe_hosts(probe_hosts_list, port, "/", timeout, is_page_healthy)
    return {
        "name": "dashboard",
        "port": port,
        "route": "/",
        "loopback_healthy": probe["127.0.0.1"]["healthy"],
        "hosts": probe,
    }


def unit_age_seconds(unit):
    try:
        state = subprocess.run(
            ["systemctl", "--user", "is-active", unit],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if state.returncode or state.stdout.strip() != "active":
            raise HealthError(f"unit {unit!r} is not active")
        stamp = subprocess.run(
            [
                "systemctl",
                "--user",
                "show",
                unit,
                "--property=ActiveEnterTimestampMonotonic",
                "--value",
            ],
            capture_output=True,
            text=True,
            timeout=5,
        )
        start_usec = int(stamp.stdout.strip())
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        raise HealthError(f"cannot determine unit age for {unit!r}: {exc}") from exc
    if start_usec <= 0:
        raise HealthError(f"cannot determine unit age for {unit!r}")
    now_usec = time.monotonic_ns() // 1000
    return max(0, int((now_usec - start_usec) / 1_000_000))


def check_health(args):
    if not 0 <= args.startup_grace <= MAX_STARTUP_GRACE:
        raise HealthError(
            f"startup grace must be between 0 and {MAX_STARTUP_GRACE} seconds"
        )
    config = load_registry(args.registry)
    projects = [
        project_result(project, config["_probe_hosts"], args.timeout)
        for project in config["projects"]
    ]
    dashboard = None
    if config.get("dashboard_port") is not None:
        dashboard = dashboard_result(
            config["dashboard_port"], config["_probe_hosts"], args.timeout
        )

    age = unit_age_seconds(args.unit)
    healthy = all(
        all(host["healthy"] for host in project["hosts"].values())
        for project in projects
    )
    if dashboard is not None:
        healthy = healthy and all(
            host["healthy"] for host in dashboard["hosts"].values()
        )
    within_grace = age < args.startup_grace
    status = 0 if healthy or within_grace else 1
    return {
        "unit": args.unit,
        "unit_age_seconds": age,
        "startup_grace_seconds": args.startup_grace,
        "within_startup_grace": within_grace,
        "healthy": healthy,
        "projects": projects,
        "dashboard": dashboard,
    }, status


def check_project(args):
    config = load_registry(args.registry)
    project = next(
        (item for item in config["projects"] if item["name"] == args.name), None
    )
    if project is None:
        raise HealthError(f"unknown project: {args.name}")
    result = project_result(
        project, config["_probe_hosts"], args.timeout, args.loopback_only
    )
    result["healthy"] = all(
        host["healthy"] for host in result["hosts"].values()
    )
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0 if result["healthy"] else 1


def check_dashboard(args):
    config = load_registry(args.registry)
    port = config.get("dashboard_port")
    if port is None:
        raise HealthError("registry has no dashboard_port")
    result = dashboard_result(
        port, config["_probe_hosts"], args.timeout, args.loopback_only
    )
    result["healthy"] = all(
        host["healthy"] for host in result["hosts"].values()
    )
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0 if result["healthy"] else 1


def parse_startup_grace(value):
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise HealthError("startup grace must be an integer") from exc


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    health = commands.add_parser(
        "healthcheck", help="probe configured endpoints without restarting Backlog"
    )
    health.add_argument("--registry", default=os.environ.get("AGENTDOCK_REGISTRY"))
    health.add_argument("--unit", default="agentdock-backlog.service")
    health.add_argument("--startup-grace")
    health.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT)

    project = commands.add_parser("project", help="probe one configured project")
    project.add_argument("--registry", default=os.environ.get("AGENTDOCK_REGISTRY"))
    project.add_argument("--name", required=True)
    project.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT)
    project.add_argument("--loopback-only", action="store_true")

    dashboard = commands.add_parser("dashboard", help="probe the dashboard root page")
    dashboard.add_argument("--registry", default=os.environ.get("AGENTDOCK_REGISTRY"))
    dashboard.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT)
    dashboard.add_argument("--loopback-only", action="store_true")

    args = parser.parse_args(argv)
    if not args.registry:
        parser.error("--registry or AGENTDOCK_REGISTRY is required")

    try:
        if not 0.1 <= args.timeout <= 30:
            raise HealthError("timeout must be between 0.1 and 30 seconds")
        if args.command == "project":
            return check_project(args)
        if args.command == "dashboard":
            return check_dashboard(args)
        grace_value = args.startup_grace
        if grace_value is None:
            grace_value = os.environ.get(
                "AGENTDOCK_BACKLOG_STARTUP_GRACE_SEC", DEFAULT_STARTUP_GRACE
            )
        args.startup_grace = parse_startup_grace(grace_value)
        report, status = check_health(args)
        print(json.dumps(report, ensure_ascii=False, sort_keys=True))
        return status
    except HealthError as exc:
        print(json.dumps({"healthy": False, "error": str(exc)}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
