"""Battery, timeline, temporary permissions and diagnosis (syncpad/hub.py)."""
import json
import time

from syncpad import hub
from syncpad.config import Config
from test_webapp import _app

LAP = b"\x02\xfe" * 8


def test_what_another_device_says_is_checked():
    assert hub.health_of({"battery": 55, "charging": True, "rtt": 12.4}) == {"battery": 55, "charging": True, "rtt": 12}
    for bad in (None, [], {"battery": 101}, {"battery": True}, {"battery": "9"}, {"rtt": -1}, {"rtt": 1e9}):
        assert hub.health_of(bad) == {}
    b = hub.battery()
    assert b is None or 0 <= b["battery"] <= 100


def test_timeline_keeps_the_newest_and_survives_a_broken_line(tmp_path):
    a = hub.Activity(tmp_path / "activity.jsonl")
    for i in range(int(a.KEEP * 1.5) + 2):
        a.add("on", f"n{i}")
    got = a.read(10_000)
    assert a.KEEP <= len(got) < a.KEEP * 1.5 and got[0]["text"] == f"n{int(a.KEEP * 1.5) + 1}"
    with open(a.path, "a") as f:
        f.write('{"half\n7\n')
    a.add("on", "after")
    assert hub.Activity(a.path).read()[0]["text"] == "after"
    v = a.version
    assert a.clear() and a.read() == [] and a.version > v


def _lease(tmp_path, **perms):
    c, now = Config(tmp_path), [1000.0]
    c.add_host(LAP, b"h" * 32, "Studio", "fp")
    c.set_host_perms(LAP, **perms)
    return c, now, hub.Leases(c, lambda d, p: c.set_host_perms(d, **p), lambda: now[0])


def test_an_hour_ends_and_a_restart_ends_it_too(tmp_path):
    c, now, l = _lease(tmp_path, clipboard=False)
    assert l.begin(LAP, "hour") and not l.begin(b"x" * 8, "hour")
    c.set_host_perms(LAP, control=True, clipboard=True, files=True)
    c.host_seen(LAP, "10.0.0.9")
    c.save()
    assert Config(tmp_path).host_perms(LAP) == {"control": False, "clipboard": False, "files": "ask", "internet": False}
    now[0] += 3599
    assert l.due(set()) == [] and c.host_perms(LAP)["control"] and l.state(LAP) == {"how": "hour", "mins": 1}
    now[0] += 2
    assert l.due({LAP}) == [LAP] and l.state(LAP) == {"how": "always"}
    assert c.host_perms(LAP) == Config(tmp_path).host_perms(LAP) == {"control": False, "clipboard": False, "files": "ask", "internet": False}


def test_a_session_lasts_over_a_short_drop(tmp_path):
    c, now, l = _lease(tmp_path)
    l.begin(LAP, "session")
    c.set_host_perms(LAP, control=True)
    now[0] += 500
    assert l.due(set()) == [], "it has not even connected yet"
    l.due({LAP})
    l.due(set())
    now[0] += 30
    assert l.due(set()) == [] and l.due({LAP}) == []
    now[0] += 500
    l.due(set())
    now[0] += 61
    assert l.due(set()) == [LAP] and not c.host_perms(LAP)["control"]


def test_always_keeps_what_is_allowed_now_and_a_no_outlasts_the_lease(tmp_path):
    c, now, l = _lease(tmp_path)
    l.begin(LAP, "hour")
    c.set_host_perms(LAP, control=True, clipboard=False)
    assert not l.config.devices[LAP]["base"]["clipboard"]
    l.begin(LAP, "always")
    assert Config(tmp_path).host_perms(LAP)["control"] and l.all == {}


def _facts(**k):
    return {**dict(name="Studio", connected=False, via="", rtt=None, relay=False, enabled=True, stopped=False, network=True, tried={}, far=None,
                   remote_here=True, allowed_here=True, known_far=True, online=True), **k}


def _bad(**k):
    return [c["title"] for c in hub.diagnose_laptop(_facts(**k)) if c["state"] == "bad"]


def test_diagnosis_names_the_reason():
    assert _bad(connected=True, via="lan", rtt=3) == []
    assert "relay" in _bad(connected=True, via="internet", relay=True)[0]
    assert "disconnected" in _bad(stopped=True)[0]
    assert "not running" in _bad(tried={"lan": "refused", "found": "unseen"})[0]
    assert "not found on this network" in _bad(tried={"found": "unseen"})[0]
    assert "not allowed for Studio here" in _bad(allowed_here=False)[0]
    assert "not told" in _bad(known_far=False)[0]
    assert "said no" in _bad(far="hungup")[0] and "not found over the internet" in _bad(far="unseen")[0]
    for tried in ("unseen", "silent", "refused", "hungup", "other", "network"):
        for c in hub.diagnose_laptop(_facts(tried={"lan": tried}, far="silent")):
            assert c["state"] != "bad" or c["fix"], c


def test_the_page_gets_it_and_the_timeline_hears_of_everything(tmp_path, monkeypatch):
    from syncpad.server import Transfer
    app, server = _app(tmp_path, monkeypatch)
    try:
        api, h, pid = app_api(app), app.hub, LAP.hex()
        now = [time.time()]
        h.clock = h.leases.clock = lambda: now[0]
        json.dumps(app.snapshot())
        h.tick()
        app.peers[pid].status, app.peers[pid].via = "connected", "lan"
        assert h.tick()
        t = Transfer("a.txt", 3, True, "active")
        t.peer = LAP
        server.transfers.appendleft(t)
        h.tick()
        t.state = "done"
        h.tick()
        h.tick()
        server.link.target.audit.write(event="look", peer=pid, name="Studio", only=True)
        app.peers[pid].status = "searching"
        h.tick()
        now[0] += 5
        app.peers[pid].status = "connected"
        h.tick()
        app.peers[pid].status = "searching"
        h.tick()
        now[0] += 21
        h.tick()
        assert [e["text"] for e in api.hub_activity()][::-1] == ["connected over Wi-Fi", "a.txt sent", "opened this screen", "disconnected"]
        assert api.hub_lease(pid, "hour") and not api.hub_lease(pid, "forever")
        api.link_set_perms(pid, {"control": True})
        assert app.hub.state()["dev"][pid]["lease"]["how"] == "hour" and app.config.host_perms(LAP)["control"]
        now[0] += 3601
        h.tick()
        assert not app.config.host_perms(LAP)["control"] and "ended" in api.hub_activity()[0]["text"]
        d = api.hub_diagnose(pid)
        assert not d["ok"] and d["checks"] and "Studio" in hub.report(d["name"], d["checks"], "0")
        assert api.hub_diagnose("zz") is None and api.hub_diagnose((b"\x01\xff" * 8).hex())["checks"]
        api.hub_actions(["speed", "nonsense", "send", "send"])
        assert h.actions() == ["speed", "send"]
    finally:
        app.quitting = True
        app.overlay.stop(wait=5)
        server.stop()


def app_api(app):
    from syncpad.webapp import Api
    return Api(app)
