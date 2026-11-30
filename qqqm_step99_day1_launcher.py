#!/usr/bin/env python3
"""QQQM DAY1 launcher. Does not submit brokerage orders."""

import argparse
import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
PYTHON = sys.executable

def run(args):
    result = subprocess.run(
        [PYTHON, str(BASE / "qqqm_step60_day1_guard.py"), *args],
        cwd=BASE,
        check=False
    )
    return result.returncode

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "action",
        choices=["check", "start"]
    )
    parser.add_argument(
        "--confirm-start",
        action="store_true"
    )
    args = parser.parse_args()

    print("STEP99 | QQQM DAY1 LAUNCHER", flush=True)
    print("BROKER ORDERS: DISABLED", flush=True)

    if args.action == "check":
        code = run(["check"])
    else:
        if not args.confirm_start:
            parser.error("start requires --confirm-start")

        code = run(["start", "--confirm-start"])

    if code != 0:
        print("RESULT: BLOCKED")
        sys.exit(code)

    print("RESULT: DAY1 CHECK/START COMPLETED")
    print("LIVE ORDERS: BLOCKED")

if __name__ == "__main__":
    main()
