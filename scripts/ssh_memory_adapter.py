#!/usr/bin/env python3
"""On-demand stdio MCP adapter. One noninteractive SSH process per forwarded request.

Client side only. Each request is sent as a JSON envelope {method, path, headers, body}
on the stdin of `ssh <host> python3 -I <relay> --service <svc> --config <cfg>`; the remote
relay answers with {status, headers, body} on stdout. No local listener, no retry.

Modes:
  basic      bridges native MCP JSON-RPC (POST /mcp) with session headers.
  knowledge  exposes one knowledge_request tool (GET/POST, exact allowlist).
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import shlex
import subprocess
import sys
from typing import Any

# ponytail: tests swap this for a fake ssh; production is plain `ssh` from PATH.
SSH_COMMAND: list[str] = ["ssh"]
SSH_OPTIONS = [
    "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
    "-o", "StrictHostKeyChecking=yes", "-o", "ControlMaster=no",
    "-o", "ControlPath=none", "-o", "ControlPersist=no",
    "-o", "ClearAllForwardings=yes", "-x", "-a",
]
REQUEST_TIMEOUT_SECONDS = 60
MAX_ENVELOPE_BYTES = 1 * 1024 * 1024
MAX_RESPONSE_BYTES = 16 * 1024 * 1024
CREATE_NO_WINDOW = 0x08000000
PROTOCOL_VERSION = "2025-06-18"

HOST_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
PATH_RE = re.compile(r"/(?:[A-Za-z0-9._+@-]+/)*[A-Za-z0-9._+@-]+")
SERVICE_ID_RE = re.compile(r"[A-Za-z0-9._-]{1,128}")

KNOWLEDGE_READ_ROUTES = {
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
KNOWLEDGE_WRITE_ROUTES = {("POST", "/v3/wiki/create"), ("POST", "/v3/wiki/delete")}
MAX_KNOWLEDGE_BODY_BYTES = 1024 * 1024


class AdapterError(Exception):
    pass


def valid_host(host: str) -> bool:
    return HOST_RE.fullmatch(host) is not None


def valid_posix_abs(path: str) -> bool:
    if PATH_RE.fullmatch(path) is None:
        return False
    return all(seg not in (".", "..") for seg in path.split("/"))


def creation_flags(is_windows: bool = os.name == "nt") -> int:
    return CREATE_NO_WINDOW if is_windows else 0


def build_ssh_argv(host: str, relay: str, config: str, service: str) -> list[str]:
    remote = " ".join(shlex.quote(p) for p in ["python3", "-I", relay, "--service", service, "--config", config])
    return [*SSH_COMMAND, *SSH_OPTIONS, host, remote]


def diag(text: str) -> None:
    # Metadata only: never payloads, headers, or tokens.
    sys.stderr.write(f"ssh_memory_adapter: {text}\n")
    sys.stderr.flush()


def header(headers: dict[str, str], name: str) -> str | None:
    lname = name.lower()
    for key, value in headers.items():
        if key.lower() == lname:
            return value
    return None


def rpc_result(rid: Any, result: Any) -> dict:
    return {"jsonrpc": "2.0", "id": rid, "result": result}


def rpc_error(rid: Any, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}}


def tool_result(text: str, is_error: bool) -> dict:
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


class Audit:
    """Start/end metadata only: no payload, no headers, no token, no path."""

    def __init__(self, path: str | None):
        self.path = path

    def event(self, name: str, service: str, pid: int | None = None, status: Any = None) -> None:
        if not self.path:
            return
        rec = {
            "ts": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "event": name, "service": service, "pid": pid, "status": status,
        }
        with open(self.path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")


def parse_relay_response(raw: bytes) -> dict:
    if len(raw) > MAX_RESPONSE_BYTES:
        raise AdapterError("relay response too large")
    try:
        obj = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise AdapterError("relay returned malformed response")
    if not isinstance(obj, dict):
        raise AdapterError("relay returned malformed response")
    status, headers, body = obj.get("status"), obj.get("headers"), obj.get("body")
    if (type(status) is not int or not 100 <= status <= 599
            or not isinstance(headers, dict)
            or not all(isinstance(k, str) and isinstance(v, str) for k, v in headers.items())
            or not isinstance(body, str)):
        raise AdapterError("relay returned malformed response")
    return {"status": status, "headers": headers, "body": body}


class Relay:
    def __init__(self, host: str, relay: str, config: str, service: str, audit: Audit):
        self.host, self.relay, self.config, self.service, self.audit = host, relay, config, service, audit

    def call(self, method: str, path: str, headers: dict[str, str], body: Any = None) -> dict:
        if isinstance(body, str):
            # Compatibility for callers written against the initial adapter.
            # The relay contract itself carries JSON objects or null.
            try:
                body = json.loads(body) if body else None
            except json.JSONDecodeError as exc:
                raise AdapterError("request body is not valid JSON") from exc
        if body is not None and not isinstance(body, (dict, list)):
            raise AdapterError("request body must be JSON or null")
        envelope = json.dumps({"method": method, "path": path, "headers": headers, "body": body},
                              ensure_ascii=False).encode("utf-8")
        if len(envelope) > MAX_ENVELOPE_BYTES:
            raise AdapterError("request too large")
        argv = build_ssh_argv(self.host, self.relay, self.config, self.service)
        # Single attempt: no retry, even for reads, to keep write semantics unambiguous.
        proc = subprocess.Popen(
            argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            creationflags=creation_flags(),
        )
        self.audit.event("start", self.service, pid=proc.pid)
        try:
            out, _ = proc.communicate(envelope, timeout=REQUEST_TIMEOUT_SECONDS)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            self.audit.event("end", self.service, pid=proc.pid, status="timeout")
            raise AdapterError("relay timed out")
        self.audit.event("end", self.service, pid=proc.pid, status=proc.returncode)
        if proc.returncode != 0:
            raise AdapterError(f"ssh exited with status {proc.returncode}")
        return parse_relay_response(out)


# ---- stdio framing -------------------------------------------------------

def write_frame(stdout, obj: dict) -> None:
    stdout.write((json.dumps(obj, separators=(",", ":")) + "\n").encode("utf-8"))
    stdout.flush()


def serve(handle, stdin, stdout, on_eof=None) -> None:
    for raw in stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            msg = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            write_frame(stdout, rpc_error(None, -32700, "parse error"))
            continue
        for out in handle(msg):
            write_frame(stdout, out)
    if on_eof:
        on_eof()


# ---- basic mode ----------------------------------------------------------

def parse_sse(text: str) -> list[Any]:
    """Finite SSE: only `data:` events (and comments/id/retry) are accepted."""
    events: list[str] = []
    data: list[str] = []
    for line in text.splitlines():
        if line == "":
            if data:
                events.append("\n".join(data))
                data = []
        elif line.startswith(":") or line.startswith("id:") or line.startswith("retry:"):
            continue
        elif line.startswith("event:"):
            # Streamable HTTP commonly labels JSON-RPC events as `message`.
            # The event name is metadata and does not alter the JSON payload.
            event_name = line[6:].strip()
            if event_name not in ("", "message"):
                raise ValueError("unsupported SSE event")
        elif line.startswith("data:"):
            value = line[5:]
            data.append(value[1:] if value.startswith(" ") else value)
        else:
            raise ValueError("unsupported SSE field")
    if data:
        events.append("\n".join(data))
    return [json.loads(e) for e in events]


class BasicBridge:
    def __init__(self, relay: Relay):
        self.relay = relay
        self.session_id: str | None = None
        self.protocol_version: str | None = None
        self.lost = False

    def _headers(self, method: str | None) -> dict[str, str]:
        headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        if self.protocol_version and method != "initialize":
            headers["MCP-Protocol-Version"] = self.protocol_version
        return headers

    def handle(self, msg: Any) -> list[dict]:
        if not isinstance(msg, dict):
            return [rpc_error(None, -32600, "invalid request: batches are not supported")]
        method = msg.get("method")
        expects_reply = "method" in msg and "id" in msg
        req_id = msg.get("id")
        if self.lost:
            return [rpc_error(req_id, -32001, "MCP session lost; reconnect MCP")] if expects_reply else []
        try:
            resp = self.relay.call("POST", "/mcp", self._headers(method), msg)
        except AdapterError as e:
            return self._fail(expects_reply, req_id, str(e))

        status = resp["status"]
        if status == 404 and self.session_id:
            self.lost = True
            return self._fail(expects_reply, req_id, "MCP session expired; reconnect MCP")
        if not 200 <= status < 300:
            return self._fail(expects_reply, req_id, f"upstream HTTP {status}")
        if method == "initialize" and expects_reply:
            sid = header(resp["headers"], "Mcp-Session-Id")
            if sid:
                self.session_id = sid

        body = resp["body"]
        if not body.strip():
            if expects_reply:
                return self._fail(True, req_id, "upstream returned no body for request")
            return []
        if not expects_reply:
            diag(f"unexpected body for notification HTTP {status}; dropped")
            return []

        ctype = (header(resp["headers"], "Content-Type") or "").split(";")[0].strip().lower()
        try:
            if ctype == "application/json":
                parsed = json.loads(body)
                if not isinstance(parsed, dict):
                    raise ValueError("batch responses are not supported")
                messages = [parsed]
            elif ctype == "text/event-stream":
                messages = parse_sse(body)
            else:
                raise ValueError("unsupported content type")
        except ValueError as e:
            return self._fail(True, req_id, f"unsupported upstream response: {e}")

        for m in messages:
            if not isinstance(m, dict) or "method" in m or "id" not in m or ("result" not in m and "error" not in m):
                return self._fail(True, req_id, "unsupported upstream server message")
        matched = [m for m in messages if m.get("id") == req_id]
        if len(messages) != 1 or len(matched) != 1:
            return self._fail(True, req_id, "upstream response did not match request")
        if method == "initialize" and isinstance(matched[0].get("result"), dict):
            pv = matched[0]["result"].get("protocolVersion")
            if isinstance(pv, str):
                self.protocol_version = pv
        return matched

    @staticmethod
    def _fail(expects_reply: bool, req_id: Any, message: str) -> list[dict]:
        return [rpc_error(req_id, -32000, message)] if expects_reply else []

    def close(self) -> None:
        """Best-effort, bounded session close on EOF. Errors are ignored."""
        if not self.session_id or self.lost:
            return
        try:
            self.relay.call("DELETE", "/mcp", self._headers("DELETE"), None)
        except AdapterError:
            pass


# ---- knowledge mode ------------------------------------------------------

def knowledge_routes(allow_write: bool) -> set[tuple[str, str]]:
    return set(KNOWLEDGE_READ_ROUTES) | (set(KNOWLEDGE_WRITE_ROUTES) if allow_write else set())


KNOWLEDGE_TOOL_NAME = "knowledge_request"


def knowledge_tool_schema(routes: set[tuple[str, str]]) -> dict:
    return {
        "name": KNOWLEDGE_TOOL_NAME,
        "description": "Call an allowlisted knowledge API endpoint on the remote relay through SSH. "
                       "Returns the actual HTTP status and body.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "method": {"type": "string", "enum": sorted({m for m, _ in routes})},
                "path": {"type": "string", "enum": sorted({p for _, p in routes})},
                "body": {"description": "POST only: JSON object or array"},
                "service_id": {"type": "string", "description": "sent as x-tdai-service-id"},
            },
            "required": ["method", "path"],
            "additionalProperties": False,
        },
    }


def validate_knowledge_args(args: Any, routes: set[tuple[str, str]]) -> tuple[str, str, Any, str | None]:
    if not isinstance(args, dict):
        raise ValueError("arguments must be an object")
    method, path = args.get("method"), args.get("path")
    if not (isinstance(method, str) and isinstance(path, str) and (method, path) in routes):
        raise ValueError("route not allowed")
    body = args.get("body")
    if method == "GET":
        if body is not None:
            raise ValueError("GET does not take a body")
        body_value = None
    elif body is None:
        body_value = None
    elif isinstance(body, (dict, list)):
        body_value = body
    else:
        raise ValueError("body must be JSON")
    if len(json.dumps(body_value, ensure_ascii=False).encode("utf-8")) > MAX_KNOWLEDGE_BODY_BYTES:
        raise ValueError("body too large")
    service_id = args.get("service_id")
    if service_id is not None and not (isinstance(service_id, str) and SERVICE_ID_RE.fullmatch(service_id)):
        raise ValueError("invalid service_id")
    return method, path, body_value, service_id


class KnowledgeBridge:
    def __init__(self, relay: Relay, allow_write: bool, token: str | None):
        self.relay = relay
        self.routes = knowledge_routes(allow_write)
        self.token = token  # never logged, never echoed, only sent in the SSH stdin envelope

    def handle(self, msg: Any) -> list[dict]:
        if not isinstance(msg, dict):
            return [rpc_error(None, -32600, "invalid request")]
        if "id" not in msg:
            return []  # notifications, e.g. notifications/initialized
        rid, method, params = msg["id"], msg.get("method"), msg.get("params")
        if method == "initialize":
            return [rpc_result(rid, {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "ondemand-knowledge", "version": "1"},
            })]
        if method == "ping":
            return [rpc_result(rid, {})]
        if method == "tools/list":
            return [rpc_result(rid, {"tools": [knowledge_tool_schema(self.routes)]})]
        if method == "tools/call":
            if not isinstance(params, dict) or params.get("name") != KNOWLEDGE_TOOL_NAME:
                return [rpc_error(rid, -32602, "unknown tool")]
            return [rpc_result(rid, self._call(params.get("arguments")))]
        return [rpc_error(rid, -32601, "method not found")]

    def _call(self, args: Any) -> dict:
        try:
            method, path, body, service_id = validate_knowledge_args(args, self.routes)
        except ValueError as e:
            return tool_result(f"rejected: {e}", True)
        headers = {"Accept": "application/json"}
        if method == "POST":
            headers["Content-Type"] = "application/json"
        if service_id:
            headers["x-tdai-service-id"] = service_id
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        try:
            resp = self.relay.call(method, path, headers, body)
        except AdapterError as e:
            return tool_result(f"transport error: {e}", True)
        ok = 200 <= resp["status"] < 300
        return tool_result(json.dumps({"status": resp["status"], "body": resp["body"]}, ensure_ascii=False), not ok)


# ---- entry point ---------------------------------------------------------

def main(argv: list[str] | None = None, stdin=None, stdout=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--service", required=True, choices=["basic", "knowledge"])
    parser.add_argument("--ssh-host", required=True, help="simple SSH alias")
    parser.add_argument("--remote-relay", required=True, help="absolute POSIX path to relay script")
    parser.add_argument("--remote-config", required=True, help="absolute POSIX path to relay config")
    parser.add_argument("--audit", help="optional audit log file (metadata only)")
    args = parser.parse_args(argv)
    if not valid_host(args.ssh_host):
        parser.error("--ssh-host must be a simple SSH alias")
    if not valid_posix_abs(args.remote_relay):
        parser.error("--remote-relay must be an absolute POSIX path")
    if not valid_posix_abs(args.remote_config):
        parser.error("--remote-config must be an absolute POSIX path")

    stdin = stdin if stdin is not None else sys.stdin.buffer
    stdout = stdout if stdout is not None else sys.stdout.buffer
    relay = Relay(args.ssh_host, args.remote_relay, args.remote_config, args.service, Audit(args.audit))
    if args.service == "basic":
        bridge = BasicBridge(relay)
        serve(bridge.handle, stdin, stdout, on_eof=bridge.close)
    else:
        allow_write = os.environ.get("ONDEMAND_KNOWLEDGE_ALLOW_WRITE") == "1"
        bridge = KnowledgeBridge(relay, allow_write, os.environ.get("KNOWLEDGE_SERVICE_KEY") or None)
        serve(bridge.handle, stdin, stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
