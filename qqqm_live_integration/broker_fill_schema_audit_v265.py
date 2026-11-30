"""V265: read-only local Kiwoom fill schema audit.

No broker requests, no order submission, no DB modifications.
"""

import json
import re
from pathlib import Path

ROOTS = [
    Path.home() / "stock_quant",
    Path.home() / ".local/share/uv/tools/kwcli/lib",
]

API_IDS = ("ust21150", "ust21510")

FIELD_HINTS = (
    "cntr", "exec", "fill", "ord_no",
    "ord_tm", "trde_tm", "stk_cd",
    "slby", "qty", "uv",
)

MAX_FILES = 20000
MAX_MATCHES_PER_API = 12


def safe_excerpt(line):
    """Return only schema-like identifiers, never raw values."""
    candidates = re.findall(
        r'["\']([A-Za-z][A-Za-z0-9_]{2,50})["\']',
        line,
    )

    return sorted({
        value
        for value in candidates
        if any(hint in value.lower() for hint in FIELD_HINTS)
    })[:35]


def audit():
    results = {api: [] for api in API_IDS}
    inspected = 0

    for root in ROOTS:
        if not root.exists():
            continue

        for path in root.rglob("*.py"):
            inspected += 1

            if inspected > MAX_FILES:
                break

            # Ignore this script and generated audit outputs.
            if path.name == "broker_fill_schema_audit_v265.py":
                continue

            try:
                if path.stat().st_size > 300_000:
                    continue

                lines = path.read_text(
                    encoding="utf-8",
                    errors="replace",
                ).splitlines()
            except (OSError, UnicodeError):
                continue

            for line_number, line in enumerate(lines, 1):
                for api in API_IDS:
                    if api not in line:
                        continue

                    if len(results[api]) >= MAX_MATCHES_PER_API:
                        continue

                    results[api].append({
                        "file": path.name,
                        "line": line_number,
                        "schema_keys_on_line": safe_excerpt(line),
                    })

        if inspected > MAX_FILES:
            break

    output = {
        "status": "V265_LOCAL_SCHEMA_AUDIT_COMPLETE",
        "files_inspected": inspected,
        "api_references": results,
        "actual_execution_id_verified": False,
        "actual_execution_time_verified": False,
        "broker_api_requests": 0,
        "broker_orders_sent": 0,
        "real_strategy_db_modified": False,
        "live_orders_enabled": False,
        "safe_to_enable_live_orders": False,
    }

    print(json.dumps(
        output,
        indent=2,
        ensure_ascii=False,
    ))
    print("V265_AUDIT_COMPLETE")


if __name__ == "__main__":
    audit()
