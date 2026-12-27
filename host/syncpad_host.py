"""SyncPad for Windows. Run with no arguments for the window and tray icon."""
import argparse
import ctypes
import multiprocessing
import sys
import time


def main():
    ap = argparse.ArgumentParser(prog="SyncPad")
    ap.add_argument("--hidden", action="store_true", help="start in the tray")
    ap.add_argument("--console", action="store_true", help="no window; print the pairing link")
    ap.add_argument("--dry-run", action="store_true", help="print input instead of performing it")
    ap.add_argument("--port", type=int)
    ap.add_argument("--config", help="settings folder")
    ap.add_argument("--local-only", action="store_true", help="listen on 127.0.0.1 only (USB)")
    ap.add_argument("--no-remote", action="store_true", help="not reachable from other networks")
    ap.add_argument("--remote", action="store_true", help="reachable from other networks even with --local-only")
    ap.add_argument("--helper", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--agent", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--install-helper", metavar="USER", help=argparse.SUPPRESS)
    ap.add_argument("--uninstall-helper", metavar="USER", help=argparse.SUPPRESS)
    ap.add_argument("--after-update", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--result", help=argparse.SUPPRESS)
    a = ap.parse_args()

    # The lock-screen helper's roles (see syncpad/agent.py). Installing and removing run elevated.
    if a.helper or a.agent or a.install_helper or a.uninstall_helper:
        from pathlib import Path
        from syncpad import agent
        if a.install_helper or a.uninstall_helper:
            # Run elevated from the Settings switch: say how it went, so the window can show it.
            try:
                agent.install(a.install_helper) if a.install_helper else agent.uninstall()
                msg, code = "ok", 0
            except Exception as e:
                agent.log(f"{'install' if a.install_helper else 'uninstall'} failed: {e}")
                msg, code = str(e)[:300] or type(e).__name__, 1
            if a.result:
                try:
                    Path(a.result).write_text(msg, "utf-8")
                except OSError:
                    pass
            return code
        elif a.helper:
            agent.helper()
        else:
            agent.agent()
        return 0

    from syncpad import single, wire
    port = wire.TCP_PORT if a.port is None else a.port
    windowed = not (a.console or a.dry_run or a.config)
    if windowed and not a.after_update and single.show_running(port, a.hidden):
        return 0

    from syncpad.config import Config
    from syncpad.server import Server
    from syncpad.usb import Usb
    from syncpad.winput import DryInput, full_speed, set_dpi_aware
    set_dpi_aware()
    full_speed()
    if a.dry_run:                       # for trying things out: nobody is there to answer, and nothing is pressed
        from syncpad import rights
        rights.NEW.update(rights.OLD)

    config = Config(a.config)
    server = Server(config, DryInput(echo=True) if a.dry_run else None, port=port,
                    discovery_port=0 if a.local_only else wire.DISCOVERY_PORT,
                    bind="127.0.0.1" if a.local_only else "0.0.0.0", clipboard=not a.dry_run)
    # Straight after an update the previous copy may still be closing: give it a moment.
    started = False
    for _ in range(30 if a.after_update else 1):
        try:
            server.start()
            started = True
            break
        except OSError:
            time.sleep(0.5)
    if not started and windowed:
        for _ in range(20):                 # started twice in a row: the first one is still opening
            if single.show_running(port, a.hidden):
                return 0
            time.sleep(0.25)
    if not started:
        # The usual second start never gets here: it was passed on above.
        msg = f"SyncPad cannot start: another program, or an older SyncPad, is using port {port}."
        if a.console:
            print(msg)
        else:
            ctypes.windll.user32.MessageBoxW(None, msg, "SyncPad", 0x40)
        return 1
    if not a.dry_run:
        from syncpad import agent, winput
        server.agent = agent.Client()
        server.agent_eye = agent.Client()
        winput.sender = server.agent.send
        server.watch_lock()
    if a.remote or not (a.local_only or a.no_remote):
        from syncpad.remote import Remote
        server.remote = Remote(config, server.port, on_change=lambda: server.on_change())
        server.remote.on_ready = server.remote_ready
        server.remote.start()
    # Laptop to laptop (Link): the protocol is always listening; capturing input only starts
    # once Link is on and another laptop is paired.
    if not a.dry_run:
        from syncpad.linkbackend import install
        install(server, input_factory=None if a.console else "auto")

    if a.console:
        print(config.pair_link(server.port), flush=True)
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            server.stop()
        return 0

    from syncpad.webapp import choose_app
    usb = Usb(server.port)
    usb.enabled = config.settings["usb"]
    app = choose_app(config, server, usb, hidden=a.hidden)
    if windowed:
        single.listen(port, lambda: app.q.put("show"))
    usb.start()
    app.run()
    return 0


if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
