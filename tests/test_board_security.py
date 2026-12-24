"""Board proxy request checks and untrusted-note link rendering."""
import http.client
import importlib.util
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PLATFORM = Path(__file__).resolve().parents[1] / "platform"


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), PLATFORM / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


proxy, reader = load("kb-proxy"), load("agentdock-readonly")


class ProxyTests(unittest.TestCase):
    def setUp(self):
        self.seen = seen = []

        class Upstream(BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append(self.command)
                self.rfile.read(int(self.headers.get("Content-Length") or 0))
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"ok")
            do_POST = do_GET

            def log_message(self, *args):
                pass

        class Handler(proxy.Handler):
            reader, project = "", "p"
            allowed_hosts = frozenset({"board.example"})

            def log_message(self, *args):
                pass

        upstream = self.serve(ThreadingHTTPServer(("127.0.0.1", 0), Upstream))
        Handler.upstream_port = upstream.server_port
        self.port = self.serve(proxy.Server(("127.0.0.1", 0), Handler)).server_port

    def serve(self, server):
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def request(self, method="POST", headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        self.addCleanup(conn.close)
        conn.request(method, "/api/tasks", b"{}" if method == "POST" else None, headers or {})
        return conn.getresponse().status

    def test_foreign_requests_never_reach_the_board(self):
        for headers in (
            {"Origin": "http://evil.example"},
            {"Origin": "null"},
            {"Host": "evil.example", "Origin": "http://evil.example"},
        ):
            with self.subTest(headers=headers):
                self.assertEqual(self.request(headers=headers), 403)
        self.assertEqual(self.request("GET", {"Host": "evil.example"}), 403)
        self.assertEqual(self.request("GET", {
            "Origin": "http://evil.example", "Connection": "Upgrade", "Upgrade": "websocket"}), 403)
        self.assertEqual(self.seen, [])

    def test_own_requests_still_work(self):
        for host in (f"127.0.0.1:{self.port}", "100.64.0.1:9000", "[::1]:9000",
                     "localhost:9000", "board.example"):
            with self.subTest(host=host):
                self.assertEqual(self.request(headers={"Host": host, "Origin": f"http://{host}"}), 200)
        self.assertEqual(self.request("GET"), 200)
        self.assertEqual(self.request("POST"), 200)

    def test_loopback_defaults(self):
        self.assertEqual(reader.BIND, "127.0.0.1")
        for path in (PLATFORM / "systemd").glob("*.service"):
            self.assertNotIn("0.0.0.0", path.read_text(encoding="utf-8"), path.name)


class LinkTests(unittest.TestCase):
    def test_script_schemes_are_not_linked(self):
        for target in ("javascript:alert%281%29", "JaVaScRiPt:x", "\x01javascript:x",
                       "data:text/html,x", "vbscript:x"):
            with self.subTest(target=target):
                self.assertEqual(reader.inline(f"[x]({target})"), "x")

    def test_safe_links_are_kept(self):
        for target in ("https://e.org/a:b", "http://e.org", "mailto:a@e.org",
                       "other.md", "/a/b:c", "#part"):
            with self.subTest(target=target):
                self.assertIn(f'href="{target}"', reader.inline(f"[x]({target})"))
        self.assertIn('href="#/wiki/p/p/', reader.inline("[x](concepts/a.md)", project="p"))


if __name__ == "__main__":
    unittest.main()
