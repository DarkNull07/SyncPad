"""Starting SyncPad while it runs."""
import os
import subprocess
import sys
import threading
from pathlib import Path

from syncpad import single

HOST = Path(__file__).parent.parent


def test_a_second_start_shows_the_first():
    port = 20000 + os.getpid() % 20000
    assert not single.show_running(port)
    asked = threading.Event()
    single.listen(port, asked.set)
    # A real second start: it leaves by itself, without a message box, and changes nothing.
    run = lambda *a: subprocess.run([sys.executable, str(HOST / "syncpad_host.py"), "--port", str(port), *a], timeout=20).returncode
    assert run("--hidden") == 0 and not asked.wait(0.3)         # started with Windows: no window wanted
    assert run() == 0 and asked.wait(2)
    asked.clear()
    assert run() == 0 and asked.wait(2)                         # and again
