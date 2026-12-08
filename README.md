# piAlarmClock

A weekly alarm clock for a Raspberry Pi Zero W, set from a web page.

- **Buzzer** on GPIO26, **button** on GPIO17 (to GND). Full wiring is in `pinout.xlsx`, pin numbers and settings in `main.py`.
- **Display:** a 3461AS 4-digit 7-segment display (common cathode) sweeps each segment across all digits at startup, then shows the time, with a decimal point as the colon and the last decimal point lit for PM. Hold the button (when the alarm isn't ringing) to show the next alarm instead, alternating its day and time, or `OFF` if none is set. Set `CLOCK_24H = True` in `main.py` for a 24-hour clock.
- **Web page** on port 8080: set a time for each day, the starting volume and the email address for the stop code. **Save & test alarm** rings right away and shows that test's code in a popup.
- **Stop code:** a few minutes before each alarm, a 4-digit code (first digit 2–7, the rest 1–7) is emailed via [Resend](https://resend.com). To stop the alarm, tap the code on the button: tap each digit's number, pausing between digits. The display shows the code as you tap, with `_` once a pause has ended a digit.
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

Write code here, then copy it to the Pi with rsync and restart `main.py`. The Pi's crontab starts it at boot:

```
@reboot sleep 10 && cd /home/<user>/piAlarmClock && /home/<user>/piAlarmClock/.venv/bin/python main.py > /home/<user>/piAlarmClock/cron.log 2>&1
```

Requires Python 3 and `gpiozero` (preinstalled on Raspberry Pi OS).
