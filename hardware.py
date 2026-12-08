"""GPIO devices (button, buzzer, 7-segment display) and what the display
shows."""
import queue
import time
from datetime import datetime

from gpiozero import (Button, LEDCharDisplay, LEDMultiCharDisplay,
                      PWMOutputDevice)

import alarm
from main import (BUTTON_PIN, BUZZER_PIN, CLOCK_24H, DIGIT_PINS, DP_PIN,
                  NEXT_ALARM_CYCLE_SECONDS, SEGMENT_PINS,
                  STARTUP_SWEEP_SECONDS)

SEGMENTS = "abcdefg"

button = Button(BUTTON_PIN, pull_up=True, bounce_time=0.05)
buzzer = PWMOutputDevice(BUZZER_PIN, frequency=1000)

_chars = LEDCharDisplay(*(SEGMENT_PINS[s] for s in SEGMENTS), dp=DP_PIN,
                        active_high=True)
# Shapes the built-in font lacks, as the segments they light. M and W each
# take two digits: M = { }, W = [ ].
EXTRA_GLYPHS = {
    "t": "defg", "u": "cde", "o": "cdeg", "n": "ceg", "h": "cefg", "r": "eg",
    "d": "bcdeg", "i": "c", "_": "d",
    "{": "aef", "}": "abc", "[": "def", "]": "bcd",
}
# Single-segment glyphs for the startup sweep: segment letter -> glyph
SEGMENT_GLYPHS = {s: chr(1 + i) for i, s in enumerate(SEGMENTS)}
for _ch, _segs in [*EXTRA_GLYPHS.items(),
                   *((g, s) for s, g in SEGMENT_GLYPHS.items())]:
    _chars.font[_ch] = tuple(int(s in _segs) for s in SEGMENTS)
led_display = LEDMultiCharDisplay(_chars, *DIGIT_PINS, active_high=False)

presses = queue.Queue()  # monotonic timestamps of button presses
# The code as it's being tapped (4 display characters), or None
code_entry = None
button.when_pressed = lambda: presses.put(time.monotonic())


def tone(freq, seconds, volume):
    """Play `freq` Hz (0 = silence) for `seconds` at `volume` (0-100)."""
    if freq:
        buzzer.frequency = freq
        # 50% duty is the loudest a buzzer gets
        buzzer.value = volume / 200
    time.sleep(seconds)
    buzzer.off()


def drain_presses():
    while True:
        try:
            presses.get_nowait()
        except queue.Empty:
            return


# ---- Display ----

# Next alarm's day, 4 characters each, Monday first
DAY_WORDS = ["{}on", "tuE ", "[]Ed", "thu ", "Fri ", "SAt ", "Sun "]

def display_chars(when):
    """`when` as 4 display characters, e.g. (" ", "7.", "0", "5") for 7:05.
    The decimal point after the hour stands in for a colon."""
    hour = when.hour if CLOCK_24H else (when.hour % 12 or 12)
    text = f"{hour:2d}{when.minute:02d}"
    pm = not CLOCK_24H and when.hour >= 12
    return (text[0], text[1] + ".", text[2], text[3] + ("." if pm else ""))


def sweep():
    """Light each segment a-g in turn on all four digits."""
    step = STARTUP_SWEEP_SECONDS / len(SEGMENT_GLYPHS)
    for glyph in SEGMENT_GLYPHS.values():
        led_display.value = (glyph,) * 4
        time.sleep(step)


def display_loop():
    """Sweep the segments once, then show the current time. While a code is
    being tapped, show it instead; while the button is held (and the alarm
    isn't ringing), alternate the next alarm's day and time."""
    sweep()
    shown = None
    held_since = None
    while True:
        now = datetime.now()
        pressed = button.is_pressed
        if not pressed:
            held_since = None
        elif held_since is None:
            held_since = time.monotonic()
        with alarm.lock:
            if code_entry is not None:
                chars = code_entry
            elif not alarm.ringing and pressed:
                upcoming = alarm.next_alarm(now)
                held = time.monotonic() - held_since
                if upcoming is None:
                    chars = (" ", "O", "F", "F")
                elif int(held / NEXT_ALARM_CYCLE_SECONDS) % 2 == 0:
                    chars = tuple(DAY_WORDS[upcoming.weekday()])
                else:
                    chars = display_chars(upcoming)
            else:
                chars = display_chars(now)
        if chars != shown:
            led_display.value = chars
            shown = chars
        time.sleep(0.05)


def close():
    buzzer.off()
    led_display.close()
