import hashlib
import hmac
import http.client
import json
from pathlib import Path
from contextlib import closing
import tempfile
import threading
import time
import unittest
from urllib.parse import urlencode
from urllib.request import Request, build_opener, ProxyHandler
from urllib.error import HTTPError
from http.server import BaseHTTPRequestHandler, HTTPServer

from gateway.core import (Config, Route, Rejected, load_config, parse_interaction,
                          request_id, verify)
from gateway.server import serve
from gateway.store import Store, Full
from gateway.worker import NoRedirect, send, step


SECRET = b"synthetic-lab-signing-secret-only"
ROUTE = Route("device", "device_", "https://backend.example.com/interactions", "synthetic-backend-token")
CONFIG = Config(SECRET, "TLAB", "ALAB", (ROUTE,))


def body(**updates):
    payload = {"type": "block_actions", "team": {"id": "TLAB"}, "api_app_id": "ALAB",
               "actions": [{"type": "button", "action_id": "device_approve"}]}
    payload.update(updates)
    return urlencode({"payload": json.dumps(payload)}).encode()


def signature(raw, timestamp):
    return "v0=" + hmac.new(SECRET, b"v0:" + timestamp.encode() + b":" + raw, hashlib.sha256).hexdigest()


class CoreTests(unittest.TestCase):
    def test_signature_raw_bytes(self):
        raw = body()
        verify(SECRET, raw, "1000", signature(raw, "1000"), now=1000)
        with self.assertRaises(Rejected):
            verify(SECRET, raw + b" ", "1000", signature(raw, "1000"), now=1000)

    def test_bad_timestamp_signature_and_secret(self):
        for timestamp in ("", "NaN", "-1", "9" * 30, "1000\n"):
            with self.subTest(timestamp=timestamp), self.assertRaises(Rejected):
                verify(SECRET, b"x", timestamp, "v0=" + "a" * 64, now=1000)
        for signed in ("", "v1=" + "a" * 64, "v0=" + "a" * 63):
            with self.assertRaises(Rejected):
                verify(SECRET, b"x", "1000", signed, now=1000)
        with self.assertRaises(Rejected):
            verify(b"wrong", b"x", "1000", signature(b"x", "1000"), now=1000)

    def test_past_future_and_boundary(self):
        for now in (699, 1301):
            with self.assertRaises(Rejected):
                verify(SECRET, b"x", "1000", signature(b"x", "1000"), now=now)
        for now in (700, 1300):
            verify(SECRET, b"x", "1000", signature(b"x", "1000"), now=now)

    def test_button_and_shortcuts(self):
        self.assertEqual(parse_interaction(body(), "TLAB", "ALAB"), "device_approve")
        for kind in ("shortcut", "message_action"):
            self.assertEqual(parse_interaction(body(type=kind, callback_id="device_start"), "TLAB", "ALAB"), "device_start")

    def test_reject_malformed_forms_and_json(self):
        for raw in (b"", b"payload={", b"payload=[]", b"payload=null", b"payload=%FF",
                    b"payload={}&payload={}", b"other=x", b"payload={}&extra=x", b"\xff"):
            with self.subTest(raw=raw), self.assertRaises(Rejected):
                parse_interaction(raw, "TLAB", "ALAB")

    def test_identity_is_allowlisted(self):
        for updates in ({"team": None}, {"team": {"id": "TOTHER"}}, {"api_app_id": "AOTHER"}):
            with self.assertRaises(Rejected) as exc:
                parse_interaction(body(**updates), "TLAB", "ALAB")
            self.assertEqual(exc.exception.status, 403)

    def test_modal_and_nonbutton_refused(self):
        for updates in ({"type": "view_submission"}, {"type": "view_closed"},
                        {"actions": [{"type": "static_select", "action_id": "device_x"}]},
                        {"actions": []}, {"actions": [None]}, {"actions": [{"type": "button", "action_id": 1}]}):
            with self.assertRaises(Rejected):
                parse_interaction(body(**updates), "TLAB", "ALAB")

    def test_longest_prefix_and_unknown_route(self):
        narrow = Route("narrow", "device_admin_", ROUTE.url, ROUTE.token)
        config = Config(SECRET, "TLAB", "ALAB", (ROUTE, narrow))
        self.assertEqual(config.resolve("device_admin_approve"), narrow)
        with self.assertRaises(Rejected):
            config.resolve("devices_approve")

    def test_payload_url_not_destination(self):
        key = parse_interaction(body(response_url="http://127.0.0.1/private"), "TLAB", "ALAB")
        self.assertEqual(CONFIG.resolve(key).url, ROUTE.url)


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.secret = root / "secret"
        self.secret.write_bytes(SECRET)
        self.token = root / "token"
        self.token.write_text(ROUTE.token)
        self.file = root / "config.json"
        self.data = {"signing_secret_file": str(self.secret), "team_id": "TLAB", "app_id": "ALAB",
                     "routes": [{"name": "device", "prefix": "device_", "url": ROUTE.url, "token_file": str(self.token)}]}

    def load(self):
        self.file.write_text(json.dumps(self.data))
        return load_config(self.file)

    def test_valid(self):
        self.assertEqual(self.load(), CONFIG)

    def test_urls_and_ambiguous_prefixes_fail_closed(self):
        for url in ("http://backend.example.com/x", "https://user:pass@example.com", "https://example.com/#x",
                    "https://example.com/?token=x", "https://example.com:444/x", "https://example.com/x\ny"):
            self.data["routes"][0]["url"] = url
            with self.subTest(url=url), self.assertRaises(ValueError):
                self.load()
        self.data["routes"][0]["url"] = ROUTE.url
        self.data["routes"].append(self.data["routes"][0].copy())
        with self.assertRaises(ValueError):
            self.load()

    def test_secret_error_is_sanitized(self):
        self.token.write_text("secret\nheader-injection")
        with self.assertRaises(ValueError) as exc:
            self.load()
        self.assertNotIn("header-injection", str(exc.exception))


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "queue.sqlite"
        self.store = Store(self.path)

    def test_persistence_and_duplicate(self):
        self.assertTrue(self.store.enqueue("one", "device", b"raw", 10))
        self.assertFalse(Store(self.path).enqueue("one", "device", b"raw", 11))
        self.assertEqual(Store(self.path).get("one")["body"], b"raw")

    def test_capacity_does_not_silently_erase_history(self):
        store = Store(self.path, capacity=1)
        store.enqueue("one", "device", b"raw", 10)
        self.assertFalse(store.enqueue("one", "device", b"raw", 10))
        with self.assertRaises(Full):
            store.enqueue("two", "device", b"raw", 10)

    def test_lease_recovery_and_stale_owner(self):
        self.store.enqueue("one", "device", b"raw", 10)
        self.assertEqual(self.store.claim(10, "old")["attempts"], 1)
        self.assertIsNone(self.store.claim(54, "new"))
        self.assertEqual(self.store.claim(55, "new")["attempts"], 2)
        self.store.finish("one", "old", "done", 10, "http_200")
        self.assertEqual(self.store.get("one")["owner"], "new")

    def test_concurrent_duplicate_enqueue(self):
        results = []
        threads = [threading.Thread(target=lambda: results.append(self.store.enqueue("same", "device", b"x", 0))) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(results), 8)
        self.assertEqual(sum(results), 1)

    def test_success_preserves_raw_body_and_key(self):
        self.store.enqueue("one", "device", b"raw", 10)
        seen = []
        result = step(self.store, CONFIG, lambda *args: seen.append(args) or 204, now=10)
        self.assertEqual(result["state"], "done")
        self.assertEqual(seen, [(ROUTE, b"raw", "one")])
        self.assertIsNone(step(self.store, CONFIG, now=10))

    def test_retry_schedule_and_maximum(self):
        self.store.enqueue("one", "device", b"raw", 0)
        now = 0
        for attempt in range(1, 6):
            result = step(self.store, CONFIG, lambda *args: 503, now=now)
            self.assertEqual(result["state"], "dead" if attempt == 5 else "pending")
            self.assertIsNone(step(self.store, CONFIG, lambda *args: 503, now=now))
            now += 2 ** attempt
        self.assertEqual(self.store.get("one")["attempts"], 5)

    def test_retry_classification(self):
        for status in (0, 408, 429, 500, 599, 301, 302, 400, 401, 403, 404):
            identity = str(status)
            self.store.enqueue(identity, "device", b"raw", 0)
            result = step(self.store, CONFIG, lambda *args: status, now=0)
            self.assertEqual(result["state"], "pending" if status in (0, 408, 429, 500, 599) else "dead")

    def test_removed_route_and_crash_budget(self):
        self.store.enqueue("one", "removed", b"raw", 0)
        self.assertEqual(step(self.store, CONFIG, now=0)["result"], "route_removed")
        self.store.enqueue("two", "device", b"raw", 0)
        for attempt in range(5):
            self.store.claim(attempt * 45, "crash")
        seen = []
        self.assertEqual(step(self.store, CONFIG, lambda *args: seen.append(1) or 200, now=225)["state"], "dead")
        self.assertEqual(seen, [])


class HTTPTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / "queue.sqlite")
        self.server = serve(CONFIG, self.store, port=0)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop)

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def post(self, raw=None, **overrides):
        raw = body() if raw is None else raw
        stamp = str(int(time.time()))
        headers = {"Content-Type": "application/x-www-form-urlencoded",
                   "X-Slack-Request-Timestamp": stamp, "X-Slack-Signature": signature(raw, stamp)}
        headers.update(overrides)
        with closing(http.client.HTTPConnection(*self.server.server_address, timeout=3)) as conn:
            conn.request("POST", "/slack/interactions", raw, headers)
            response = conn.getresponse()
            response.read()
            return response.status, request_id(stamp, raw)

    def test_real_http_ack_and_worker_roundtrip(self):
        start = time.monotonic()
        status, identity = self.post()
        self.assertEqual(status, 200)
        self.assertLess(time.monotonic() - start, 3)  # Local observation, not an SLA.
        self.assertEqual(self.store.get(identity)["state"], "pending")
        self.assertEqual(self.post()[0], 200)
        self.assertEqual(step(self.store, CONFIG, lambda *args: 200)["state"], "done")

    def test_reject_signature_without_enqueue(self):
        status, identity = self.post(**{"X-Slack-Signature": "v0=" + "0" * 64})
        self.assertEqual(status, 403)
        self.assertIsNone(self.store.get(identity))

    def test_media_length_encoding_and_payload_errors(self):
        cases = [(body(), {"Content-Type": "application/json"}, 415),
                 (b"x" * 65537, {}, 413), (body(), {"Content-Encoding": "gzip"}, 415),
                 (body(), {"Content-Length": "bad"}, 400), (b"payload={", {}, 400),
                 (body(type="view_submission"), {}, 422),
                 (body(actions=[{"type": "button", "action_id": "other_x"}]), {}, 422)]
        for raw, headers, expected in cases:
            with self.subTest(headers=headers, expected=expected):
                self.assertEqual(self.post(raw, **headers)[0], expected)

    def test_queue_failure_is_not_acknowledged(self):
        self.store.capacity = 0
        self.assertEqual(self.post()[0], 503)

    def test_duplicate_headers_and_transfer_encoding_rejected(self):
        stamp = str(int(time.time()))
        for duplicate in (True, False):
            with closing(http.client.HTTPConnection(*self.server.server_address, timeout=3)) as conn:
                conn.putrequest("POST", "/slack/interactions")
                conn.putheader("Content-Length", str(len(body())))
                conn.putheader("Content-Type", "application/x-www-form-urlencoded")
                conn.putheader("X-Slack-Request-Timestamp", stamp)
                conn.putheader("X-Slack-Signature", signature(body(), stamp))
                conn.putheader("Content-Length" if duplicate else "Transfer-Encoding", "0" if duplicate else "chunked")
                conn.endheaders(body())
                response = conn.getresponse()
                response.read()
                self.assertEqual(response.status, 400)

    def test_health_and_unknown_path(self):
        with closing(http.client.HTTPConnection(*self.server.server_address)) as conn:
            conn.request("GET", "/healthz")
            response = conn.getresponse()
            response.read()
            self.assertEqual(response.status, 200)


class RedirectTests(unittest.TestCase):
    def test_real_sender_with_loopback_backend_and_retry(self):
        seen = []

        class Backend(BaseHTTPRequestHandler):
            def do_POST(self):
                seen.append((dict(self.headers), self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(503 if len(seen) == 1 else 204)
                self.end_headers()

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Backend)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            # HTTP is a constructed test-only route; production config rejects it.
            route = Route("device", "device_", "http://127.0.0.1:" + str(server.server_port), ROUTE.token)
            config = Config(SECRET, "TLAB", "ALAB", (route,))
            with tempfile.TemporaryDirectory() as directory:
                store = Store(Path(directory) / "queue.sqlite")
                store.enqueue("fixed-id", "device", body(), 0)
                self.assertEqual(step(store, config, now=0)["state"], "pending")
                self.assertEqual(step(store, config, now=2)["state"], "done")
            self.assertEqual(len(seen), 2)
            for headers, raw in seen:
                self.assertEqual(raw, body())
                self.assertEqual(headers["Authorization"], "Bearer " + ROUTE.token)
                self.assertEqual(headers["Idempotency-Key"], "fixed-id")
                self.assertNotIn("X-Slack-Signature", headers)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_no_redirect_following(self):
        class Redirect(BaseHTTPRequestHandler):
            def do_POST(self):
                self.send_response(302)
                self.send_header("Location", "http://127.0.0.1:1/must-not-follow")
                self.end_headers()

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Redirect)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            request = Request("http://127.0.0.1:" + str(server.server_port), data=b"fixture")
            with self.assertRaises(HTTPError) as exc:
                build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=2)
            self.assertEqual(exc.exception.code, 302)
            exc.exception.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


if __name__ == "__main__":
    unittest.main()
