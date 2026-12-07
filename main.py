#!/usr/bin/env python3
"""Pi Zero W alarm clock.

Web page to set a weekly alarm schedule, buzzer on GPIO26, button on GPIO17
(to GND, internal pull-up).

A few minutes before each alarm a 3-digit code (digits 1-5) is emailed via
Resend. To stop the alarm, tap the code on the button: tap a digit's count,
pause, tap the next digit. e.g. 431 -> tap tap tap tap, pause, tap tap tap,
pause, tap. Entry ends 2s after the last tap; the two longest pauses split
the digits. The alarm stops on its own after RING_MAX_SECONDS if the code
isn't entered.

Email settings come from .env next to this file:
    resendEmailKey=...   myEmail=...   EMAIL_FROM=onboarding@resend.dev
The recipient can be changed on the web page; myEmail is only the default.
"""
import html
import json
import os
import queue
import random
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from string import Template
from urllib.parse import parse_qs

from gpiozero import Button, PWMOutputDevice

PORT = 8080
BUTTON_PIN = 17
BUZZER_PIN = 26
STATE_FILE = Path(__file__).with_name("alarm.json")
ENV_FILE = Path(__file__).with_name(".env")

# Default loudness, 0-100 (changeable on the web page). While ringing, the
# alarm starts at this volume and rises steadily to 100 by RING_MAX_SECONDS.
VOLUME = 30
# The alarm gives up and goes quiet after this long if not stopped
RING_MAX_SECONDS = 15 * 60
# How many minutes before the alarm the code email is sent
EMAIL_LEAD_MINUTES = 3
# Code entry ends this many seconds after the last tap. The two longest pauses
# between taps split the taps into the three digits.
ENTRY_END = 2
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

button = Button(BUTTON_PIN, pull_up=True, bounce_time=0.05)
buzzer = PWMOutputDevice(BUZZER_PIN, frequency=1000)

lock = threading.Lock()
state = {
    "enabled": False,
    "volume": VOLUME,
    "email": "",  # code recipient; defaults to myEmail from .env
    "days": [{"time": "07:00", "on": i < 5} for i in range(7)],
}
ringing = False
last_fired = None  # (date, "HH:MM") so we only fire once per minute match
# Code for the upcoming/current alarm: {"key": (date, "HH:MM"), "code": "431",
# "sent": bool}. "sent" is True only once the email went out.
pending = None
presses = queue.Queue()  # monotonic timestamps of button presses
button.when_pressed = lambda: presses.put(time.monotonic())


def load_env():
    try:
        lines = ENV_FILE.read_text().splitlines()
    except OSError:
        return
    for line in lines:
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def send_email(subject, html):
    """Send an email to the address set on the web page (or myEmail from .env)
    via Resend's HTTP API. Raises on failure."""
    key = os.environ.get("resendEmailKey")
    to = state["email"] or os.environ.get("myEmail")
    if not key or not to:
        raise RuntimeError("resendEmailKey not set in .env, or no email address")
    body = json.dumps({
        "from": os.environ.get("EMAIL_FROM", "onboarding@resend.dev"),
        "to": [to],
        "subject": subject,
        "html": html,
    }).encode()
    req = urllib.request.Request(
        "https://api.resend.com/emails", data=body, method="POST",
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "User-Agent": "piAlarmClock/1.0",
        })
    with urllib.request.urlopen(req, timeout=15) as resp:
        resp.read()


def new_code():
    rng = random.SystemRandom()
    return "".join(str(rng.randint(1, 5)) for _ in range(3))


def send_code(entry, alarm_desc):
    """Email entry["code"] (runs in its own thread); mark it sent on success."""
    code = entry["code"]
    taps = " pause ".join(" ".join(["tap"] * int(d)) for d in code)
    try:
        send_email(
            f"Alarm code: {code}",
            f"<p>Your alarm ({alarm_desc}) code is "
            f"<strong style='font-size:2em'>{code}</strong>.</p>"
            f"<p>Tap it on the button: {taps}.</p>")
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


def tone(freq, seconds):
    if freq:
        buzzer.frequency = freq
        # 50% duty is the loudest a buzzer gets
        buzzer.value = state["volume"] / 200
    time.sleep(seconds)
    buzzer.off()


def drain_presses():
    while True:
        try:
            presses.get_nowait()
        except queue.Empty:
            return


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
                buzzer.off()
                return None
            if freq:
                buzzer.frequency = freq
                buzzer.value = ramped_volume(deadline) / 200
            try:
                pressed_at = presses.get(timeout=seconds)
                buzzer.off()
                return pressed_at
            except queue.Empty:
                buzzer.off()


def read_code(first):
    """Read a tapped code; `first` is the time of the first tap. Taps are
    collected until ENTRY_END seconds pass with no tap, then the two longest
    gaps between taps split them into three digits. Returns the digits as a
    string, or None if there were too few taps."""
    taps = [first]
    tone(PRESS_BEEP_HZ, 0.03)
    while True:
        try:
            taps.append(presses.get(timeout=ENTRY_END))
            tone(PRESS_BEEP_HZ, 0.03)
        except queue.Empty:
            break
    if len(taps) < 3:
        return None
    gaps = sorted(range(1, len(taps)), key=lambda i: taps[i] - taps[i - 1])
    cuts = sorted(gaps[-2:])  # tap indexes that start digits 2 and 3
    counts = [cuts[0], cuts[1] - cuts[0], len(taps) - cuts[1]]
    return "".join(str(min(c, 9)) for c in counts)


def ring(key):
    global ringing
    deadline = time.monotonic() + RING_MAX_SECONDS
    with lock:
        if not (pending and pending["key"] == key and pending["sent"]):
            # No code emailed in advance (test alarm, schedule changed, or the
            # email failed): try now.
            prepare_code(key, "now")
        entry = pending
    drain_presses()
    while time.monotonic() < deadline:
        first = play_until_press(deadline)
        if first is None:
            break
        entered = read_code(first)
        with lock:
            # A code that was never emailed can't be known, so never matches
            code = entry["code"] if entry["sent"] else None
        if entered is not None and entered == code:
            tone(STOP_BEEP_HZ, 0.3)
            break
        if entered is not None:
            tone(WRONG_BEEP_HZ, 0.7)
        drain_presses()
    buzzer.off()
    with lock:
        ringing = False


def start_ringing(key=None):
    """Call with lock held."""
    global ringing
    if not ringing:
        ringing = True
        if key is None:
            key = ("test", time.time())
        threading.Thread(target=ring, args=(key,), daemon=True).start()


def alarm_for(when):
    """Call with lock held. The alarm key if an alarm is set for `when`."""
    day = state["days"][when.weekday()]
    hhmm = when.strftime("%H:%M")
    if state["enabled"] and day["on"] and day["time"] == hhmm:
        return (when.date(), hhmm)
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


TEMPLATES = Path(__file__).with_name("templates")


def render(template_file, /, **values):
    """Fill $placeholders in templates/<template_file>. Read on every request, so
    the HTML can be edited without restarting."""
    return Template((TEMPLATES / template_file).read_text()).substitute(values)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        with lock:
            if ringing:
                status = "RINGING - tap the emailed code"
            elif state["enabled"]:
                status = "on"
            else:
                status = "off"
            rows = "".join(
                render("row.html", i=i, name=DAYS[i], time=d["time"],
                       checked="checked" if d["on"] else "")
                for i, d in enumerate(state["days"])
            )
            body = render(
                "page.html",
                now=datetime.now().strftime("%a %H:%M"),
                status=status,
                checked="checked" if state["enabled"] else "",
                rows=rows,
                volume=state["volume"],
                email=html.escape(state["email"], quote=True),
                lead=EMAIL_LEAD_MINUTES,
                entry_end=ENTRY_END,
                max_min=RING_MAX_SECONDS // 60,
            )
        data = body.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        form = parse_qs(self.rfile.read(length).decode())
        days = []
        for i in range(7):
            t = form.get(f"time{i}", [""])[0]
            try:
                datetime.strptime(t, "%H:%M")
            except ValueError:
                self.send_error(400, f"Bad time for {DAYS[i]}")
                return
            days.append({"time": t, "on": f"on{i}" in form})
        try:
            volume = max(0, min(100, int(form.get("volume", [VOLUME])[0])))
        except ValueError:
            self.send_error(400, "Bad volume")
            return
        email = form.get("email", [""])[0].strip()
        if (len(email) > 254 or email.count("@") != 1
                or any(c.isspace() for c in email) or "." not in email.split("@")[1]):
            self.send_error(400, "Bad email address")
            return
        with lock:
            state["enabled"] = "enabled" in form
            state["days"] = days
            state["volume"] = volume
            state["email"] = email
            save_state()
            if "test" in form:
                start_ringing()
        # Post/redirect/get so refreshing doesn't resubmit
        self.send_response(303)
        self.send_header("Location", "/")
        self.end_headers()


def main():
    load_env()
    load_state()
    if not state.get("email"):
        state["email"] = os.environ.get("myEmail", "")
    tone(2093, 0.15)  # short beep so you know it started
    threading.Thread(target=alarm_loop, daemon=True).start()
    server = ThreadingHTTPServer(("", PORT), Handler)
    print(f"Alarm clock on http://0.0.0.0:{PORT}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        buzzer.off()


if __name__ == "__main__":
    main()
