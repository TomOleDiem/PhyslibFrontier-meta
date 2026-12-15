"""The writer's tools over MCP, for agent harnesses that run their own loop (Claude Code, opencode).

A minimal MCP server (streamable HTTP, JSON responses), on 127.0.0.1 only, that needs a random
token on every request, so other programs on the computer can't call the tools. The calls go
through base.ToolBox, as every backend's do.
"""

from __future__ import annotations

import json
import secrets
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from agents.base import ToolBox

SERVER_NAME = "writer"
PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")


class ToolServer:
    """A minimal MCP server (streamable HTTP, JSON responses) for the writer's tools.

    Listens only on 127.0.0.1, and every request must carry a random token,
    so other programs on the computer can't call the tools.
    """

    def __init__(self, tools: list, log, max_calls: int):
        self.box = ToolBox(tools, log, max_calls)
        self.token = secrets.token_urlsafe(32)
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:  # quiet
                pass

            def do_GET(self) -> None:
                self.send_response(HTTPStatus.METHOD_NOT_ALLOWED)
                self.end_headers()

            do_DELETE = do_GET

            def do_POST(self) -> None:
                if self.path.split("?")[0] != "/mcp" or \
                        not secrets.compare_digest(self.headers.get("Authorization", ""), f"Bearer {server.token}"):
                    self.send_response(HTTPStatus.UNAUTHORIZED)
                    self.end_headers()
                    return
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                    message = json.loads(self.rfile.read(min(length, 10_000_000)))
                except (ValueError, OSError):
                    self.send_response(HTTPStatus.BAD_REQUEST)
                    self.end_headers()
                    return
                messages = message if isinstance(message, list) else [message]
                replies = [r for r in (server.handle(m) for m in messages if isinstance(m, dict)) if r is not None]
                if not replies:
                    self.send_response(HTTPStatus.ACCEPTED)
                    self.end_headers()
                    return
                body = json.dumps(replies if isinstance(message, list) else replies[0]).encode()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_address[1]}/mcp"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.http.shutdown()
        self.http.server_close()

    def handle(self, message: dict) -> dict | None:
        method, ident = message.get("method"), message.get("id")
        if ident is None:  # a notification, such as notifications/initialized
            return None
        if method == "initialize":
            asked = (message.get("params") or {}).get("protocolVersion")
            result = {"protocolVersion": asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
                      "capabilities": {"tools": {"listChanged": False}},
                      "serverInfo": {"name": "physlib-frontier-writer", "version": "1"}}
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": [{"name": t.name, "description": t.description, "inputSchema": t.schema}
                                for t in self.box.tools.values()]}
        elif method == "tools/call":
            params = message.get("params") or {}
            result = self.call(params.get("name"), params.get("arguments") or {})
        else:
            return {"jsonrpc": "2.0", "id": ident, "error": {"code": -32601, "message": f"Unknown method {method}"}}
        return {"jsonrpc": "2.0", "id": ident, "result": result}

    def call(self, name: str, arguments: dict) -> dict:
        text, is_error = self.box.call(name, arguments)
        return {"content": [{"type": "text", "text": text}], "isError": is_error}
