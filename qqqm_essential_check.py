#!/usr/bin/env python3
"""QQQM essential read-only gate check. Never submits or authorizes broker orders."""
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BOT = ROOT / 'qqqm_live_auto.py'
TESTS = [
    'test-sell-rules', 'test-order-ack', 'test-integrity-bidirectional',
    'test-quote-pair', 'test-quote-audit-integration', 'test-loc-session',
    'test-loc-preflight', 'test-broker-reconcile-readonly',
    'test-seed-fill-crosscheck', 'test-order-ref-fill-audit',
    'test-atomic-fill-posting', 'test-fill-posting-preview',
    'test-strategy-history-audit', 'test-strategy-posting-gate',
    'test-order-transport-dryrun', 'test-execution-preview',
    'test-sell-journal-offline',
]
READ_ONLY = ['status', 'integrity-check', 'readiness', 'execution-preview']

def run(action):
    try:
        p = subprocess.run([sys.executable, str(BOT), action], cwd=ROOT,
                           capture_output=True, text=True, timeout=70, check=False)
        output = p.stdout.strip()
        try:
            data = json.loads(output)
        except json.JSONDecodeError:
            data = {'raw_stdout_tail': output[-1600:]}
        return {'exit_code': p.returncode, 'data': data,
                'stderr_tail': p.stderr.strip()[-800:]}
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {'exit_code': -1, 'error': type(exc).__name__}

def main():
    if not BOT.is_file():
        print('ERROR: qqqm_live_auto.py not found in same directory', file=sys.stderr)
        return 2
    results = {'checked_at_utc': datetime.now(timezone.utc).isoformat(),
               'bot_file': str(BOT), 'live_order_authorized': False,
               'broker_orders_sent_by_this_checker': 0, 'tests': {}, 'checks': {}}
    for action in TESTS:
        results['tests'][action] = run(action)
    for action in READ_ONLY:
        results['checks'][action] = run(action)
    results['test_errors'] = [a for a, r in results['tests'].items() if r['exit_code'] != 0]
    results['check_errors'] = [a for a, r in results['checks'].items() if r['exit_code'] != 0]
    results['status'] = 'REVIEW_ONLY_NOT_LIVE_APPROVED'
    out = ROOT / 'qqqm_essential_check_result.json'
    out.write_text(json.dumps(results, ensure_ascii=False, indent=2, default=str) + '\n', encoding='utf-8')
    print(json.dumps({'status': results['status'], 'test_errors': results['test_errors'],
                      'check_errors': results['check_errors'], 'report': str(out),
                      'live_order_authorized': False}, ensure_ascii=False, indent=2))
    return 1 if results['test_errors'] or results['check_errors'] else 0

if __name__ == '__main__':
    raise SystemExit(main())
