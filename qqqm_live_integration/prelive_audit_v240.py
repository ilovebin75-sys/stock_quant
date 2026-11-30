from pathlib import Path
import json
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
PROJECT = ROOT.parent

modules = [
    "strategy_rules_v150.py",
    "buy_scheduler_v151.py",
    "order_journal_v144.py",
    "safe_order_adapter_v238.py",
    "live_gate_v188.py",
    "order_protocol_v172.py",
    "ack_reconcile_v180.py",
    "cross_api_reconcile_v192.py",
    "cash_provenance_v156.py",
    "session_gate_v189.py",
    "loc_preflight_v186.py",
]

tests = [
    "test_strategy_rules_v150.py",
    "test_buy_scheduler_v151.py",
    "test_order_protocol_v172.py",
    "test_ack_reconcile_v180.py",
    "test_live_gate_v188.py",
    "test_single_send_v224.py",
    "test_concurrent_send_v225.py",
    "test_safe_integration_v239.py",
]

print("=== V240 PRELIVE AUDIT ===", flush=True)

missing_modules = [
    name for name in modules
    if not (ROOT / name).is_file()
]

results = {}
for name in tests:
    path = ROOT / name
    if not path.is_file():
        results[name] = "MISSING"
        continue

    result = subprocess.run(
        [sys.executable, str(path)],
        cwd=str(PROJECT),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    results[name] = (
        "PASS" if result.returncode == 0
        else "FAIL"
    )

    if result.returncode != 0:
        print("\nFAILED:", name)
        print(result.stdout[-2000:])
        print(result.stderr[-3000:])

print(json.dumps({
    "missing_modules": missing_modules,
    "test_results": results,
    "all_tests_pass": (
        not missing_modules
        and all(v == "PASS" for v in results.values())
    ),
    "live_orders_enabled": False,
    "safe_to_enable_live_orders": False,
    "broker_orders_sent": 0,
}, indent=2, ensure_ascii=False))

print("=== AUDIT COMPLETE ===")
