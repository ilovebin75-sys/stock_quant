"""V268: static Kiwoom fill API schema discovery. No network."""

import json
import re
from pathlib import Path

ROOT = (
    Path.home()
    / ".local/share/uv/tools/kwcli"
)

TARGETS = ("ust21150", "ust21510")

EXTENSIONS = {
    ".py", ".json", ".yaml", ".yml",
    ".txt", ".md", ".toml",
}

FIELD_PATTERN = re.compile(
    r"\b(?:cntr_no|cntr_qty|cntr_uv|ord_no|"
    r"orig_ord_no|ord_dt|ord_time|"
    r"cntr_dt|cntr_tm|cntr_time)\b"
)

MAX_FILE_BYTES = 2_000_000
MAX_MATCHES = 40


def audit():
    results = {api: [] for api in TARGETS}
    scanned = 0

    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue

        if path.suffix.lower() not in EXTENSIONS:
            continue

        try:
            if path.stat().st_size > MAX_FILE_BYTES:
                continue

            content = path.read_text(
                encoding="utf-8",
                errors="replace",
            )
        except OSError:
            continue

        scanned += 1
        lines = content.splitlines()

        for index, line in enumerate(lines):
            for api in TARGETS:
                if api not in line:
                    continue

                if len(results[api]) >= MAX_MATCHES:
                    continue

                start = max(0, index - 12)
                end = min(len(lines), index + 35)
                nearby = "\n".join(lines[start:end])

                results[api].append({
                    "file": str(path.relative_to(ROOT)),
                    "line": index + 1,
                    "field_candidates": sorted(
                        set(FIELD_PATTERN.findall(nearby))
                    ),
                    "nearby_api_references": [
                        target
                        for target in TARGETS
                        if target in nearby
                    ],
                })

    print(json.dumps({
        "status": "V268_STATIC_SCHEMA_AUDIT_COMPLETE",
        "files_scanned": scanned,
        "results": results,
        "actual_response_verified": False,
        "execution_id_uniqueness_verified": False,
        "broker_api_requests": 0,
        "broker_orders_sent": 0,
        "real_strategy_db_modified": False,
        "live_orders_enabled": False,
        "safe_to_enable_live_orders": False,
    }, indent=2, ensure_ascii=False))

    print("V268_AUDIT_COMPLETE")


if __name__ == "__main__":
    audit()
