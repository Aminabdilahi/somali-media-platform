"""Remote-support agent: lets a SnapCast live session control this computer, with consent.

How the parts fit together::

    helper's browser ──WebRTC data channel──▶ host's browser (SnapCast website)
                                                  │  http://127.0.0.1:<port>  (this agent, paired)
                                                  ▼
                                     RemoteAgent ──▶ mouse/keyboard (injector)
                                                 └─▶ SnapCast engines (apps, updates, backups)

Safety rules enforced here, not in the browser:

* The agent only listens while the person at this computer has switched
  "Allow remote support" on, only on 127.0.0.1, and only answers requests whose
  Host header is 127.0.0.1/localhost (DNS-rebinding protection).
* A browser must first be paired with the 6-digit code shown in SnapCast; five
  wrong codes replace the code. After pairing, every request must carry the
  token and come from the same website origin.
* Nothing from the remote side is applied until the person at this computer
  approves the session in a SnapCast dialog. The approval lasts for that session
  only; installs, removals, updates and backups need their own approval each.
* While control is active SnapCast shows an always-on-top banner with a Stop
  button. Stopping (or the session ending) releases any held keys and buttons.
"""

from __future__ import annotations

import hmac
import json
import logging
import secrets
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse

from .injector import BUTTONS, InjectionUnavailable, Injector
from .keymap import is_known

log = logging.getLogger(__name__)

DEFAULT_PORT = 47821
PORT_RANGE = 10
MAX_PAIR_ATTEMPTS = 5
MAX_EVENTS_PER_REQUEST = 200
MAX_TEXT = 2000
MAX_BODY = 64 * 1024

READ_SERVICES = {"system.info", "apps.list", "catalog.list", "updates.check"}
WRITE_SERVICES = {"apps.install", "apps.uninstall", "updates.apply", "backup.create"}


class AgentError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


@dataclass
class ServiceRequest:
    id: str
    action: str
    params: dict[str, Any]
    guest: str


@dataclass
class AgentHooks:
    """Callbacks into the user interface. Called from the agent's threads."""

    session_requested: Callable[[str], None] = lambda guest: None
    service_requested: Callable[[ServiceRequest], None] = lambda req: None
    run_read_service: Callable[[ServiceRequest], Any] = lambda req: None
    state_changed: Callable[[], None] = lambda: None


@dataclass
class _State:
    enabled: bool = False
    pair_code: str = ""
    pair_failures: int = 0
    token: str = ""
    origin: str = ""
    session: str = "none"          # none | requested | active
    guest: str = ""
    control_error: str = ""        # why mouse/keyboard control is unavailable (services still work)
    events: list[dict] = field(default_factory=list)
    seq: int = 0


class RemoteAgent:
    def __init__(self, hooks: AgentHooks | None = None,
                 injector_factory: Callable[[], Injector] | None = None) -> None:
        self.hooks = hooks or AgentHooks()
        self._injector_factory = injector_factory
        self._injector: Injector | None = None
        self._s = _State()
        self._lock = threading.RLock()
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._held_keys: set[str] = set()
        self._held_buttons: set[str] = set()
        self.port = 0

    # ------------------------------------------------------------- local controls
    def start(self, port: int = DEFAULT_PORT) -> int:
        """Switch remote support on: listen on 127.0.0.1 and show a pairing code."""
        with self._lock:
            if self._server:
                return self.port
            last_error: OSError | None = None
            for p in range(port, port + PORT_RANGE):
                try:
                    self._server = ThreadingHTTPServer(("127.0.0.1", p), _make_handler(self))
                    break
                except OSError as e:
                    last_error = e
            if not self._server:
                raise OSError(f"No free local port between {port} and {port + PORT_RANGE - 1}: {last_error}")
            self._server.daemon_threads = True
            self.port = self._server.server_address[1]
            self._s = _State(enabled=True, pair_code=_new_code())
            self._thread = threading.Thread(target=self._server.serve_forever, name="snapcast-remote-agent",
                                            daemon=True)
            self._thread.start()
            log.info("remote support enabled on 127.0.0.1:%s", self.port)
        self.hooks.state_changed()
        return self.port

    def stop(self) -> None:
        """Switch remote support off entirely (ends any session, forgets the pairing)."""
        with self._lock:
            self._end_session_locked("Remote support was switched off on the computer.")
            server, self._server = self._server, None
            self._s = _State()
        if server:
            server.shutdown()
            server.server_close()
        self._close_injector()
        log.info("remote support disabled")
        self.hooks.state_changed()

    def approve_session(self, allowed: bool) -> None:
        """Answer from the person at this computer to the pending session request."""
        with self._lock:
            if self._s.session != "requested":
                return
            if not allowed:
                self._s.session, guest = "none", self._s.guest
                self._push({"type": "session-denied", "message": "The person at the computer declined the request."})
                log.info("remote session from %s declined", guest)
            else:
                self._s.session = "active"
                self._s.control_error = ""
                if self._injector_factory:
                    try:
                        self._injector = self._injector_factory()
                    except InjectionUnavailable as e:
                        self._s.control_error = str(e)
                    except Exception as e:  # noqa: BLE001 - report, keep services working
                        self._s.control_error = f"Mouse and keyboard control could not start: {e}"
                self._push({"type": "session-approved", "control": not self._s.control_error,
                            "control_error": self._s.control_error})
                log.info("remote session approved for %s", self._s.guest)
        self.hooks.state_changed()

    def end_session(self, reason: str = "The person at the computer stopped remote control.") -> None:
        with self._lock:
            self._end_session_locked(reason)
        self._close_injector()
        self.hooks.state_changed()

    def service_finished(self, req_id: str, ok: bool, message: str, data: Any = None) -> None:
        with self._lock:
            self._push({"type": "service-result", "id": req_id, "ok": ok, "message": message, "data": data})

    def service_progress(self, req_id: str, message: str) -> None:
        with self._lock:
            self._push({"type": "service-progress", "id": req_id, "message": message[-300:]})

    # ------------------------------------------------------------------- state
    @property
    def enabled(self) -> bool:
        return self._s.enabled

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            s = self._s
            return {"enabled": s.enabled, "port": self.port, "pair_code": s.pair_code, "paired": bool(s.token),
                    "origin": s.origin, "session": s.session, "guest": s.guest, "control_error": s.control_error}

    def _public_state(self) -> dict[str, Any]:
        """What the paired website may see: never the pairing code."""
        state = self.snapshot()
        state.pop("pair_code", None)
        return state

    # --------------------------------------------------------- request handling
    def handle(self, method: str, path: str, headers: dict[str, str], body: bytes) -> tuple[int, dict]:
        url = urlparse(path)
        origin = headers.get("origin", "")
        with self._lock:
            if not self._s.enabled:
                raise AgentError(503, "Remote support is switched off on this computer.")
            if url.path == "/pair" and method == "POST":
                return 200, self._pair(origin, _json(body))
            self._authenticate(origin, headers.get("authorization", ""))
        if url.path == "/status" and method == "GET":
            return 200, self._public_state()
        if url.path == "/events" and method == "GET":
            after = int((parse_qs(url.query).get("after") or ["0"])[0] or 0)
            with self._lock:
                return 200, {"events": [e for e in self._s.events if e["seq"] > after], "state": self._public_state()}
        if url.path == "/session/request" and method == "POST":
            return 200, self._request_session(_json(body))
        if url.path == "/session/end" and method == "POST":
            self.end_session("The session was closed.")
            return 200, {"ended": True}
        if url.path == "/input" and method == "POST":
            return 200, self._input(_json(body))
        if url.path == "/service" and method == "POST":
            return 200, self._service(_json(body))
        raise AgentError(404, "Unknown request.")

    def _pair(self, origin: str, data: dict) -> dict:
        if not _origin_allowed(origin):
            raise AgentError(403, "Pairing is only possible from an https:// website.")
        code = str(data.get("code", "")).strip()
        if not code or not hmac.compare_digest(code, self._s.pair_code):
            self._s.pair_failures += 1
            if self._s.pair_failures >= MAX_PAIR_ATTEMPTS:
                self._s.pair_code, self._s.pair_failures = _new_code(), 0
                self.hooks.state_changed()
                raise AgentError(403, "Too many wrong codes. SnapCast shows a new pairing code.")
            raise AgentError(403, "Wrong pairing code.")
        # Pairing replaces any earlier browser and ends its session.
        self._end_session_locked("Another browser was paired with this computer.")
        self._s.token, self._s.origin, self._s.pair_failures = secrets.token_hex(32), origin, 0
        self._s.pair_code = _new_code()        # single use
        log.info("remote support paired with %s", origin)
        self.hooks.state_changed()
        return {"token": self._s.token}

    def _authenticate(self, origin: str, authorization: str) -> None:
        token = authorization[7:] if authorization.lower().startswith("bearer ") else ""
        if not self._s.token or not token or not hmac.compare_digest(token, self._s.token):
            raise AgentError(401, "Not paired. Enter the pairing code shown in SnapCast.")
        if origin != self._s.origin:
            raise AgentError(403, "This website is not the one paired with SnapCast.")

    def _request_session(self, data: dict) -> dict:
        guest = str(data.get("guest", "")).strip()[:80] or "A remote helper"
        with self._lock:
            if self._s.session == "active":
                return {"session": "active"}
            self._s.session, self._s.guest = "requested", guest
            self._push({"type": "session-requested", "guest": guest})
        self.hooks.state_changed()
        self.hooks.session_requested(guest)
        return {"session": "requested"}

    def _require_active(self) -> None:
        if self._s.session != "active":
            raise AgentError(403, "Remote control has not been approved on the computer.")

    def _input(self, data: dict) -> dict:
        events = data.get("events")
        if not isinstance(events, list) or len(events) > MAX_EVENTS_PER_REQUEST:
            raise AgentError(400, "Invalid input events.")
        with self._lock:
            self._require_active()
            inj = self._injector
            if inj is None:
                raise AgentError(409, self._s.control_error or "Mouse and keyboard control is unavailable.")
            applied = 0
            for ev in events:
                self._apply(inj, _validate_event(ev))
                applied += 1
        return {"applied": applied}

    def _apply(self, inj: Injector, ev: dict) -> None:
        t = ev["t"]
        if t == "move":
            inj.move(ev["x"], ev["y"])
        elif t == "button":
            inj.button(ev["b"], ev["down"])
            (self._held_buttons.add if ev["down"] else self._held_buttons.discard)(ev["b"])
        elif t == "wheel":
            inj.wheel(ev["dx"], ev["dy"])
        elif t == "key":
            inj.key(ev["code"], ev["down"])
            (self._held_keys.add if ev["down"] else self._held_keys.discard)(ev["code"])
        elif t == "text":
            inj.text(ev["text"])

    def _service(self, data: dict) -> dict:
        req_id = str(data.get("id", ""))[:64]
        action = str(data.get("action", ""))
        params = data.get("params") or {}
        if not req_id or not isinstance(params, dict):
            raise AgentError(400, "Invalid service request.")
        if action not in READ_SERVICES | WRITE_SERVICES:
            raise AgentError(400, f"Unknown service: {action}")
        with self._lock:
            self._require_active()
            req = ServiceRequest(req_id, action, {k: v for k, v in params.items() if isinstance(v, (str, int, bool))},
                                 self._s.guest)
        if action in READ_SERVICES:
            threading.Thread(target=self._run_read, args=(req,), daemon=True).start()
            return {"status": "running"}
        with self._lock:
            self._push({"type": "service-pending", "id": req_id,
                        "message": "Waiting for the person at the computer to approve."})
        self.hooks.service_requested(req)
        return {"status": "awaiting-approval"}

    def _run_read(self, req: ServiceRequest) -> None:
        try:
            data = self.hooks.run_read_service(req)
            self.service_finished(req.id, True, "", data)
        except Exception as e:  # noqa: BLE001 - reported to the helper
            log.debug("read service failed", exc_info=True)
            self.service_finished(req.id, False, getattr(e, "user_message", None) or str(e))

    # ----------------------------------------------------------------- helpers
    def _push(self, event: dict) -> None:
        self._s.seq += 1
        event = {"seq": self._s.seq, "time": time.time(), **event}
        self._s.events.append(event)
        del self._s.events[:-200]

    def _end_session_locked(self, reason: str) -> None:
        if self._s.session == "none":
            return
        self._release_held()
        self._s.session = "none"
        self._push({"type": "session-ended", "message": reason})
        log.info("remote session ended: %s", reason)

    def _release_held(self) -> None:
        inj = self._injector
        if not inj:
            return
        for code in list(self._held_keys):
            try:
                inj.key(code, False)
            except Exception:  # noqa: BLE001
                pass
        for b in list(self._held_buttons):
            try:
                inj.button(b, False)
            except Exception:  # noqa: BLE001
                pass
        self._held_keys.clear()
        self._held_buttons.clear()

    def _close_injector(self) -> None:
        with self._lock:
            inj, self._injector = self._injector, None
        if inj:
            try:
                inj.close()
            except Exception:  # noqa: BLE001
                pass


# --------------------------------------------------------------- validation
def _new_code() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


def _origin_allowed(origin: str) -> bool:
    u = urlparse(origin)
    if u.scheme == "https" and u.hostname:
        return True
    # Development servers on this computer.
    return u.scheme == "http" and u.hostname in ("localhost", "127.0.0.1")


def _json(body: bytes) -> dict:
    try:
        data = json.loads(body.decode("utf-8") or "{}")
    except (UnicodeDecodeError, ValueError) as e:
        raise AgentError(400, "Invalid JSON.") from e
    if not isinstance(data, dict):
        raise AgentError(400, "Invalid JSON.")
    return data


def _num(v: Any, lo: float, hi: float) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v != v or not lo <= v <= hi:
        raise AgentError(400, "Invalid input value.")
    return float(v)


def _validate_event(ev: Any) -> dict:
    if not isinstance(ev, dict):
        raise AgentError(400, "Invalid input event.")
    t = ev.get("t")
    if t == "move":
        return {"t": t, "x": _num(ev.get("x"), 0, 1), "y": _num(ev.get("y"), 0, 1)}
    if t == "button":
        if ev.get("b") not in BUTTONS or not isinstance(ev.get("down"), bool):
            raise AgentError(400, "Invalid mouse button.")
        return {"t": t, "b": ev["b"], "down": ev["down"]}
    if t == "wheel":
        return {"t": t, "dx": int(_num(ev.get("dx", 0), -20, 20)), "dy": int(_num(ev.get("dy", 0), -20, 20))}
    if t == "key":
        if not isinstance(ev.get("code"), str) or not is_known(ev["code"]) or not isinstance(ev.get("down"), bool):
            raise AgentError(400, "Invalid key.")
        return {"t": t, "code": ev["code"], "down": ev["down"]}
    if t == "text":
        text = ev.get("text")
        if not isinstance(text, str) or not text or len(text) > MAX_TEXT:
            raise AgentError(400, "Invalid text.")
        return {"t": t, "text": "".join(ch for ch in text if ch in "\n\t" or ord(ch) >= 32)}
    raise AgentError(400, "Unknown input event.")


# ----------------------------------------------------------------------- HTTP
def _make_handler(agent: RemoteAgent):
    class Handler(BaseHTTPRequestHandler):
        server_version = "SnapCastAgent/1"

        def log_message(self, fmt, *args):  # noqa: A003 - quiet; our own logging is enough
            log.debug("agent http: " + fmt, *args)

        def _host_ok(self) -> bool:
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
            return host in ("127.0.0.1", "localhost")

        def _cors(self) -> None:
            origin = self.headers.get("Origin", "")
            if origin and _origin_allowed(origin):
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")
                self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                # Chrome's Private Network Access: allow this https site to reach 127.0.0.1.
                self.send_header("Access-Control-Allow-Private-Network", "true")
                self.send_header("Access-Control-Max-Age", "600")

        def _reply(self, status: int, payload: dict) -> None:
            data = json.dumps(payload).encode()
            self.send_response(status)
            self._cors()
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_OPTIONS(self):  # noqa: N802
            if not self._host_ok():
                return self._reply(403, {"error": "Forbidden host."})
            self.send_response(204)
            self._cors()
            self.send_header("Content-Length", "0")
            self.end_headers()

        def _handle(self, method: str) -> None:
            if not self._host_ok():
                return self._reply(403, {"error": "Forbidden host."})
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY:
                return self._reply(413, {"error": "Request too large."})
            body = self.rfile.read(length) if length else b""
            headers = {k.lower(): v for k, v in self.headers.items()}
            try:
                status, payload = agent.handle(method, self.path, headers, body)
            except AgentError as e:
                status, payload = e.status, {"error": e.message}
            except OSError as e:
                status, payload = 409, {"error": str(e.strerror or e)}
            except Exception:  # noqa: BLE001
                log.exception("agent request failed")
                status, payload = 500, {"error": "Internal error in the SnapCast agent."}
            self._reply(status, payload)

        def do_GET(self):  # noqa: N802
            self._handle("GET")

        def do_POST(self):  # noqa: N802
            self._handle("POST")

    return Handler
