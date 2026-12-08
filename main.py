#!/usr/bin/env python3
"""Pi Zero 2 W alarm clock.

Web page to set a weekly alarm schedule, buzzer on GPIO26, button on GPIO17
(to GND, internal pull-up). A 3461AS 4-digit 7-segment display (common
cathode) shows the time; hold the button while it isn't ringing to show the
next alarm instead, alternating its day and time (OFF if none). Wiring is in pinout.xlsx; pin numbers and
settings are below.

A few minutes before each alarm a 4-digit code (first digit 2-7, the rest
1-7) is emailed via Resend. To stop the alarm, tap the code on the button:
tap each digit's number, pausing between digits. The display shows the code
as it's tapped, with _ once a pause has ended a digit. The alarm stops on its own after RING_MAX_SECONDS if the
code isn't entered.

Email settings come from .env next to this file (see mailer.py). The
recipient can be changed on the web page; myEmail is only the default.

Modules:
    main.py      settings, pin numbers and startup (this file)
    hardware.py  button, buzzer and display, and what the display shows
    alarm.py     schedule, ringing and the stop code
    mailer.py    email via Resend
    web.py       the settings page
"""
import os
import sys
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

# The other modules read the settings below with `from main import ...`. When
# this file runs as a script it is named __main__, so register it as "main"
# too; otherwise that import would load and run a second copy of this file.
sys.modules.setdefault("main", sys.modules[__name__])

# ---- Settings and pins (BCM numbers; wiring is in pinout.xlsx) ----

HERE = Path(__file__).parent
STATE_FILE = HERE / "alarm.json"
ENV_FILE = HERE / ".env"
PAGE = HERE / "page.html"

PORT = 8080

BUTTON_PIN = 17  # to GND, internal pull-up
BUZZER_PIN = 26
# 7-segment display. Segments a-g and dp are driven high to light; digit pins
# D1-D4 (left to right) are pulled low to select a digit, since the 3461AS is
# common cathode.
SEGMENT_PINS = {"a": 23, "b": 7, "c": 20, "d": 1, "e": 15, "f": 24, "g": 21}
DP_PIN = 12
DIGIT_PINS = [18, 25, 8, 16]

# 12-hour clock (the last decimal point lights for PM) or 24-hour clock
CLOCK_24H = False
# At startup, light each segment a-g in turn on all digits, over this long
STARTUP_SWEEP_SECONDS = 1.0

# Default loudness, 0-100 (changeable on the web page). While ringing, the
# alarm starts at this volume and rises steadily to 100 by RING_MAX_SECONDS.
VOLUME = 30
# The alarm gives up and goes quiet after this long if not stopped
RING_MAX_SECONDS = 15 * 60
# How many minutes before the alarm the code email is sent
EMAIL_LEAD_MINUTES = 3
# The stop code: CODE_LENGTH digits, the first in CODE_FIRST_DIGIT and the
# rest in CODE_OTHER_DIGITS (lowest, highest). The first digit is at least 2,
# so the user's tapping speed is known before the first pause.
CODE_LENGTH = 4
CODE_FIRST_DIGIT = (2, 7)
CODE_OTHER_DIGITS = (1, 7)
# Tapping the code: a pause after a tap ends that digit (the display then
# shows _ for the next one) once it's longer than PAUSE_FACTOR times the
# average time between taps within digits so far, kept between PAUSE_MIN and
# PAUSE_MAX seconds. Until there's a gap to average (the first tap, or a code
# starting with 1), DIGIT_PAUSE is used. Logic: alarm.pause_limit/read_code.
DIGIT_PAUSE = 0.8
PAUSE_FACTOR = 2.0
PAUSE_MIN = 0.4
PAUSE_MAX = 1.5
# Entry ends at the last digit's pause, or this long after the last tap if
# fewer than CODE_LENGTH digits were tapped
ENTRY_END = 3
# While the button is held, the next alarm's day and time alternate this often
NEXT_ALARM_CYCLE_SECONDS = 1.0
# Beeps while entering the code
PRESS_BEEP_HZ = 1760   # each tap
WRONG_BEEP_HZ = 220    # wrong code
# Alarm tone, looped until stopped: (frequency in Hz, seconds). 0 Hz = silence.
ALARM_TONE = [
    (1319, 0.12), (0, 0.04),
    (1568, 0.12), (0, 0.04),
    (2093, 0.20), (0, 0.60),
]
# Short, high beep when the right code is entered
STOP_BEEP_HZ = 2637

DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

# ---- Startup ----
# Imported after the settings, which these modules read from here.
import alarm  # noqa: E402
import hardware  # noqa: E402
from mailer import load_env  # noqa: E402
from web import Handler  # noqa: E402


def main():
    load_env()
    alarm.load_state()
    if not alarm.state.get("email"):
        alarm.state["email"] = os.environ.get("myEmail", "")
    threading.Thread(target=hardware.display_loop, daemon=True).start()
    hardware.tone(2093, 0.15, alarm.state["volume"])  # so you know it started
    threading.Thread(target=alarm.alarm_loop, daemon=True).start()
    server = ThreadingHTTPServer(("", PORT), Handler)
    print(f"Alarm clock on http://0.0.0.0:{PORT}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        hardware.close()


if __name__ == "__main__":
    main()
