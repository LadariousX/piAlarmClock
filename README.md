# piAlarmClock

A weekly alarm clock for a Raspberry Pi Zero W, set from a web page.

- **Buzzer** on GPIO26, **button** on GPIO17 (to GND).
- **Web page** on port 8080: set a time for each day, the starting volume and the email address for the stop code.
- **Stop code:** a few minutes before each alarm, a 3-digit code (digits 1–5) is emailed via [Resend](https://resend.com). To stop the alarm, tap each digit on the button, pausing between digits (431 = tap ×4, pause, tap ×3, pause, tap ×1).
- **Volume** rises from the set level to 100% over the ringing time. The alarm stops on its own after 15 minutes (`RING_MAX_SECONDS` in `main.py`).

## Setup

```sh
git clone https://github.com/LadariousX/piAlarmClock.git
cd piAlarmClock
```

Create `.env` next to `main.py` (it is not committed):

```
resendEmailKey=re_...
myEmail=you@example.com
EMAIL_FROM=onboarding@resend.dev
```

## Running

`start.sh` pulls the latest code from GitHub and then starts `main.py`, so pushing to `main` and rebooting updates the Pi. To start it at boot, add this to `crontab -e`:

```
@reboot /home/<user>/piAlarmClock/start.sh >> /home/<user>/piAlarmClock/cron.log 2>&1
```

Requires Python 3 and `gpiozero` (preinstalled on Raspberry Pi OS).
