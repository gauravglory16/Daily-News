from datetime import datetime, timezone

from src.schedule_guard import intended_fire_time, should_run

TZ = "Australia/Sydney"


def utc(*a):
    return datetime(*a, tzinfo=timezone.utc)


def test_summer_aedt_runs_early_slot_only():
    # 15 Jan: Sydney is UTC+11 -> 19:30 UTC is 06:30 local
    assert should_run("30 19 * * *", utc(2027, 1, 14, 19, 41), TZ, "06:30")[0] is True
    assert should_run("30 20 * * *", utc(2027, 1, 14, 20, 35), TZ, "06:30")[0] is False


def test_winter_aest_runs_late_slot_only():
    # July: Sydney is UTC+10 -> 20:30 UTC is 06:30 local
    assert should_run("30 19 * * *", utc(2026, 7, 1, 19, 31), TZ, "06:30")[0] is False
    assert should_run("30 20 * * *", utc(2026, 7, 1, 20, 31), TZ, "06:30")[0] is True


def test_delayed_start_still_uses_intended_time():
    # GitHub started the summer job 2 hours late - still the 06:30 slot
    assert should_run("30 19 * * *", utc(2027, 1, 14, 21, 45), TZ, "06:30")[0] is True


def test_dst_transition_days():
    # DST starts Sun 4 Oct 2026 at 2am local; ends Sun 5 Apr 2026 at 3am local.
    assert should_run("30 19 * * *", utc(2026, 10, 3, 19, 30), TZ, "06:30")[0] is True   # 06:30 AEDT on 4 Oct
    assert should_run("30 20 * * *", utc(2026, 10, 3, 20, 30), TZ, "06:30")[0] is False
    assert should_run("30 20 * * *", utc(2026, 4, 4, 20, 30), TZ, "06:30")[0] is True    # 06:30 AEST on 5 Apr
    assert should_run("30 19 * * *", utc(2026, 4, 4, 19, 30), TZ, "06:30")[0] is False


def test_exactly_one_slot_runs_every_day_of_year():
    from datetime import timedelta
    day = utc(2026, 1, 1, 21, 0)
    for _ in range(366):
        runs = [should_run(c, day, TZ, "06:30")[0] for c in ("30 19 * * *", "30 20 * * *")]
        assert sum(runs) == 1, day
        day += timedelta(days=1)


def test_intended_fire_time_previous_day():
    assert intended_fire_time("30 20 * * *", utc(2026, 7, 2, 1, 0)) == utc(2026, 7, 1, 20, 30)


def test_workflow_crons_match_configured_local_time():
    """Exactly one of the workflow's two crons must run each day at the configured local time."""
    import re
    from datetime import timedelta
    from pathlib import Path

    from src.config import load_settings

    root = Path(__file__).resolve().parent.parent
    crons = re.findall(r'cron:\s*"([^"]+)"', (root / ".github/workflows/daily_news.yml").read_text())
    target = load_settings().get("schedule.run_local_time")
    assert len(crons) == 2
    day = utc(2026, 1, 1, 22, 0)
    for _ in range(366):
        assert sum(should_run(c, day, TZ, target)[0] for c in crons) == 1, day
        day += timedelta(days=1)
