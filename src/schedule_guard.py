"""Daylight-saving guard for the scheduled workflow.

GitHub Actions cron runs in UTC only. Sydney is UTC+11 in summer (AEDT) and
UTC+10 in winter (AEST), so the workflow has TWO cron entries one hour apart.
This script receives the cron expression that fired (``github.event.schedule``)
and works out what local time that slot corresponds to *today*. Only the slot
that equals ``schedule.run_local_time`` (e.g. 06:30 Sydney) proceeds; the other
exits quietly. Because it uses the intended cron time rather than the actual
start time, GitHub's frequent start delays don't break it.

Usage (in the workflow):
    python -m src.schedule_guard --cron "30 19 * * *"   # prints run=true|false
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo


def intended_fire_time(cron: str, now_utc: datetime) -> datetime:
    """Most recent UTC datetime (<= now) matching a daily 'M H * * *' cron."""
    fields = cron.split()
    if len(fields) != 5 or not fields[0].isdigit() or not fields[1].isdigit():
        raise ValueError(f"Only simple daily crons like '30 19 * * *' are supported, got {cron!r}")
    minute, hour = int(fields[0]), int(fields[1])
    candidate = now_utc.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if candidate > now_utc:
        candidate -= timedelta(days=1)
    return candidate


def should_run(cron: str, now_utc: datetime, tz_name: str, run_local_time: str) -> tuple[bool, str]:
    fired = intended_fire_time(cron, now_utc)
    local = fired.astimezone(ZoneInfo(tz_name))
    target = time.fromisoformat(run_local_time)
    ok = (local.hour, local.minute) == (target.hour, target.minute)
    reason = (f"cron '{cron}' = {fired:%Y-%m-%d %H:%M} UTC = {local:%Y-%m-%d %H:%M %Z} local; "
              f"target {run_local_time} -> {'RUN' if ok else 'SKIP'}")
    return ok, reason


def main(argv: list[str] | None = None) -> int:
    from .config import load_settings

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cron", required=True)
    args = parser.parse_args(argv)
    settings = load_settings()
    ok, reason = should_run(args.cron, datetime.now(timezone.utc),
                            settings.get("schedule.timezone", "Australia/Sydney"),
                            settings.get("schedule.run_local_time", "06:30"))
    print(reason, file=sys.stderr)
    line = f"run={'true' if ok else 'false'}"
    output = os.environ.get("GITHUB_OUTPUT")
    if output:
        with open(output, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
