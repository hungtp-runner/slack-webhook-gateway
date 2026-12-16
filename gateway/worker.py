import socket
import time
import uuid
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener, ProxyHandler


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def send(route, body, identity):
    # No environment proxy, redirects, payload URL or Slack signature forwarding.
    request = Request(route.url, data=body, method="POST", headers={
        "Content-Type": "application/x-www-form-urlencoded",
        "Authorization": "Bearer " + route.token,
        "Idempotency-Key": identity,
    })
    try:
        with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=5) as response:
            return response.status
    except HTTPError as exc:
        status = exc.code
        exc.close()
        return status
    except (URLError, TimeoutError, socket.timeout, OSError):
        return 0


def step(store, config, transport=send, now=None):
    fixed_clock = now is not None
    now = time.time() if now is None else now
    owner = uuid.uuid4().hex
    job = store.claim(now, owner)
    if not job:
        return None
    route = next((r for r in config.routes if r.name == job["route"]), None)
    if route is None:
        state, result = "dead", "route_removed"
    elif job["attempts"] > 5:
        state, result = "dead", "attempts_exhausted"
    else:
        status = transport(route, job["body"], job["id"])
        result = "transport_error" if status == 0 else "http_" + str(status)
        if 200 <= status < 300:
            state = "done"
        elif (status == 0 or status in (408, 429) or 500 <= status < 600) and job["attempts"] < 5:
            state = "pending"
        else:
            state = "dead"
    finished = now if fixed_clock else time.time()
    due = finished + min(300, 2 ** job["attempts"])
    store.finish(job["id"], owner, state, due, result)
    return {"id": job["id"], "state": state, "result": result}
