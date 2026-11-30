#!/usr/bin/env python3
"""NYSE-calendar-aware safety monitor. Never places orders."""

import fcntl
import json
import os
import subprocess
import sys
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import exchange_calendars as xcals

BASE = Path(__file__).resolve().parent
STATE_DIR = BASE / "qqqm_state"
STAMP = STATE_DIR / "step84_last_success.json"
LOCK = STATE_DIR / "step84.lock"
MONITOR = BASE / "qqqm_step83_safety_monitor.py"
NY = ZoneInfo("America/New_York")


def main():
    STATE_DIR.mkdir(parents=True, exist_ok=True)

    now = datetime.now(NY)
    day = now.date().isoformat()

    print("STEP85 | NYSE CALENDAR SAFETY SCHEDULER")
    print("NY TIME:", now.isoformat())

    cal = xcals.get_calendar("XNYS")

    if not cal.is_session(day):
        print("NYSE SESSION: CLOSED")
        print("RESULT: SKIP NON-TRADING DAY")
        print("ORDER: BLOCKED")
        return

    close_ny = cal.session_close(day).to_pydatetime().astimezone(NY)
    open_ny = cal.session_open(day).to_pydatetime().astimezone(NY)

    print("NYSE SESSION: OPEN DAY")
    print("MARKET OPEN NY:", open_ny.isoformat())
    print("MARKET CLOSE NY:", close_ny.isoformat())

    # Do not run within the final 10 minutes before market close.
    start = open_ny + timedelta(minutes=5)
    end = close_ny - timedelta(minutes=10)

    if not (start <= now <= end):
        print("RESULT: SKIP OUTSIDE CHECK WINDOW")
        print("ORDER: BLOCKED")
        return

    with LOCK.open("a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("RESULT: SKIP ALREADY RUNNING")
            print("ORDER: BLOCKED")
            return

        if STAMP.exists():
            saved = json.loads(STAMP.read_text(encoding="utf-8"))
            if saved.get("date_ny") == day:
                print("RESULT: SKIP ALREADY CHECKED TODAY")
                print("ORDER: BLOCKED")
                return

        if not MONITOR.is_file():
            raise RuntimeError("STEP83 monitor missing")

        result = subprocess.run(
            [sys.executable, str(MONITOR)],
            cwd=BASE,
            capture_output=True,
            text=True,
            timeout=240,
            check=False
        )

        print(result.stdout)

        if result.returncode != 0:
            print("RESULT: MONITOR FAILED")
            if result.stderr:
                print(result.stderr[-500:])
            raise SystemExit(1)

        if not (
            "SAFETY STATUS: " in result.stdout
            and "ORDER: BLOCKED" in result.stdout
            and "LIVE ORDER APPROVAL: NOT GRANTED" in result.stdout
        ):
            raise RuntimeError("Safety monitor output incomplete")

        tmp = STAMP.with_suffix(".tmp")
        tmp.write_text(
            json.dumps({
                "date_ny": day,
                "checked_at_ny": now.isoformat(),
                "result": "CHECK_COMPLETED_NOT_TRADE_APPROVED"
            }),
            encoding="utf-8"
        )
        os.replace(tmp, STAMP)

        # Store one durable completion record per NYSE trading day.
        history_dir = STATE_DIR / "daily_checks"
        history_dir.mkdir(parents=True, exist_ok=True)
        history_file = history_dir / f"{day}.json"

        record = {
            "date_ny": day,
            "checked_at_ny": datetime.now(NY).isoformat(),
            "symbol": "QQQM",
            "result": "CHECK_COMPLETED_NOT_TRADE_APPROVED",
            "live_order_approved": False,
            "execution": "BLOCKED"
        }

        history_tmp = history_dir / f"{day}.tmp"
        history_tmp.write_text(
            json.dumps(record, ensure_ascii=False, indent=2),
            encoding="utf-8"
        )
        os.replace(history_tmp, history_file)

        print("DAILY HISTORY:", history_file)
        print("RESULT: DAILY SAFETY CHECK RECORDED")
        print("ORDER: BLOCKED")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("STEP85 BLOCKED:", type(exc).__name__, str(exc))
        print("ORDER: BLOCKED")
        raise SystemExit(1)
