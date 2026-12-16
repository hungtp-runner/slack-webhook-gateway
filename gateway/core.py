import hashlib
import hmac
import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

MAX_BODY = 65536


class Rejected(ValueError):
    def __init__(self, status, reason):
        self.status = status
        self.reason = reason
        super().__init__(reason)


def verify(secret, body, timestamp, signature, now=None):
    if not re.fullmatch(r"[0-9]{1,12}", timestamp or ""):
        raise Rejected(403, "unauthorized")
    if abs((time.time() if now is None else now) - int(timestamp)) > 300:
        raise Rejected(403, "unauthorized")
    if not re.fullmatch(r"v0=[a-f0-9]{64}", signature or ""):
        raise Rejected(403, "unauthorized")
    expected = "v0=" + hmac.new(secret, b"v0:" + timestamp.encode() + b":" + body,
                               hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature):
        raise Rejected(403, "unauthorized")


def parse_interaction(body, team_id, app_id):
    try:
        form = parse_qs(body.decode("utf-8"), strict_parsing=True,
                        keep_blank_values=True, max_num_fields=2)
        if set(form) != {"payload"} or len(form["payload"]) != 1:
            raise ValueError()
        payload = json.loads(form["payload"][0])
        if not isinstance(payload, dict):
            raise ValueError()
        team = payload.get("team")
        if not isinstance(team, dict) or team.get("id") != team_id or payload.get("api_app_id") != app_id:
            raise Rejected(403, "identity_not_allowed")
        kind = payload.get("type")
        if kind == "block_actions":
            actions = payload.get("actions")
            if not isinstance(actions, list) or len(actions) != 1 or not isinstance(actions[0], dict):
                raise ValueError()
            if actions[0].get("type") != "button":
                raise Rejected(422, "unsupported_interaction")
            key = actions[0].get("action_id")
        elif kind in ("shortcut", "message_action"):
            key = payload.get("callback_id")
        else:
            raise Rejected(422, "unsupported_interaction")
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", key):
            raise ValueError()
        return key
    except (ValueError, TypeError, KeyError, UnicodeError, RecursionError) as exc:
        if isinstance(exc, Rejected):
            raise
        raise Rejected(400, "malformed_payload") from None


@dataclass(frozen=True)
class Route:
    name: str
    prefix: str
    url: str
    token: str


@dataclass(frozen=True)
class Config:
    secret: bytes
    team_id: str
    app_id: str
    routes: tuple

    def resolve(self, key):
        matches = [r for r in self.routes if key.startswith(r.prefix)]
        if not matches:
            raise Rejected(422, "unknown_route")
        return max(matches, key=lambda r: len(r.prefix))


def load_config(filename):
    """Trusted local configuration; payloads never supply destinations or tokens."""
    try:
        data = json.loads(Path(filename).read_text())
        if set(data) != {"signing_secret_file", "team_id", "app_id", "routes"}:
            raise ValueError()
        secret = Path(data["signing_secret_file"]).read_bytes().strip()
        if not 16 <= len(secret) <= 1024:
            raise ValueError()
        if not re.fullmatch(r"T[A-Z0-9]+", data["team_id"]) or not re.fullmatch(r"A[A-Z0-9]+", data["app_id"]):
            raise ValueError()
        if not isinstance(data["routes"], list) or not 1 <= len(data["routes"]) <= 32:
            raise ValueError()
        routes = []
        for item in data["routes"]:
            if set(item) != {"name", "prefix", "url", "token_file"}:
                raise ValueError()
            if not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", item["name"]):
                raise ValueError()
            if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,62}_", item["prefix"]):
                raise ValueError()
            url = urlsplit(item["url"])
            if (url.scheme != "https" or not url.hostname or url.username or url.password
                    or url.fragment or url.query or url.port not in (None, 443)
                    or any(c.isspace() or ord(c) < 32 for c in item["url"])):
                raise ValueError()
            token = Path(item["token_file"]).read_text().strip()
            if not re.fullmatch(r"[A-Za-z0-9._~-]{16,2048}", token):
                raise ValueError()
            routes.append(Route(item["name"], item["prefix"], item["url"], token))
        if len({r.name for r in routes}) != len(routes) or len({r.prefix for r in routes}) != len(routes):
            raise ValueError()
        return Config(secret, data["team_id"], data["app_id"], tuple(routes))
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        raise ValueError("invalid configuration or unreadable secret file") from None


def request_id(timestamp, body):
    return hashlib.sha256(timestamp.encode() + b":" + body).hexdigest()
