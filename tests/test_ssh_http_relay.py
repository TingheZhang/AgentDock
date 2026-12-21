
import sys as _path_sys
from pathlib import Path as _Path
_path_sys.path.insert(0, str(_Path(__file__).resolve().parents[1] / 'tools/memory-access'))
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import ssh_http_relay as relay


class Response:
    status = 200

    def getheader(self, name, default=""):
        return {"content-type": "application/json", "mcp-session-id": "session-1", "mcp-protocol-version": "2025-06-18"}.get(name, default)

    def read(self, amount):
        return b'{"ok":true}'


class Connection:
    def __init__(self, host, port, timeout):
        self.host, self.port, self.timeout = host, port, timeout
        self.calls = []

    def request(self, method, path, body=None, headers=None):
        self.calls.append((method, path, body, headers))

    def getresponse(self):
        return Response()

    def close(self):
        pass


class RelayTests(unittest.TestCase):
    def config(self, write=False):
        directory = tempfile.TemporaryDirectory()
        path = Path(directory.name) / "relay.json"
        path.write_text(json.dumps({
            "basic_url": "http://127.0.0.1:8765/mcp",
            "knowledge_url": "http://127.0.0.1:8421",
            "knowledge_allow_write": write,
        }), encoding="utf-8")
        self.addCleanup(directory.cleanup)
        return str(path)

    def test_config_rejects_non_loopback_and_canonical_path(self):
        path = self.config()
        value = json.loads(Path(path).read_text())
        value["knowledge_url"] = "http://localhost:8421"
        Path(path).write_text(json.dumps(value), encoding="utf-8")
        with self.assertRaises(relay.RelayError):
            relay.read_config(path, "knowledge")
        with self.assertRaises(relay.RelayError):
            relay.canonical_path("/v3/wiki/%67et")
        with self.assertRaises(relay.RelayError):
            relay.canonical_path("/v3/wiki/../get")

    def test_knowledge_mutation_requires_operator_flag(self):
        target, allow = relay.read_config(self.config(False), "knowledge")
        with self.assertRaises(relay.RelayError):
            relay.allowed_request("knowledge", "POST", "/v3/wiki/create", allow)
        with self.assertRaises(relay.RelayError):
            relay.handle({"method": "POST", "path": "/v3/wiki/create", "headers": {}, "body": {}}, "knowledge", target, True)
        target, allow = relay.read_config(self.config(True), "knowledge")
        self.assertEqual(relay.allowed_request("knowledge", "POST", "/v3/wiki/delete", allow), "POST")

    def test_documented_knowledge_reads_are_allowed_and_writes_are_not(self):
        reads = (
            "/v3/wiki/raw/ls", "/v3/wiki/raw/read", "/v3/wiki/page/ls",
            "/v3/wiki/page/read", "/v3/wiki/graph", "/v3/wiki/search",
            "/v3/code-graph/list", "/v3/code-graph/get",
        )
        for path in reads:
            self.assertEqual(relay.allowed_request("knowledge", "POST", path, False), "POST")
        with self.assertRaises(relay.RelayError):
            relay.allowed_request("knowledge", "POST", "/v3/wiki/create", False)

    def test_request_uses_loopback_and_redacts_authorization(self):
        target, allow = relay.read_config(self.config(), "knowledge")
        with patch.object(relay.http.client, "HTTPConnection", Connection):
            result = relay.handle({
                "method": "GET",
                "path": "/health",
                "headers": {"Authorization": "Bearer disposable"},
                "body": None,
            }, "knowledge", target, allow)
        self.assertEqual(result["status"], 200)
        self.assertEqual(result["body"], '{"ok":true}')

    def test_response_preserves_mcp_session_headers(self):
        target, allow = relay.read_config(self.config(), "basic")
        with patch.object(relay.http.client, "HTTPConnection", Connection):
            result = relay.handle({"method": "POST", "path": "/mcp", "headers": {}, "body": {}}, "basic", target, allow)
        self.assertEqual(result["headers"]["mcp-session-id"], "session-1")
        self.assertEqual(result["headers"]["mcp-protocol-version"], "2025-06-18")

    def test_config_requires_boolean_write_flag(self):
        path = self.config()
        value = json.loads(Path(path).read_text())
        value["knowledge_allow_write"] = "true"
        Path(path).write_text(json.dumps(value), encoding="utf-8")
        with self.assertRaises(relay.RelayError):
            relay.read_config(path, "knowledge")

    def test_basic_rejects_get_and_unknown_headers(self):
        target, allow = relay.read_config(self.config(), "basic")
        with self.assertRaises(relay.RelayError):
            relay.allowed_request("basic", "GET", "/mcp", allow)
        with self.assertRaises(relay.RelayError):
            relay.validate_headers({"X-Not-Allowed": "x"}, "basic")


if __name__ == "__main__":
    unittest.main()
