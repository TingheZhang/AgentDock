"""Focused tests for ssh_memory_adapter. Run: python -m unittest -v test_ssh_memory_adapter.py

A fake ssh executable (Python script) records argv and stdin per call and replays
scripted responses from a temp JSON file. No network, no real SSH.
"""
from __future__ import annotations

import sys as _path_sys
from pathlib import Path as _Path
_path_sys.path.insert(0, str(_Path(__file__).resolve().parents[1] / 'scripts'))

import io
import json
import os
import shlex
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ssh_memory_adapter as adapter  # noqa: E402

FAKE_SSH = r'''
import json, os, sys, time
log = os.environ["FAKE_SSH_LOG"]
n = 0
if os.path.exists(log):
    with open(log, encoding="utf-8") as f:
        n = sum(1 for _ in f)
stdin = sys.stdin.buffer.read().decode("utf-8")
with open(log, "a", encoding="utf-8") as f:
    f.write(json.dumps({"argv": sys.argv[1:], "stdin": stdin, "pid": os.getpid()}) + "\n")
with open(os.environ["FAKE_SSH_CONFIG"], encoding="utf-8") as f:
    items = json.load(f)
item = items[n] if n < len(items) else {"exit": 9}
if item.get("sleep"):
    time.sleep(60)
if "exit" in item:
    sys.exit(item["exit"])
sys.stdout.buffer.write(item["stdout"].encode("utf-8"))
sys.exit(0)
'''

RELAY = "/srv/relay/ondemand_relay.py"
CONFIG = "/etc/ondemand/basic.json"


def relay_ok(status, body="", headers=None):
    return {"stdout": json.dumps({"status": status, "headers": headers or {}, "body": body}, ensure_ascii=False)}


def rpc_line(obj):
    return (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")


class AdapterHarness(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.fake = self.dir / "fake_ssh.py"
        self.fake.write_text(FAKE_SSH, encoding="utf-8")
        self.log = self.dir / "calls.jsonl"
        self.audit = self.dir / "audit.jsonl"
        self.config = self.dir / "fake_config.json"
        self.patches = [
            mock.patch.object(adapter, "SSH_COMMAND", [sys.executable, "-I", str(self.fake)]),
            mock.patch.dict(os.environ, {
                "FAKE_SSH_LOG": str(self.log), "FAKE_SSH_CONFIG": str(self.config),
                "KNOWLEDGE_SERVICE_KEY": "", "ONDEMAND_KNOWLEDGE_ALLOW_WRITE": "",
            }),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self._tmp.cleanup()

    def run_adapter(self, service, requests, items, env=None, audit=True, raw_lines=None):
        self.config.write_text(json.dumps(items), encoding="utf-8")
        for k, v in (env or {}).items():
            os.environ[k] = v
        stdin = io.BytesIO(raw_lines if raw_lines is not None else b"".join(rpc_line(r) for r in requests))
        stdout = io.BytesIO()
        argv = ["--service", service, "--ssh-host", "memhost", "--remote-relay", RELAY,
                "--remote-config", CONFIG]
        if audit:
            argv += ["--audit", str(self.audit)]
        code = adapter.main(argv, stdin=stdin, stdout=stdout)
        self.assertEqual(code, 0)
        out_raw = stdout.getvalue()
        out_lines = out_raw.split(b"\n")
        self.assertEqual(out_lines[-1], b"", "every frame must end with a newline")
        frames = [json.loads(x.decode("utf-8")) for x in out_lines[:-1]]
        calls = self.calls()
        return frames, calls

    def calls(self):
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines()]

    def audit_events(self):
        if not self.audit.exists():
            return []
        return [json.loads(x) for x in self.audit.read_text(encoding="utf-8").splitlines()]


class CommandShapeTests(unittest.TestCase):
    def test_ssh_flags_and_remote_command(self):
        argv = adapter.build_ssh_argv("memhost", RELAY, CONFIG, "basic")
        for opt in ["-T", "BatchMode=yes", "ConnectTimeout=10", "StrictHostKeyChecking=yes",
                    "ControlMaster=no", "ControlPath=none", "ControlPersist=no",
                    "ClearAllForwardings=yes", "-x", "-a"]:
            self.assertIn(opt, argv)
        host_idx = argv.index("memhost")
        self.assertEqual(argv[host_idx + 1:], [
            shlex.join(["python3", "-I", RELAY, "--service", "basic", "--config", CONFIG])
        ])
        self.assertEqual(shlex.split(argv[-1]),
                         ["python3", "-I", RELAY, "--service", "basic", "--config", CONFIG])

    def test_windows_hides_console(self):
        self.assertEqual(adapter.creation_flags(True), 0x08000000)
        self.assertEqual(adapter.creation_flags(False), 0)

    def test_rejects_unsafe_host_and_paths(self):
        for bad in ["-oProxyCommand=x", "a b", "user@host", "", "x;rm"]:
            self.assertFalse(adapter.valid_host(bad), bad)
        self.assertTrue(adapter.valid_host("mem-host.1"))
        for bad in ["relative/x", "/a/../b", "/a/./b", "/a b", "/a;b", "", "/", "/a/$(x)", "/a/\n"]:
            self.assertFalse(adapter.valid_posix_abs(bad), repr(bad))
        self.assertTrue(adapter.valid_posix_abs("/srv/relay/ondemand_relay.py"))

    def test_cli_rejects_bad_host(self):
        with self.assertRaises(SystemExit) as cm:
            adapter.main(["--service", "knowledge", "--ssh-host", "-oX", "--remote-relay", RELAY,
                          "--remote-config", CONFIG], stdin=io.BytesIO(b""), stdout=io.BytesIO())
        self.assertEqual(cm.exception.code, 2)


class KnowledgeTests(AdapterHarness):
    def call_tool(self, arguments, items=None, env=None):
        req = {"jsonrpc": "2.0", "id": 7, "method": "tools/call",
               "params": {"name": "knowledge_request", "arguments": arguments}}
        return self.run_adapter("knowledge", [req], items or [relay_ok(200, '{"ok":true}')], env=env)

    def test_utf8_one_line_frames_and_body(self):
        req = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
            "name": "knowledge_request",
            "arguments": {"method": "GET", "path": "/health", "service_id": "svc-1"}}}
        frames, calls = self.run_adapter(
            "knowledge", [req], [relay_ok(200, '{"msg":"中文 ✓"}')])
        self.assertEqual(len(frames), 1)
        text = frames[0]["result"]["content"][0]["text"]
        self.assertEqual(json.loads(text), {"status": 200, "body": '{"msg":"中文 ✓"}'})
        envelope = json.loads(calls[0]["stdin"])
        self.assertEqual(envelope["method"], "GET")
        self.assertEqual(envelope["headers"]["x-tdai-service-id"], "svc-1")

    def test_utf8_request_body_survives(self):
        frames, calls = self.run_adapter("knowledge", [
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
                "name": "knowledge_request",
                "arguments": {"method": "POST", "path": "/v3/wiki/create", "body": {"title": "测试"}}}}
        ], [relay_ok(200, "{}")], env={"ONDEMAND_KNOWLEDGE_ALLOW_WRITE": "1"})
        envelope = json.loads(calls[0]["stdin"])
        self.assertEqual(envelope["body"], {"title": "测试"})
        self.assertFalse(frames[0]["result"]["isError"])

    def test_no_retry_on_failure(self):
        frames, calls = self.call_tool({"method": "GET", "path": "/health"},
                                       items=[{"exit": 255}, relay_ok(200, "should-not-run")])
        self.assertEqual(len(calls), 1)
        self.assertTrue(frames[0]["result"]["isError"])
        self.assertIn("status 255", frames[0]["result"]["content"][0]["text"])

    def test_malformed_relay_response_no_retry(self):
        frames, calls = self.call_tool({"method": "GET", "path": "/health"},
                                       items=[{"stdout": "not json"}, relay_ok(200, "x")])
        self.assertEqual(len(calls), 1)
        self.assertTrue(frames[0]["result"]["isError"])
        self.assertIn("malformed", frames[0]["result"]["content"][0]["text"])

    def test_timeout_kills_and_audits(self):
        with mock.patch.object(adapter, "REQUEST_TIMEOUT_SECONDS", 0.5):
            start = time.monotonic()
            frames, calls = self.call_tool({"method": "GET", "path": "/health"},
                                           items=[{"sleep": True}, relay_ok(200, "x")])
            elapsed = time.monotonic() - start
        self.assertLess(elapsed, 20)
        self.assertEqual(len(calls), 1)
        self.assertTrue(frames[0]["result"]["isError"])
        self.assertIn("timed out", frames[0]["result"]["content"][0]["text"])
        ends = [e for e in self.audit_events() if e["event"] == "end"]
        self.assertEqual(ends[-1]["status"], "timeout")

    def test_allowlist_blocks_writes_without_env(self):
        for method, path in [("POST", "/v3/wiki/create"), ("GET", "/v3/wiki/create"),
                             ("POST", "/health"), ("GET", "/health?x=1"), ("GET", "/v3/wiki/../x")]:
            frames, calls = self.call_tool({"method": method, "path": path})
            self.assertTrue(frames[0]["result"]["isError"], (method, path))
            self.assertIn("rejected", frames[0]["result"]["content"][0]["text"])
            self.assertEqual(calls, [], (method, path))

    def test_write_routes_need_explicit_env(self):
        frames, calls = self.call_tool({"method": "POST", "path": "/v3/wiki/delete"},
                                       items=[relay_ok(200, '{"deleted":true}')],
                                       env={"ONDEMAND_KNOWLEDGE_ALLOW_WRITE": "1"})
        self.assertEqual(len(calls), 1)
        self.assertFalse(frames[0]["result"]["isError"])
        self.assertEqual(json.loads(calls[0]["stdin"])["method"], "POST")

    def test_write_env_other_than_one_is_off(self):
        frames, calls = self.call_tool({"method": "POST", "path": "/v3/wiki/delete"},
                                       env={"ONDEMAND_KNOWLEDGE_ALLOW_WRITE": "true"})
        self.assertTrue(frames[0]["result"]["isError"])
        self.assertEqual(calls, [])

    def test_post_body_is_json_object_and_path_has_no_query(self):
        frames, calls = self.call_tool({"method": "POST", "path": "/v3/wiki/get",
                                        "body": {"wiki_id": "synthetic"}})
        envelope = json.loads(calls[0]["stdin"])
        self.assertEqual(envelope["path"], "/v3/wiki/get")
        self.assertEqual(envelope["body"], {"wiki_id": "synthetic"})

    def test_non_2xx_returns_actual_status_and_body_with_is_error(self):
        frames, _ = self.call_tool({"method": "GET", "path": "/health"},
                                   items=[relay_ok(401, "unauthorized detail")])
        result = frames[0]["result"]
        self.assertTrue(result["isError"])
        self.assertEqual(json.loads(result["content"][0]["text"]),
                         {"status": 401, "body": "unauthorized detail"})

    def test_token_only_in_stdin_not_argv_output_or_audit(self):
        token = "tok-SECRET-123456"
        frames, calls = self.call_tool({"method": "GET", "path": "/health", "service_id": "svc-9"},
                                       items=[relay_ok(200, "fine")], env={"KNOWLEDGE_SERVICE_KEY": token})
        self.assertIn(token, json.loads(calls[0]["stdin"])["headers"]["Authorization"])
        self.assertNotIn(token, json.dumps(calls[0]["argv"]))
        self.assertNotIn(token, json.dumps(frames))
        self.assertNotIn(token, self.audit.read_text(encoding="utf-8"))

    def test_audit_is_metadata_only(self):
        self.call_tool({"method": "GET", "path": "/health"}, items=[relay_ok(200, "PAYLOAD-XYZ")])
        events = self.audit_events()
        self.assertEqual([e["event"] for e in events], ["start", "end"])
        for e in events:
            self.assertEqual(set(e), {"ts", "event", "service", "pid", "status"})
            self.assertEqual(e["service"], "knowledge")
        self.assertEqual(events[1]["status"], 0)
        self.assertNotIn("PAYLOAD-XYZ", self.audit.read_text(encoding="utf-8"))
        self.assertNotIn("/health", self.audit.read_text(encoding="utf-8"))

    def test_tools_list_exposes_only_allowed_routes(self):
        frames, _ = self.run_adapter("knowledge", [
            {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}], [])
        schema = frames[0]["result"]["tools"][0]["inputSchema"]
        self.assertEqual(schema["properties"]["path"]["enum"], [
            "/health", "/v3/code-graph/get", "/v3/code-graph/list",
            "/v3/wiki/get", "/v3/wiki/graph", "/v3/wiki/list",
            "/v3/wiki/page/ls", "/v3/wiki/page/read",
            "/v3/wiki/raw/ls", "/v3/wiki/raw/read", "/v3/wiki/search",
        ])

    def test_extended_read_routes_are_allowed_as_post(self):
        for path in (
            "/v3/wiki/raw/ls", "/v3/wiki/raw/read", "/v3/wiki/page/ls",
            "/v3/wiki/page/read", "/v3/wiki/graph", "/v3/wiki/search",
            "/v3/code-graph/list", "/v3/code-graph/get",
        ):
            if self.log.exists():
                self.log.unlink()
            frames, calls = self.call_tool({"method": "POST", "path": path, "body": {}},
                                           items=[relay_ok(200, "{}")])
            self.assertFalse(frames[0]["result"]["isError"], path)
            self.assertEqual(json.loads(calls[0]["stdin"])["path"], path)

    def test_extended_read_routes_reject_get(self):
        frames, calls = self.call_tool({"method": "GET", "path": "/v3/wiki/search"})
        self.assertTrue(frames[0]["result"]["isError"])
        self.assertEqual(calls, [])

    def test_service_id_injection_rejected(self):
        frames, calls = self.call_tool({"method": "GET", "path": "/health", "service_id": "a\r\nX: y"})
        self.assertTrue(frames[0]["result"]["isError"])
        self.assertEqual(calls, [])


class BasicTests(AdapterHarness):
    INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {}}}

    def init_items(self, session="S1"):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"protocolVersion": "2025-06-18"}})
        return relay_ok(200, body, {"Content-Type": "application/json", "Mcp-Session-Id": session})

    def test_session_headers_notifications_sse_and_delete(self):
        sse = 'event: message\n\ndata: {"jsonrpc":"2.0","id":2,"result":{"tools":[]}}\n\n'
        sse_ok = relay_ok(200, sse, {"Content-Type": "text/event-stream"})
        frames, calls = self.run_adapter("basic", [
            self.INIT,
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        ], [self.init_items(), relay_ok(202, ""), sse_ok, relay_ok(200, "")])
        self.assertEqual(len(frames), 2)
        self.assertEqual(frames[1], {"jsonrpc": "2.0", "id": 2, "result": {"tools": []}})
        self.assertEqual(len(calls), 4)
        third = json.loads(calls[2]["stdin"])
        self.assertEqual(third["headers"]["Mcp-Session-Id"], "S1")
        self.assertEqual(third["headers"]["MCP-Protocol-Version"], "2025-06-18")
        self.assertNotIn("Mcp-Session-Id", json.loads(calls[0]["stdin"])["headers"])
        self.assertEqual(json.loads(calls[1]["stdin"])["headers"]["Mcp-Session-Id"], "S1")
        last = json.loads(calls[3]["stdin"])
        self.assertEqual(last["method"], "DELETE")
        self.assertEqual(last["path"], "/mcp")
        self.assertEqual(last["headers"]["Mcp-Session-Id"], "S1")

    def test_notification_with_empty_response_emits_nothing(self):
        frames, _ = self.run_adapter("basic", [
            {"jsonrpc": "2.0", "method": "notifications/initialized"}], [relay_ok(202, "")], audit=False)
        self.assertEqual(frames, [])

    def test_session_expiry_404_fails_closed_without_spawning(self):
        frames, calls = self.run_adapter("basic", [
            self.INIT,
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
        ], [self.init_items(), relay_ok(404, "gone"), relay_ok(200, "never")], audit=False)
        self.assertEqual(frames[1]["id"], 2)
        self.assertIn("expired", frames[1]["error"]["message"])
        self.assertIn("reconnect", frames[2]["error"]["message"])
        self.assertEqual(len(calls), 2)  # third request never reached SSH; no DELETE after lost session

    def test_unsupported_sse_server_message_fails_closed(self):
        sse = ('data: {"jsonrpc":"2.0","method":"notifications/progress","params":{}}\n\n'
               'data: {"jsonrpc":"2.0","id":2,"result":{}}\n\n')
        frames, calls = self.run_adapter("basic", [
            {"jsonrpc": "2.0", "id": 2, "method": "ping"}],
            [relay_ok(200, sse, {"Content-Type": "text/event-stream"})], audit=False)
        self.assertEqual(frames[0]["id"], 2)
        self.assertIn("unsupported", frames[0]["error"]["message"])
        self.assertEqual(len(calls), 1)

    def test_unsupported_content_type_fails_closed(self):
        frames, _ = self.run_adapter("basic", [{"jsonrpc": "2.0", "id": 4, "method": "ping"}],
                                     [relay_ok(200, "hello", {"Content-Type": "text/plain"})], audit=False)
        self.assertIn("unsupported", frames[0]["error"]["message"])

    def test_upstream_http_error_is_reported_without_retry(self):
        frames, calls = self.run_adapter("basic", [{"jsonrpc": "2.0", "id": 5, "method": "ping"}],
                                         [relay_ok(500, "boom"), relay_ok(200, "x")], audit=False)
        self.assertEqual(frames[0]["error"]["message"], "upstream HTTP 500")
        self.assertEqual(len(calls), 1)

    def test_malformed_relay_envelope_no_retry(self):
        frames, calls = self.run_adapter("basic", [{"jsonrpc": "2.0", "id": 6, "method": "ping"}],
                                         [{"stdout": '{"status":"200"}'}, relay_ok(200, "")], audit=False)
        self.assertIn("malformed", frames[0]["error"]["message"])
        self.assertEqual(len(calls), 1)

    def test_bad_json_line_gets_parse_error_without_spawning(self):
        frames, calls = self.run_adapter("basic", [], [], raw_lines=b"{not json\n", audit=False)
        self.assertEqual(frames[0]["error"]["code"], -32700)
        self.assertEqual(calls, [])

    def test_utf8_roundtrip_through_basic_bridge(self):
        body = json.dumps({"jsonrpc": "2.0", "id": 8, "result": {"text": "数据 ✓"}})
        frames, calls = self.run_adapter("basic", [{"jsonrpc": "2.0", "id": 8, "method": "ping",
                                                    "params": {"q": "数据"}}],
                                         [relay_ok(200, body, {"Content-Type": "application/json"})],
                                         audit=False)
        self.assertEqual(frames[0]["result"]["text"], "数据 ✓")
        self.assertIn("数据", json.loads(calls[0]["stdin"])["body"]["params"]["q"])

    def test_audit_metadata_only_for_basic(self):
        self.run_adapter("basic", [self.INIT], [self.init_items("SECRET-SESSION")])
        text = self.audit.read_text(encoding="utf-8")
        self.assertNotIn("SECRET-SESSION", text)
        self.assertNotIn("protocolVersion", text)
        for e in self.audit_events():
            self.assertEqual(set(e), {"ts", "event", "service", "pid", "status"})


if __name__ == "__main__":
    unittest.main()
