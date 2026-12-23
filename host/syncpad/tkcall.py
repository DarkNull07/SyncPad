"""Work for a Tk thread, done the moment somebody asks, instead of a timer on that thread looking for it.

Tcl lets another thread run a command on the Tk thread, but that thread then waits until it is done. So a
small thread of its own does the asking: wake() only sets an event, and never holds up the pointer or a link.
"""
import threading
import tkinter


class TkCall:
    """wake() makes fn() run on root's thread soon. Several wakes before it runs may become one."""

    def __init__(self, root, fn):
        """On the Tk thread. Runs fn from the first turn of root's main loop on."""
        self.root, self.closed = root, False
        self._cmd = root.register(fn)
        self._ev = threading.Event()
        self._ev.set()                              # what was asked for before now
        root.after(0, threading.Thread(target=self._run, daemon=True, name="syncpad-tk-call").start)

    def wake(self):
        self._ev.set()

    def close(self):
        self.closed = True
        self._ev.set()

    def _run(self):
        missed = 0
        while True:
            self._ev.wait()
            self._ev.clear()                        # before running: what is asked meanwhile gets another turn
            if self.closed:
                return
            try:
                self.root.tk.call(self._cmd)
                missed = 0
            except RuntimeError:                    # Tk already waited a second for its main loop
                missed += 1
                if missed > 5:                      # it has ended
                    return
                self._ev.set()
            except tkinter.TclError:                # the window is gone
                return
