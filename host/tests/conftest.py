"""No test may put a window of SyncPad on the screen of whoever runs it. test_popup.py and test_startpanel.py make their own, far off screen."""
from syncpad import asking, popup, startpanel

popup.SHOW = startpanel.SHOW = asking.SHOW = False

from syncpad import rights  # noqa: E402

# Most tests are about what a phone does, not whether it may: test_rights.py has the real first values.
REAL_NEW = dict(rights.NEW)
rights.NEW.update(rights.OLD)
