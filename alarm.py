"""Alarm schedule, ringing and the emailed stop code."""
import json
import queue
import random
import threading
import time
import urllib.error
from datetime import datetime, timedelta

import hardware
from main import (ALARM_TONE, CODE_FIRST_DIGIT, CODE_LENGTH,
                  CODE_OTHER_DIGITS, DAYS, DIGIT_PAUSE, EMAIL_LEAD_MINUTES,
                  ENTRY_END, PAUSE_FACTOR, PAUSE_MAX, PAUSE_MIN,
                  PRESS_BEEP_HZ, RING_MAX_SECONDS, STATE_FILE, STOP_BEEP_HZ,
                  VOLUME, WRONG_BEEP_HZ)
from mailer import send_email

lock = threading.Lock()
state = {
    "enabled": False,
    "volume": VOLUME,
    "email": "",  # code recipient; defaults to myEmail from .env
    "days": [{"time": "07:00", "on": i < 5} for i in range(7)],
}
ringing = False
last_fired = None  # (date, "HH:MM") so we only fire once per minute match
# Code for the upcoming/current alarm: {"key": (date, "HH:MM"), "code": "4213",
# "sent": bool}. "sent" is True once the code is known to the user: its email
# went out, or (test alarms only) it was shown on the web page. Only a known
# code stops the alarm.
pending = None


def load_state():
    try:
        saved = json.loads(STATE_FILE.read_text())
    except (OSError, ValueError):
        return
    # Ignore files from the old single-alarm format
    if isinstance(saved.get("days"), list) and len(saved["days"]) == 7:
        state.update(saved)


def save_state():
    STATE_FILE.write_text(json.dumps(state))


def new_code():
    rng = random.SystemRandom()
    ranges = [CODE_FIRST_DIGIT] + [CODE_OTHER_DIGITS] * (CODE_LENGTH - 1)
    return "".join(str(rng.randint(low, high)) for low, high in ranges)


def send_code(entry, alarm_desc):
    """Email entry["code"] (runs in its own thread); mark it sent on success."""
    code = entry["code"]
    with lock:
        to = state["email"]
    try:
        send_email(
            to,
            f"Alarm code: {code}",
            f"<p>Your alarm ({alarm_desc}) code is "
            f"<strong style='font-size:2em'>{code}</strong>.</p>")
    except (OSError, RuntimeError, urllib.error.URLError) as e:
        print(f"Code email failed: {e}", flush=True)
        return
    print(f"Code email sent for {alarm_desc}", flush=True)
    with lock:
        entry["sent"] = True


def prepare_code(key, alarm_desc):
    """Call with lock held. Make a code for alarm `key` and email it."""
    global pending
    pending = {"key": key, "code": new_code(), "sent": False}
    threading.Thread(target=send_code, args=(pending, alarm_desc),
                     daemon=True).start()


def ramped_volume(deadline):
    """Volume (0-100) for now: rises linearly from the set volume at the
    start of ringing to 100 at `deadline`."""
    start = state["volume"]
    elapsed = RING_MAX_SECONDS - (deadline - time.monotonic())
    frac = max(0.0, min(1.0, elapsed / RING_MAX_SECONDS))
    return start + (100 - start) * frac


def play_until_press(deadline):
    """Loop the alarm tone until the button is pressed (returns the press time)
    or the deadline passes (returns None). Gets louder as `deadline` nears."""
    while True:
        for freq, seconds in ALARM_TONE:
            if time.monotonic() >= deadline:
                hardware.buzzer.off()
                return None
            if freq:
                hardware.buzzer.frequency = freq
                hardware.buzzer.value = ramped_volume(deadline) / 200
            try:
                pressed_at = hardware.presses.get(timeout=seconds)
                hardware.buzzer.off()
                return pressed_at
            except queue.Empty:
                hardware.buzzer.off()


def pause_limit(gaps):
    """How long a pause after a tap must be to end a digit, given `gaps`, the
    times between taps within digits so far: PAUSE_FACTOR times their
    average, kept between PAUSE_MIN and PAUSE_MAX; DIGIT_PAUSE if no gaps."""
    if not gaps:
        return DIGIT_PAUSE
    average = sum(gaps) / len(gaps)
    return min(PAUSE_MAX, max(PAUSE_MIN, average * PAUSE_FACTOR))


def read_code(first):
    """Read a tapped code; `first` is the time of the first tap. Each tap adds
    one to the current digit. After each tap the pause needed to end a digit
    is recomputed from the user's own tapping speed (see pause_limit); once a
    pause is longer than that, the digit ends. Entry ends at the last digit's
    pause, or ENTRY_END after the last tap. The code is shown on the display
    as it's tapped. Returns the digits as a string (fewer than CODE_LENGTH if
    entry stopped early), or None for fewer than 3 taps, which are taken as
    accidental."""
    taps = [first]  # time of every tap
    gaps = []       # times between taps within the same digit
    digits = [1]

    def show(cursor=False):
        cells = [str(min(d, 9)) for d in digits] + (["_"] if cursor else [])
        hardware.code_entry = tuple(cells + [" "] * (4 - len(cells)))
        if not cursor:
            hardware.tone(PRESS_BEEP_HZ, 0.03, state["volume"])

    def next_tap(within):
        """Time of the next tap if it comes within `within` of the last."""
        try:
            return hardware.presses.get(
                timeout=max(0.0, taps[-1] + within - time.monotonic()))
        except queue.Empty:
            return None

    show()
    while True:
        tap = next_tap(pause_limit(gaps))
        if tap is not None:  # same digit
            gaps.append(tap - taps[-1])
            taps.append(tap)
            digits[-1] += 1
            show()
            continue
        if len(digits) == CODE_LENGTH:
            break
        show(cursor=True)
        tap = next_tap(ENTRY_END)
        if tap is None:
            break
        taps.append(tap)  # the pause before it isn't a within-digit gap
        digits.append(1)
        show()
    if len(taps) < 3:
        return None
    return "".join(str(min(d, 9)) for d in digits)


def ring(key):
    global ringing
    deadline = time.monotonic() + RING_MAX_SECONDS
    with lock:
        if not (pending and pending["key"] == key and pending["sent"]):
            # No code emailed in advance (test alarm, schedule changed, or the
            # email failed): try now.
            prepare_code(key, "now")
        entry = pending
    hardware.drain_presses()
    while time.monotonic() < deadline:
        first = play_until_press(deadline)
        if first is None:
            break
        entered = read_code(first)
        with lock:
            # A code that was never emailed can't be known, so never matches
            code = entry["code"] if entry["sent"] else None
        correct = entered is not None and entered == code
        if correct:
            hardware.tone(STOP_BEEP_HZ, 0.3, state["volume"])
        elif entered is not None:
            hardware.tone(WRONG_BEEP_HZ, 0.7, state["volume"])
        hardware.code_entry = None
        if correct:
            break
        hardware.drain_presses()
    hardware.buzzer.off()
    with lock:
        ringing = False


def start_ringing(key=None):
    """Call with lock held. With no key, starts a test alarm, whose code is
    shown on the web page (see test_code) as well as emailed."""
    global ringing
    if not ringing:
        ringing = True
        if key is None:
            key = ("test", time.time())
            prepare_code(key, "test")
            pending["sent"] = True
        threading.Thread(target=ring, args=(key,), daemon=True).start()


def test_code():
    """Call with lock held. The code of the ringing test alarm, or None."""
    if ringing and pending and pending["key"][0] == "test":
        return pending["code"]
    return None


def alarm_for(when):
    """Call with lock held. The alarm key if an alarm is set for `when`."""
    day = state["days"][when.weekday()]
    hhmm = when.strftime("%H:%M")
    if state["enabled"] and day["on"] and day["time"] == hhmm:
        return (when.date(), hhmm)
    return None


def next_alarm(now):
    """Call with lock held. The datetime of the next alarm after `now`, or
    None if no alarm is set."""
    if not state["enabled"]:
        return None
    for offset in range(8):
        date = (now + timedelta(days=offset)).date()
        day = state["days"][date.weekday()]
        if day["on"]:
            when = datetime.combine(
                date, datetime.strptime(day["time"], "%H:%M").time())
            if when > now:
                return when
    return None


def alarm_loop():
    global last_fired
    while True:
        now = datetime.now()
        with lock:
            soon = alarm_for(now + timedelta(minutes=EMAIL_LEAD_MINUTES))
            if soon and not (pending and pending["key"] == soon):
                prepare_code(soon, f"{DAYS[soon[0].weekday()]} {soon[1]}")
            key = alarm_for(now)
            if key and not ringing and last_fired != key:
                last_fired = key
                start_ringing(key)
        time.sleep(1)
