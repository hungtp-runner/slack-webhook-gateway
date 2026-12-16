import sqlite3
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

from .core import MAX_BODY, Rejected, parse_interaction, request_id, verify
from .store import Full


def handler(config, store):
    class Handler(BaseHTTPRequestHandler):
        server_version = "PortfolioGateway"
        sys_version = ""

        def setup(self):
            super().setup()
            self.connection.settimeout(2)

        def log_message(self, *args):
            pass  # Never put raw paths, bodies, response URLs or credentials in logs.

        def reply(self, status):
            self.send_response(status)
            self.send_header("Content-Length", "0")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()

        def do_GET(self):
            self.reply(200 if self.path == "/healthz" else 404)

        def do_POST(self):
            try:
                if self.path != "/slack/interactions":
                    raise Rejected(404, "not_found")
                for key in ("Content-Length", "Content-Type", "X-Slack-Request-Timestamp", "X-Slack-Signature"):
                    if len(self.headers.get_all(key, [])) != 1:
                        raise Rejected(400, "invalid_headers")
                if self.headers.get("Transfer-Encoding") is not None:
                    raise Rejected(400, "unsupported_encoding")
                if self.headers.get("Content-Encoding", "identity") != "identity":
                    raise Rejected(415, "unsupported_encoding")
                raw_length = self.headers["Content-Length"]
                if not raw_length.isascii() or not raw_length.isdecimal() or len(raw_length) > 8:
                    raise Rejected(400, "invalid_length")
                length = int(raw_length)
                if not 0 < length <= MAX_BODY:
                    raise Rejected(413, "body_too_large")
                if self.headers["Content-Type"].split(";", 1)[0].strip().lower() != "application/x-www-form-urlencoded":
                    raise Rejected(415, "unsupported_media_type")
                body = self.rfile.read(length)
                if len(body) != length:
                    raise Rejected(400, "truncated_body")
                timestamp = self.headers["X-Slack-Request-Timestamp"]
                verify(config.secret, body, timestamp, self.headers["X-Slack-Signature"])
                key = parse_interaction(body, config.team_id, config.app_id)
                route = config.resolve(key)
                store.enqueue(request_id(timestamp, body), route.name, body, time.time())
                self.reply(200)  # Only after durable local commit (including duplicates).
            except Rejected as exc:
                self.reply(exc.status)
            except (Full, sqlite3.Error, OSError):
                self.reply(503)

    return Handler


def serve(config, store, bind="127.0.0.1", port=8080):
    # Small lab adapter, deliberately single-threaded; deploy behind a protected proxy.
    return HTTPServer((bind, port), handler(config, store))
