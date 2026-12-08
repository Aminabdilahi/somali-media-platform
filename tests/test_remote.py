"""Remote-support agent: pairing, consent and validation over its real local HTTP interface."""

import http.client
import json
import time

import pytest

from snapcast.remote.agent import AgentHooks, RemoteAgent
from snapcast.remote.injector import InjectionUnavailable, Injector

ORIGIN = "https://snapcast.example.com"


class FakeInjector(Injector):
    def __init__(self):
        self.log = []

    def move(self, x, y):
        self.log.append(("move", round(x, 3), round(y, 3)))

    def button(self, b, down):
        self.log.append(("button", b, down))

    def wheel(self, dx, dy):
        self.log.append(("wheel", dx, dy))

    def key(self, code, down):
        self.log.append(("key", code, down))

    def text(self, text):
        self.log.append(("text", text))


@pytest.fixture
def agent():
    calls = {"session": [], "service": []}
    inj = FakeInjector()
    hooks = AgentHooks(session_requested=calls["session"].append, service_requested=calls["service"].append,
                       run_read_service=lambda req: {"echo": req.action})
    a = RemoteAgent(hooks, injector_factory=lambda: inj)
    a.start(port=48900)
    a.calls, a.inj = calls, inj
    yield a
    a.stop()


def call(agent, method, path, body=None, token=None, origin=ORIGIN, host=None):
    conn = http.client.HTTPConnection("127.0.0.1", agent.port, timeout=5)
    headers = {"Content-Type": "application/json", "Host": host or f"127.0.0.1:{agent.port}"}
    if origin:
        headers["Origin"] = origin
    if token:
        headers["Authorization"] = f"Bearer {token}"
    conn.request(method, path, body=json.dumps(body) if body is not None else None, headers=headers)
    resp = conn.getresponse()
    data = resp.read()
    hdrs = dict(resp.getheaders())
    conn.close()
    return resp.status, (json.loads(data) if data else {}), hdrs


def pair(agent):
    st, data, _ = call(agent, "POST", "/pair", {"code": agent.snapshot()["pair_code"]})
    assert st == 200
    return data["token"]


def approve(agent, token, guest="Ali"):
    st, data, _ = call(agent, "POST", "/session/request", {"guest": guest}, token)
    assert st == 200 and data["session"] == "requested" and agent.calls["session"] == [guest]
    agent.approve_session(True)


def test_listens_only_on_loopback_and_checks_host_header(agent):
    assert agent._server.server_address[0] == "127.0.0.1"
    st, data, _ = call(agent, "GET", "/status", host="evil.example.com")
    assert st == 403 and "host" in data["error"].lower()


def test_cors_preflight_allows_private_network_access(agent):
    st, _, hdrs = call(agent, "OPTIONS", "/pair")
    assert st == 204 and hdrs["Access-Control-Allow-Origin"] == ORIGIN
    assert hdrs["Access-Control-Allow-Private-Network"] == "true"


def test_pairing_requires_code_https_and_limits_attempts(agent):
    st, _, _ = call(agent, "POST", "/pair", {"code": agent.snapshot()["pair_code"]}, origin="http://evil.example.com")
    assert st == 403
    first = agent.snapshot()["pair_code"]
    for _ in range(4):
        assert call(agent, "POST", "/pair", {"code": "000000" if first != "000000" else "111111"})[0] == 403
    st, data, _ = call(agent, "POST", "/pair", {"code": "999999" if first != "999999" else "888888"})
    assert st == 403 and "new pairing code" in data["error"]
    assert agent.snapshot()["pair_code"] != first          # brute force gets a fresh code
    token = pair(agent)
    assert len(token) == 64 and agent.snapshot()["paired"]
    assert agent.snapshot()["pair_code"] != first          # codes are single use


def test_requests_need_token_and_same_origin(agent):
    assert call(agent, "GET", "/status")[0] == 401
    token = pair(agent)
    assert call(agent, "GET", "/status", token=token)[0] == 200
    assert call(agent, "GET", "/status", token=token, origin="https://other.example.com")[0] == 403
    assert call(agent, "GET", "/status", token="0" * 64)[0] == 401


def test_nothing_is_controlled_before_the_owner_approves(agent):
    token = pair(agent)
    ev = {"events": [{"t": "move", "x": 0.5, "y": 0.5}]}
    assert call(agent, "POST", "/input", ev, token)[0] == 403
    call(agent, "POST", "/session/request", {"guest": "Ali"}, token)
    assert call(agent, "POST", "/input", ev, token)[0] == 403     # requested but not yet approved
    agent.approve_session(False)
    assert call(agent, "POST", "/input", ev, token)[0] == 403
    st, data, _ = call(agent, "GET", "/events?after=0", token=token)
    assert [e["type"] for e in data["events"]] == ["session-requested", "session-denied"]
    assert agent.inj.log == []


def test_input_is_validated_and_applied(agent):
    token = pair(agent)
    approve(agent, token)
    events = [{"t": "move", "x": 0.25, "y": 0.75}, {"t": "button", "b": "left", "down": True},
              {"t": "button", "b": "left", "down": False}, {"t": "wheel", "dx": 0, "dy": 2},
              {"t": "key", "code": "KeyA", "down": True}, {"t": "key", "code": "KeyA", "down": False},
              {"t": "text", "text": "Salaan\x07!"}]
    st, data, _ = call(agent, "POST", "/input", {"events": events}, token)
    assert st == 200 and data["applied"] == 7
    assert agent.inj.log[0] == ("move", 0.25, 0.75) and agent.inj.log[-1] == ("text", "Salaan!")
    for bad in ({"t": "move", "x": 2, "y": 0}, {"t": "key", "code": "rm -rf", "down": True},
                {"t": "button", "b": "left", "down": "yes"}, {"t": "exec", "cmd": "calc"},
                {"t": "text", "text": "x" * 5000}):
        assert call(agent, "POST", "/input", {"events": [bad]}, token)[0] == 400, bad


def test_stopping_releases_held_keys_and_buttons(agent):
    token = pair(agent)
    approve(agent, token)
    call(agent, "POST", "/input", {"events": [{"t": "key", "code": "ControlLeft", "down": True},
                                              {"t": "button", "b": "right", "down": True}]}, token)
    agent.end_session()
    assert ("key", "ControlLeft", False) in agent.inj.log and ("button", "right", False) in agent.inj.log
    assert call(agent, "POST", "/input", {"events": [{"t": "move", "x": 0, "y": 0}]}, token)[0] == 403
    st, data, _ = call(agent, "GET", "/events?after=0", token=token)
    assert data["events"][-1]["type"] == "session-ended"


def test_read_services_answer_and_write_services_wait_for_the_owner(agent):
    token = pair(agent)
    approve(agent, token)
    st, data, _ = call(agent, "POST", "/service", {"id": "r1", "action": "system.info"}, token)
    assert st == 200 and data["status"] == "running"
    st, data, _ = call(agent, "POST", "/service", {"id": "w1", "action": "apps.uninstall",
                                                   "params": {"key": "apt:vlc"}}, token)
    assert data["status"] == "awaiting-approval"
    assert [r.action for r in agent.calls["service"]] == ["apps.uninstall"]   # handed to the owner, not run
    assert call(agent, "POST", "/service", {"id": "x", "action": "shell.run"}, token)[0] == 400
    agent.service_finished("w1", False, "The person at the computer declined.")
    deadline = time.time() + 5
    while time.time() < deadline:
        events = call(agent, "GET", "/events?after=0", token=token)[1]["events"]
        results = {e["id"]: e for e in events if e["type"] == "service-result"}
        if "r1" in results:
            break
        time.sleep(0.05)
    assert results["r1"]["ok"] and results["r1"]["data"] == {"echo": "system.info"}
    assert not results["w1"]["ok"] and "declined" in results["w1"]["message"]


def test_control_unavailable_still_allows_services(agent):
    def unavailable():
        raise InjectionUnavailable("Wayland session")

    agent._injector_factory = unavailable
    token = pair(agent)
    approve(agent, token)
    events = call(agent, "GET", "/events?after=0", token=token)[1]["events"]
    approved = next(e for e in events if e["type"] == "session-approved")
    assert approved["control"] is False and "Wayland" in approved["control_error"]
    assert call(agent, "POST", "/input", {"events": [{"t": "move", "x": 0, "y": 0}]}, token)[0] == 409
    assert call(agent, "POST", "/service", {"id": "r", "action": "apps.list"}, token)[0] == 200


def test_switching_off_closes_the_port(agent):
    port = agent.port
    agent.stop()
    with pytest.raises(OSError):
        http.client.HTTPConnection("127.0.0.1", port, timeout=2).request("GET", "/status")


def test_website_never_sees_the_pairing_code(agent):
    token = pair(agent)
    st, data, _ = call(agent, "GET", "/status", token=token)
    assert st == 200 and "pair_code" not in data and data["paired"]
    assert "pair_code" not in call(agent, "GET", "/events?after=0", token=token)[1]["state"]
