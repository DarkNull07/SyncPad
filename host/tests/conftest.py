"""No test may put the popup on the screen of whoever runs it. test_popup.py makes its own, far off screen."""
from syncpad import popup

popup.SHOW = False
