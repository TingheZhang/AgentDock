"""Offline regression tests for registry-driven Backlog health checks."""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
PLATFORM = ROOT / "platform"
SPEC = importlib.util.spec_from_file_location("backlog_health", PLATFORM / "backlog_health.py")
health = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(health)


class FixtureHandler(BaseHTTPRequestHandler):
    response_mode = "ok"

    def do_GET(self):
        if self.path == "/api/config":
            if self.response_mode == "bad_status":
                self.send_error(502)
                return
            if self.response_mode == "bad_json":
                body = b"{not-json"
            elif self.response_mode == "not_object":
                body = b"[]"
            elif self.response_mode == "missing_name":
                body = b'{"port":1}'
            elif self.response_mode == "too_large":
                body = b'{"projectName":"sample","padding":"' + b"x" * 65550 + b'"}'
            else:
                body = b'{"projectName":"Sample Project"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.response_mode == "bad_status":
            self.send_error(502)
            return
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *_args):
        pass


class BacklogHealthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.servers = [ThreadingHTTPServer(("127.0.0.1", 0), FixtureHandler) for _ in range(3)]
        cls.board_port, cls.retired_port, cls.dashboard_port = [server.server_address[1] for server in cls.servers]
        cls.threads = [threading.Thread(target=server.serve_forever, daemon=True) for server in cls.servers]
        for thread in cls.threads:
            thread.start()

    @classmethod
    def tearDownClass(cls):
        for server in cls.servers:
            server.shutdown()
            server.server_close()
        for thread in cls.threads:
            thread.join(timeout=3)

    def registry(self, **updates):
        cfg = {
            "bind_ip": f"127.0.0.1,127.0.0.2",
            "dashboard_port": self.dashboard_port,
            "projects": [
                {"name": "active-board", "ui_port": self.board_port},
                {"name": "retired-board", "ui_port": self.retired_port, "retired": True},
            ],
        }
        cfg.update(updates)
        tmp = tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".json", delete=False)
        json.dump(cfg, tmp)
        tmp.close()
        self.addCleanup(Path(tmp.name).unlink, missing_ok=True)
        return tmp.name

    def test_active_config_schema_and_all_bind_hosts(self):
        cfg = health.load_registry(self.registry())
        list_cfg = health.load_registry(self.registry(bind_ip=["127.0.0.1", "127.0.0.2"]))
        self.assertEqual(list_cfg["_probe_hosts"], ["127.0.0.1", "127.0.0.2"])
        result = health.project_result(cfg["projects"][0], cfg["_probe_hosts"], 1)
        self.assertEqual(result["route"], "/api/config")
        self.assertTrue(result["hosts"]["127.0.0.1"]["healthy"])
        # A single unreachable alias does not hide a working loopback backend.
        self.assertTrue(result["loopback_healthy"])
        self.assertFalse(result["hosts"]["127.0.0.2"]["healthy"])
        self.assertEqual(result["hosts"]["127.0.0.2"]["status"], 0)

    def test_active_config_rejects_http_error_malformed_and_invalid_shapes(self):
        for mode, reason in [
            ("bad_status", "http"),
            ("bad_json", "invalid_json"),
            ("not_object", "invalid_config_shape"),
            ("missing_name", "missing_project_name"),
            ("too_large", "response_too_large"),
        ]:
            with self.subTest(mode=mode):
                FixtureHandler.response_mode = mode
                ok, status, actual = health.is_config_healthy(f"http://127.0.0.1:{self.board_port}/api/config", 1)
                self.assertFalse(ok)
                self.assertEqual(actual, reason)
                if mode == "bad_status":
                    self.assertEqual(status, 502)
                else:
                    self.assertEqual(status, 200)
        FixtureHandler.response_mode = "ok"

    def test_retired_and_dashboard_use_root_page(self):
        cfg = health.load_registry(self.registry())
        retired = health.project_result(cfg["projects"][1], ["127.0.0.1"], 1)
        dashboard = health.dashboard_result(self.dashboard_port, ["127.0.0.1"], 1)
        self.assertEqual(retired["route"], "/")
        self.assertEqual(dashboard["route"], "/")
        self.assertTrue(retired["loopback_healthy"])
        self.assertTrue(dashboard["hosts"]["127.0.0.1"]["healthy"])

    def test_healthcheck_reads_extra_registry_projects_and_dashboard(self):
        cfg_path = self.registry(projects=[
            {"name": "extra-board", "ui_port": self.board_port},
            {"name": "retired-board", "ui_port": self.retired_port, "retired": True},
        ])
        args = type("Args", (), {
            "registry": cfg_path,
            "unit": "agentdock-backlog.service",
            "startup_grace": 900,
            "timeout": 1,
        })()
        with mock.patch.object(health, "unit_age_seconds", return_value=30):
            report, status = health.check_health(args)
        self.assertEqual(status, 0)
        self.assertEqual([p["name"] for p in report["projects"]], ["extra-board", "retired-board"])
        self.assertTrue(report["dashboard"]["hosts"]["127.0.0.1"]["healthy"])
        self.assertIn("127.0.0.2", report["projects"][0]["hosts"])

    def test_startup_grace_is_bounded_and_failures_are_reported(self):
        FixtureHandler.response_mode = "bad_status"
        args = type("Args", (), {
            "registry": self.registry(projects=[{"name": "broken-board", "ui_port": self.board_port}]),
            "unit": "agentdock-backlog.service",
            "startup_grace": 900,
            "timeout": 1,
        })()
        with mock.patch.object(health, "unit_age_seconds", return_value=20):
            report, status = health.check_health(args)
        self.assertEqual(status, 0)
        self.assertFalse(report["healthy"])
        self.assertTrue(report["within_startup_grace"])
        with mock.patch.object(health, "unit_age_seconds", return_value=901):
            report, status = health.check_health(args)
        self.assertEqual(status, 1)
        self.assertFalse(report["within_startup_grace"])
        args.startup_grace = 1801
        with mock.patch.object(health, "unit_age_seconds", return_value=0):
            with self.assertRaises(health.HealthError):
                health.check_health(args)
        FixtureHandler.response_mode = "ok"

    def test_invalid_startup_grace_is_a_configuration_error(self):
        result = subprocess.run(
            [
                sys.executable,
                str(PLATFORM / "backlog_health.py"),
                "healthcheck",
                "--registry",
                self.registry(),
                "--startup-grace",
                "not-a-number",
            ],
            text=True,
            capture_output=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("startup grace must be an integer", result.stdout)

    def test_systemd_age_uses_mocked_systemctl_and_monotonic_clock(self):
        start = 1_000_000
        active = subprocess.CompletedProcess([], 0, "active\n", "")
        stamp = subprocess.CompletedProcess([], 0, f"{start}\n", "")
        with mock.patch.object(health.subprocess, "run", side_effect=[active, stamp]) as run:
            with mock.patch.object(health.time, "monotonic_ns", return_value=(start + 7_500_000) * 1000):
                self.assertEqual(health.unit_age_seconds("agentdock-backlog.service"), 7)
        self.assertEqual(run.call_count, 2)

    def test_registry_rejects_invalid_projects_and_ports(self):
        for cfg in [
            {"projects": None},
            {"projects": [{"name": "x", "ui_port": True}]},
            {"projects": [{"name": "x", "ui_port": 10}, {"name": "y", "ui_port": 10}]},
        ]:
            path = tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".json", delete=False)
            json.dump(cfg, path)
            path.close()
            self.addCleanup(Path(path.name).unlink, missing_ok=True)
            with self.subTest(cfg=cfg):
                with self.assertRaises(health.HealthError):
                    health.load_registry(path.name)

    def test_healthcheck_shell_uses_mocked_systemctl_without_backlog_restart(self):
        bash_candidates = [Path("/bin/bash"), Path(r"C:\Program Files\Git\bin\bash.exe")]
        bash = next((item for item in bash_candidates if item.is_file()), None)
        if bash is None:
            self.skipTest("Bash is unavailable")
        if os.name == "nt":
            self.skipTest("Unix systemd command cannot be launched natively from Windows")
        with tempfile.TemporaryDirectory() as td:
            fakebin = Path(td) / "bin"
            fakebin.mkdir()
            log = Path(td) / "systemctl.log"
            start_usec = __import__("time").monotonic_ns() // 1000
            systemctl = fakebin / "systemctl"
            systemctl.write_text(
                "#!/bin/sh\n"
                "if [ \"$2\" = \"is-active\" ]; then echo active; exit 0; fi\n"
                f"if [ \"$2\" = \"show\" ]; then echo {start_usec}; exit 0; fi\n"
                "printf '%s\\n' \"$*\" >> \"$MOCK_SYSTEMCTL_LOG\"\n",
                encoding="utf-8",
            )
            ss = fakebin / "ss"
            ss.write_text(
                "#!/bin/sh\n"
                "printf '%s\\n' 'LISTEN 0 1 127.0.0.1:8421 0.0.0.0:*' "
                "'LISTEN 0 1 127.0.0.1:8765 0.0.0.0:*'\n",
                encoding="utf-8",
            )
            for script in (systemctl, ss):
                script.chmod(0o755)
            registry = self.registry(
                bind_ip="127.0.0.1",
                projects=[{"name": "sample", "ui_port": self.board_port}],
                dashboard_port=self.dashboard_port,
            )
            env = os.environ.copy()
            env.update({
                "PATH": str(fakebin) + os.pathsep + env.get("PATH", ""),
                "PLATFORM_ROOT": str(ROOT).replace("\\", "/"),
                "AGENTDOCK_REGISTRY": registry.replace("\\", "/"),
                "PYTHON_BIN": sys.executable.replace("\\", "/"),
                "MOCK_SYSTEMCTL_LOG": str(log).replace("\\", "/"),
                "AGENTDOCK_BACKLOG_STARTUP_GRACE_SEC": "900",
            })
            result = subprocess.run(
                [str(bash), str(PLATFORM / "systemd" / "agentdock-healthcheck.sh")],
                env=env,
                text=True,
                capture_output=True,
                timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            calls = log.read_text(encoding="utf-8") if log.exists() else ""
            self.assertNotIn("restart agentdock-backlog", calls)
            self.assertNotIn("restart agentdock-knowledge", calls)
            self.assertNotIn("restart agentdock-basic-memory", calls)
            self.assertIn('"healthy": true', result.stderr)

            FixtureHandler.response_mode = "bad_status"
            env["AGENTDOCK_BACKLOG_STARTUP_GRACE_SEC"] = "0"
            unhealthy = subprocess.run(
                [str(bash), str(PLATFORM / "systemd" / "agentdock-healthcheck.sh")],
                env=env,
                text=True,
                capture_output=True,
                timeout=30,
            )
            FixtureHandler.response_mode = "ok"
            self.assertEqual(unhealthy.returncode, 1, unhealthy.stderr)
            self.assertIn('"healthy": false', unhealthy.stderr)
            calls = log.read_text(encoding="utf-8") if log.exists() else ""
            self.assertNotIn("restart agentdock-backlog", calls)
            self.assertNotIn("restart agentdock-knowledge", calls)
            self.assertNotIn("restart agentdock-basic-memory", calls)

            ss.write_text("#!/bin/sh\nexit 7\n", encoding="utf-8")
            unavailable_ss = subprocess.run(
                [str(bash), str(PLATFORM / "systemd" / "agentdock-healthcheck.sh")],
                env=env,
                text=True,
                capture_output=True,
                timeout=30,
            )
            self.assertEqual(unavailable_ss.returncode, 1, unavailable_ss.stderr)
            self.assertIn("ss failed", unavailable_ss.stderr)
            calls = log.read_text(encoding="utf-8") if log.exists() else ""
            self.assertNotIn("restart agentdock-knowledge", calls)
            self.assertNotIn("restart agentdock-basic-memory", calls)

    def test_shell_entrypoints_never_restart_backlog_as_a_group(self):
        check = (PLATFORM / "systemd" / "agentdock-healthcheck.sh").read_text(encoding="utf-8")
        supervisor = (PLATFORM / "agentdock-backlog-supervise.sh").read_text(encoding="utf-8")
        unit = (PLATFORM / "systemd" / "agentdock-backlog.service").read_text(encoding="utf-8")
        self.assertNotIn("restart agentdock-backlog", check)
        self.assertNotIn("6420 6421 6422", check)
        self.assertIn('"$HEALTH" healthcheck', check)
        self.assertIn("backlog_health.py", supervisor)
        self.assertIn("project_probe_loopback", supervisor)
        self.assertNotIn("kill -9", supervisor)
        self.assertIn("project_probe", supervisor)
        self.assertIn("ExecStart=/bin/bash", unit)
        self.assertIn("ExecReload=/bin/bash", unit)
        self.assertIn("Environment=PLATFORM_ROOT=$PLATFORM_ROOT", unit)
        self.assertIn('"$local_loopback" != "0"', supervisor)
        self.assertIn('2>"$LOGDIR/probe-$name.stderr"', supervisor)
        self.assertIn("dashboard_probe_loopback", supervisor)
        self.assertIn("ss is unavailable", check)
        self.assertIn('SS_SNAPSHOT="$(ss -tln 2>/dev/null)"', check)
        self.assertIn('grep -qE "$1 " <<< "$SS_SNAPSHOT"', check)


if __name__ == "__main__":
    unittest.main()
