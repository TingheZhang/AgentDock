#!/usr/bin/env python3
"""One-request HTTP relay for an SSH-launched, loopback-only service.

The process deliberately has no listening socket.  It consumes one JSON request
per stdin line and emits one JSON response per stdout line, so its caller can
start it for a single SSH invocation and then release it.
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import signal
from contextlib import contextmanager
import posixpath
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit, unquote

MAX_INPUT = 1024 * 1024
MAX_OUTPUT = 16 * 1024 * 1024
TIMEOUT = 20.0


class RelayError(Exception):
    pass


@contextmanager
def total_deadline(seconds: float):
    """Bound the whole request where the platform provides SIGALRM."""
    if not hasattr(signal, "SIGALRM"):
        yield
        return
    previous = signal.getsignal(signal.SIGALRM)
    signal.signal(signal.SIGALRM, lambda _signum, _frame: (_ for _ in ()).throw(TimeoutError()))
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def fail(message: str) -> None:
    raise RelayError(message)


def read_config(path: str, service: str) -> tuple[str, bool]:
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        fail(f"invalid relay config: {type(exc).__name__}")
    if not isinstance(value, dict):
        fail("relay config must be an object")
    key = "basic_url" if service == "basic" else "knowledge_url"
    raw_url = value.get(key)
    if not isinstance(raw_url, str):
        fail(f"missing {key}")
    parsed = urlsplit(raw_url)
    if parsed.scheme != "http" or parsed.hostname != "127.0.0.1":
        fail("relay target must be plain HTTP on 127.0.0.1")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        fail("relay target contains forbidden URL components")
    if parsed.port is None or not 1 <= parsed.port <= 65535:
        fail("relay target has invalid port")
    if service == "basic" and parsed.path != "/mcp":
        fail("Basic Memory target must end in /mcp")
    if service == "knowledge" and parsed.path not in ("", "/"):
        fail("Knowledge target must be a service root")
    write = value.get("knowledge_allow_write", False)
    if not isinstance(write, bool):
        fail("knowledge_allow_write must be boolean")
    return parsed.netloc, write


def canonical_path(path: object) -> str:
    if not isinstance(path, str) or not path.startswith("/"):
        fail("path must be absolute")
    if "\\" in path or "?" in path or "#" in path:
        fail("path contains forbidden characters")
    # Decode once and reject encoded separators or dot segments rather than
    # letting a prefix check accidentally reach a different endpoint.
    decoded = unquote(path)
    if decoded != path or "%" in decoded:
        fail("encoded paths are not allowed")
    parts = decoded.split("/")
    if any(part in ("", ".", "..") for part in parts[1:]):
        fail("path contains a dot or empty segment")
    normal = posixpath.normpath(decoded)
    if normal != decoded or not normal.startswith("/"):
        fail("path is not canonical")
    return normal


def validate_headers(raw: object, service: str) -> dict[str, str]:
    if raw is None:
        return {}
    if not isinstance(raw, dict) or len(raw) > 12:
        fail("headers must be a small object")
    allowed = {
        "basic": {"accept", "content-type", "mcp-protocol-version", "mcp-session-id"},
        "knowledge": {"accept", "content-type", "authorization", "x-tdai-service-id"},
    }[service]
    result: dict[str, str] = {}
    for key, value in raw.items():
        if not isinstance(key, str) or not isinstance(value, str):
            fail("headers must contain strings")
        low = key.lower()
        if low not in allowed or low in result:
            fail(f"header is not allowed: {key}")
        if "\r" in value or "\n" in value or len(value) > 4096:
            fail("invalid header value")
        result[low] = value
    return result


def allowed_request(service: str, method: object, path: str, write: bool) -> str:
    if not isinstance(method, str) or method.upper() not in {"GET", "POST", "DELETE"}:
        fail("method is not allowed")
    verb = method.upper()
    if service == "basic":
        if path != "/mcp" or verb not in {"POST", "DELETE"}:
            fail("Basic Memory only permits POST or DELETE /mcp")
        return verb
    reads = {
        ("GET", "/health"),
        ("POST", "/v3/wiki/list"),
        ("POST", "/v3/wiki/get"),
        ("POST", "/v3/wiki/raw/ls"),
        ("POST", "/v3/wiki/raw/read"),
        ("POST", "/v3/wiki/page/ls"),
        ("POST", "/v3/wiki/page/read"),
        ("POST", "/v3/wiki/graph"),
        ("POST", "/v3/wiki/search"),
        ("POST", "/v3/code-graph/list"),
        ("POST", "/v3/code-graph/get"),
    }
    mutations = {("POST", "/v3/wiki/create"), ("POST", "/v3/wiki/delete")}
    if (verb, path) in reads or (write and (verb, path) in mutations):
        return verb
    fail("Knowledge route is not allowed by the operator config")


def request_body(raw: object) -> bytes | None:
    if raw is None:
        return None
    if not isinstance(raw, (dict, list, str, int, float, bool)):
        fail("body must be JSON data")
    return json.dumps(raw, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def redact(text: str, headers: dict[str, str]) -> str:
    for name in ("authorization",):
        secret = headers.get(name)
        if secret:
            text = text.replace(secret, "[REDACTED]")
            if secret.lower().startswith("bearer "):
                text = text.replace(secret[7:], "[REDACTED]")
    return text


def handle(request: dict, service: str, target: str, allow_write: bool) -> dict:
    if not isinstance(request, dict):
        fail("request must be an object")
    method = request.get("method")
    path = canonical_path(request.get("path"))
    verb = allowed_request(service, method, path, allow_write)
    headers = validate_headers(request.get("headers"), service)
    if service == "knowledge" and (verb, path) in (("POST", "/v3/wiki/create"), ("POST", "/v3/wiki/delete")):
        auth = headers.get("authorization", "")
        if not auth.startswith("Bearer ") or len(auth) <= len("Bearer "):
            fail("mutation requires bearer authorization")
    body = request_body(request.get("body"))
    if body is not None and len(body) > MAX_INPUT:
        fail("request body is too large")
    host, port_text = target.rsplit(":", 1)
    conn = http.client.HTTPConnection(host, int(port_text), timeout=TIMEOUT)
    started = time.monotonic()
    try:
        conn.request(verb, path, body=body, headers=headers)
        response = conn.getresponse()
        raw = response.read(MAX_OUTPUT + 1)
        if len(raw) > MAX_OUTPUT:
            fail("response body is too large")
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            fail("response is not UTF-8")
        response_headers = {}
        for name in ("content-type", "mcp-session-id", "mcp-protocol-version"):
            value = response.getheader(name)
            if value:
                response_headers[name] = value
        return {"status": response.status, "headers": response_headers, "body": redact(text, headers), "elapsed_ms": round((time.monotonic() - started) * 1000, 1)}
    finally:
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True)
    parser.add_argument("--service", choices=("basic", "knowledge"), required=True)
    args = parser.parse_args()
    try:
        target, allow_write = read_config(args.config, args.service)
        line = sys.stdin.buffer.readline(MAX_INPUT + 1)
        if not line:
            return 0
        tail = sys.stdin.buffer.read(MAX_INPUT + 1)
        if len(line) > MAX_INPUT or len(tail) > MAX_INPUT or tail.strip():
            fail("exactly one request is required")
        if not line.strip():
            return 0
        try:
            request = json.loads(line.decode("utf-8"))
            with total_deadline(TIMEOUT):
                result = handle(request, args.service, target, allow_write)
        except (RelayError, ValueError, OSError, TimeoutError, UnicodeError):
            result = {"error": "relay request rejected"}
        sys.stdout.buffer.write((json.dumps(result, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8"))
        sys.stdout.buffer.flush()
    except RelayError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
