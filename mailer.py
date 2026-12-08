"""Email via Resend. Settings come from .env next to this file:
    resendEmailKey=...   myEmail=...   EMAIL_FROM=onboarding@resend.dev
"""
import json
import os
import urllib.request

from main import ENV_FILE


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


def send_email(to, subject, html):
    """Send an email to `to` (or myEmail from .env if empty) via Resend's HTTP
    API. Raises on failure."""
    key = os.environ.get("resendEmailKey")
    to = to or os.environ.get("myEmail")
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
