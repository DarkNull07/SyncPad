"""The lock-screen helper's agent and its client, without SYSTEM rights and without typing anything."""
import ctypes
import socket
import struct
import threading
import time

import pytest

from syncpad import agent, winput
from syncpad.config import Config
from syncpad.server import Server
from syncpad.winput import INPUT, KEYBDINPUT, DryInput


class FakeUser32:
    """Stands in for SendInput, so the test types nothing on this computer."""

    def __init__(self):
        self.calls = []

    def SendInput(self, n, arr, size):
        self.calls.append([arr[i].type for i in range(n)])
        return n


@pytest.fixture
def running(tmp_path, monkeypatch):
    key = tmp_path / "agent.key"
    key.write_bytes(b"k" * 32)
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    monkeypatch.setattr(agent, "KEY", key)
    monkeypatch.setattr(agent, "PORT", port)
    fake = FakeUser32()
    monkeypatch.setattr(winput, "user32", fake)
    threading.Thread(target=agent.agent, daemon=True).start()
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", port), 0.2).close()
            break
        except OSError:
            time.sleep(0.05)
    return fake, key


def keys(n):
    arr = (INPUT * n)()
    for i in range(n):
        arr[i].type = 1
        arr[i].ki = KEYBDINPUT(0x41, 0, 0, 0, 0)
    return bytes(arr)


def test_paired_client_gets_input_through(running):
    fake, _ = running
    c = agent.Client()
    assert c.send(keys(2))
    assert c.query() is False              # this test runs on the ordinary desktop
    for _ in range(40):
        if fake.calls:
            break
        time.sleep(0.05)
    assert fake.calls == [[1, 1]]


def test_only_mouse_and_keyboard_events(running):
    fake, _ = running
    c = agent.Client()
    bad = bytearray(keys(1))
    bad[0] = 2                             # INPUT_HARDWARE
    assert c.send(bytes(bad))
    assert c.send(b"\x00" * 7)             # not a whole event
    assert c.send(keys(agent.MAX_EVENTS + 1))
    c.query()
    assert fake.calls == []


def test_wrong_key_gets_nothing(running, tmp_path, monkeypatch):
    fake, key = running
    wrong = tmp_path / "wrong.key"
    wrong.write_bytes(b"x" * 32)
    monkeypatch.setattr(agent, "KEY", wrong)
    c = agent.Client()
    assert not c.send(keys(1))             # the agent's proof does not match, so nothing is sent
    assert fake.calls == []


def test_unlock_types_the_secret_on_the_lock_screen(tmp_path):
    class Locked:
        def query(self):
            return True

    srv = Server(Config(tmp_path / "cfg"), DryInput(), port=0, discovery_port=0, bind="127.0.0.1", clipboard=False)
    srv.agent = Locked()

    class S:
        sent = []

        def send(self, **m):
            self.sent.append(m)
    srv.unlock("aB3!", S())
    for _ in range(40):
        if any(e[:2] == ("key", "enter") for e in srv.inp.log):
            break
        time.sleep(0.05)
    log = [e for e in srv.inp.log if e[0] in ("key", "text")]
    typed = log[log.index(("key", "backspace", False)) + 1:]
    assert typed == [("key", "a", True), ("key", "a", False),
                     ("key", "shift", True), ("key", "b", True), ("key", "b", False), ("key", "shift", False),
                     ("key", "3", True), ("key", "3", False), ("text", "!"), ("key", "enter", True), ("key", "enter", False)]


def test_unlock_says_what_is_missing(tmp_path):
    srv = Server(Config(tmp_path / "cfg"), DryInput(), port=0, discovery_port=0, bind="127.0.0.1", clipboard=False)

    class S:
        sent = []

        def send(self, **m):
            self.sent.append(m)
    s = S()
    srv.unlock("1234", s)
    assert "Lock screen and admin windows" in s.sent[0]["s"]
    assert not srv.inp.log


def test_input_struct_is_what_the_agent_expects():
    assert ctypes.sizeof(INPUT) == 40      # 64-bit Windows; both ends are the same build


def test_secure_desktop_gets_real_keys_for_text():
    """The PIN box ignores Unicode characters, so on the lock screen they are typed as keys."""
    sent = []
    inp = winput.WinInput()
    old = winput.sender
    winput.sender = lambda raw: sent.append(raw) or True
    try:
        inp.text("a1!")
    finally:
        winput.sender = old
    events = []
    for raw in sent:
        arr = (INPUT * (len(raw) // 40)).from_buffer_copy(raw)
        events += agent._real_keys(list(arr))
    vks = [(e.ki.wVk, not e.ki.dwFlags & winput.KEYUP) for e in events]
    assert vks == [(0x41, True), (0x41, False), (0x31, True), (0x31, False),
                   (0xA0, True), (0x31, True), (0x31, False), (0xA0, False)]


def test_capture_is_a_jpeg_with_a_header():
    b = agent._capture(640, 40, 0)
    cx, cy, w, h, mons = struct.unpack(">HHHHB", b[:9])
    assert 0 < w <= 640 and h > 0 and mons >= 1 and b[9:11] == b"\xff\xd8"
