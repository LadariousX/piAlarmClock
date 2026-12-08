"""The settings web page."""
import html
from datetime import datetime
from http.server import BaseHTTPRequestHandler
from string import Template
from urllib.parse import parse_qs

import alarm
from main import DAYS, EMAIL_LEAD_MINUTES, PAGE, RING_MAX_SECONDS, VOLUME


def render(**values):
    """Fill the $placeholders in page.html. Read on every request, so the HTML
    can be edited without restarting."""
    return Template(PAGE.read_text()).substitute(values)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        state = alarm.state
        with alarm.lock:
            if alarm.ringing:
                status = "RINGING - tap the emailed code"
            elif state["enabled"]:
                status = "on"
            else:
                status = "off"
            days = {}
            for i, d in enumerate(state["days"]):
                days[f"time{i}"] = d["time"]
                days[f"on{i}"] = "checked" if d["on"] else ""
            body = render(
                **days,
                now=datetime.now().strftime("%a %H:%M"),
                status=status,
                checked="checked" if state["enabled"] else "",
                volume=state["volume"],
                email=html.escape(state["email"], quote=True),
                lead=EMAIL_LEAD_MINUTES,
                max_min=RING_MAX_SECONDS // 60,
                test_code=alarm.test_code() or "",
            )
        self.send_html(body)

    def send_html(self, body):
        data = body.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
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
        with alarm.lock:
            alarm.state["enabled"] = "enabled" in form
            alarm.state["days"] = days
            alarm.state["volume"] = volume
            alarm.state["email"] = email
            alarm.save_state()
            if "test" in form:
                alarm.start_ringing()
        # Post/redirect/get so refreshing doesn't resubmit
        self.send_response(303)
        self.send_header("Location", "/")
        self.end_headers()
