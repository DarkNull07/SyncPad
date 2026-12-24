"""A laptop with sendcode.py for the phone app's tests (SendCodesTest.kt). Lines in: "offer PATH", "get CODE ID PORT". Out: "offered CODE ID PORT", "state WORD"."""
import asyncio
import sys
import threading
import time
from pathlib import Path

sys.path[:0] = [str(Path(__file__).parent.parent), str(Path(__file__).parent)]
from test_sendcode import Side  # noqa: E402

loop = asyncio.new_event_loop()
threading.Thread(target=loop.run_forever, daemon=True).start()


async def start():
    from iroh import iroh_ffi as f
    f.uniffi_set_event_loop(asyncio.get_running_loop())
asyncio.run_coroutine_threadsafe(start(), loop).result(10)
me = Side(loop, Path(sys.argv[1]), "Studio")
print("ready", flush=True)
for line in sys.stdin:
    what, _, rest = line.strip().partition(" ")
    if what == "offer":
        x = me.one(me.offer([rest]))
        while x.state == "opening":
            time.sleep(.02)
        id_ = str(x.ep.id())
        print("offered", x.code, id_, me.where[id_][0].rsplit(":", 1)[1], flush=True)
    else:
        code, id_, port = rest.split()
        me.where[id_] = [f"127.0.0.1:{port}"]
        x = me.one(me.get(code))
        while x.state == "finding":
            time.sleep(.02)
        me.accept(x.id)
    while x.state in ("ready", "offered", "active"):
        time.sleep(.05)
    print("state", x.state, x.why, flush=True)
