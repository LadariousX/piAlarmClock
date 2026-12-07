#!/usr/bin/env bash
# Pull the latest code from GitHub, then run the alarm clock.
# Use this instead of running main.py directly, e.g. from cron:
#   @reboot /home/layden/piAlarmClock/start.sh >> /home/layden/piAlarmClock/cron.log 2>&1
set -u
cd "$(dirname "$0")"

# At boot the network may not be up yet: retry for up to ~60s. If the pull
# still fails (offline, conflicts), run whatever code is already here so the
# alarm keeps working.
for attempt in 1 2 3 4 5 6; do
    if git pull --ff-only; then
        break
    fi
    echo "git pull failed (attempt $attempt), retrying in 10s" >&2
    sleep 10
done

if [ -x .venv/bin/python ]; then
    PY=.venv/bin/python
else
    PY=python3
fi
exec "$PY" main.py
