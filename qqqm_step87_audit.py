#!/usr/bin/env python3
"""STEP87: Read-only audit of scheduled QQQM safety checks."""

import json
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import exchange_calendars as xcals

BASE = Path(__file__).resolve().parent
STATE = BASE / "qqqm_state"
STAMP = STATE / "step84_last_success.json"
LOG = STATE / "safety_monitor.jsonl"
NY = ZoneInfo("America/New_York")
START_DATE = "2026-11-09"


def main():
    now = datetime.now(NY)
    cal = xcals.get_calendar("XNYS")

    print("STEP87 | QQQM DAILY SAFETY AUDIT")
    print("NY TIME:", now.isoformat())
    print("AUDIT START:", START_DATE)

    # The scheduler's completion stamp is the primary evidence.
    # safety_monitor.jsonl alone does not prove a scheduled run.
    completed = set()

    if STAMP.exists():
        try:
            data = json.loads(STAMP.read_text(encoding="utf-8"))
            if data.get("result") == "CHECK_COMPLETED_NOT_TRADE_APPROVED":
                completed.add(data["date_ny"])
        except (ValueError, KeyError, TypeError):
            print("WARNING: INVALID COMPLETION STAMP")

    monitor_days = set()

    if LOG.exists():
        for line in LOG.read_text(encoding="utf-8").splitlines():
            try:
                data = json.loads(line)
                if data.get("symbol") == "QQQM":
                    monitor_days.add(
                        datetime.fromisoformat(
                            data["time_ny"]
                        ).astimezone(NY).date().isoformat()
                    )
            except (ValueError, KeyError, TypeError):
                continue

    start = datetime.fromisoformat(START_DATE).date()
    end = now.date()

    if end < start:
        print("RESULT: NOT DUE")
        print("NEXT AUDIT START:", START_DATE)
        print("ORDER: BLOCKED")
        return

    sessions = cal.sessions_in_range(
        START_DATE, end.isoformat()
    )

    missing = 0
    passed = 0
    pending = 0

    for session in sessions[-10:]:
        day = session.strftime("%Y-%m-%d")

        close_ny = (
            cal.session_close(session)
            .to_pydatetime()
            .astimezone(NY)
        )

        deadline = close_ny + timedelta(minutes=30)

        if day in completed:
            status = "PASS"
            passed += 1
        elif now < deadline:
            status = "NOT_DUE"
            pending += 1
        else:
            status = "MISSING"
            missing += 1

        note = ""
        if status == "MISSING" and day in monitor_days:
            note = " (MONITOR LOG EXISTS; SCHEDULER COMPLETION UNVERIFIED)"

        print(day, status + note)

    print("PASSED:", passed)
    print("MISSING:", missing)
    print("NOT_DUE:", pending)
    print("NOTE: COMPLETION STAMP RETAINS ONLY THE LATEST DAY")
    print("NOTE: OLDER DAYS MAY BE UNVERIFIABLE, NOT DEFINITIVELY MISSED")
    print("LIVE ORDER APPROVAL: NOT GRANTED")
    print("ORDER: BLOCKED")
    print("ZERO BROKER ORDER CALLS | ZERO LEDGER WRITES")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("AUDIT ERROR:", type(exc).__name__, str(exc))
        print("ORDER: BLOCKED")
        raise SystemExit(1)
