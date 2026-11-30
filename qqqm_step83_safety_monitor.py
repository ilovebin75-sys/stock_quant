#!/usr/bin/env python3
"""STEP83: Run STEP82 and record safety status. No orders."""

import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

BASE = Path(__file__).resolve().parent
CHECK = BASE / "qqqm_step82_buying_power_gate.py"
LOG = BASE / "qqqm_state" / "safety_monitor.jsonl"

def main():
    print("STEP83 | QQQM SAFETY MONITOR")

    if not CHECK.is_file():
        raise RuntimeError("STEP82 program missing")

    now = datetime.now(ZoneInfo("America/New_York"))

    try:
        result = subprocess.run(
            [sys.executable, str(CHECK)],
            cwd=BASE,
            capture_output=True,
            text=True,
            timeout=180,
            check=False
        )
        output = result.stdout
        error = result.stderr

        # Fail closed: never interpret an incomplete check as success.
        valid = (
            result.returncode == 0
            and "STEP82 | QQQM BUYING POWER GATE | READ ONLY" in output
            and "LIVE ORDER APPROVAL: NOT GRANTED" in output
            and "ORDER: BLOCKED" in output
            and "ZERO ORDER CALLS | ZERO LEDGER WRITES" in output
        )

        if not valid:
            status = "CHECK_FAILED"
        elif "BUYING POWER GATE: BLOCKED" in output:
            status = "BLOCKED"
        elif "BUYING POWER GATE: CHECKS PASSED" in output:
            status = "CHECKS_PASSED_NOT_APPROVED"
        else:
            status = "CHECK_FAILED"

        reasons = [
            line.split("REASON:", 1)[1].strip()
            for line in output.splitlines()
            if line.startswith("REASON:")
        ]

    except Exception as exc:
        output = ""
        error = f"{type(exc).__name__}: {exc}"
        status = "CHECK_FAILED"
        reasons = ["CHECK EXECUTION FAILED"]

    record = {
        "time_ny": now.isoformat(),
        "symbol": "QQQM",
        "status": status,
        "reasons": reasons,
        "live_order_approved": False,
        "execution": "BLOCKED"
    }

    LOG.parent.mkdir(parents=True, exist_ok=True)

    # Append-only monitoring history; not the trading ledger.
    with LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")

    print("CHECK TIME NY:", record["time_ny"])
    print("SAFETY STATUS:", status)

    for reason in reasons:
        print("REASON:", reason)

    if error.strip():
        print("CHECK ERROR:", error.strip()[-300:])

    print("LOG:", LOG.relative_to(BASE))
    print("LIVE ORDER APPROVAL: NOT GRANTED")
    print("ORDER: BLOCKED")
    print("NO BROKER ORDER CALLS BY THIS MONITOR")
    print("TRADING LEDGER: UNCHANGED")

    if status == "CHECK_FAILED":
        raise SystemExit(1)

if __name__ == "__main__":
    main()
