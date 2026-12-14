"""Tiny local web chat for OptiBot (stdlib server, no extra dependencies).

    python chat.py            # then open http://localhost:8000
"""
from __future__ import annotations

import json
import logging
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from ask import ask

PAGE = (Path(__file__).parent / "web" / "chat.html").read_bytes()
log = logging.getLogger("chat")


class Handler(BaseHTTPRequestHandler):
    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            self._send(200, PAGE, "text/html; charset=utf-8")
        else:
            self._send(404, b"not found", "text/plain")

    def do_POST(self):
        if self.path != "/api/ask":
            return self._send(404, b"not found", "text/plain")
        try:
            data = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            question = (data.get("question") or "").strip()[:2000]
            if not question:
                return self._send(400, b'{"error":"empty question"}', "application/json")
            result = ask(question, data.get("history") or [])
            self._send(200, json.dumps(result).encode(), "application/json")
        except Exception as exc:
            log.exception("ask failed")
            self._send(500, json.dumps({"error": str(exc)}).encode(), "application/json")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    host, port = os.getenv("HOST", "127.0.0.1"), int(os.getenv("PORT", "8000"))
    log.info("OptiBot chat on http://localhost:%d", port)
    ThreadingHTTPServer((host, port), Handler).serve_forever()


if __name__ == "__main__":
    main()
