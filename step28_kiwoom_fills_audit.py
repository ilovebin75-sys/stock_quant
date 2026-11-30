#!/usr/bin/env python3
"""STEP28: Kiwoom overseas read-only open order and fills capability audit.
No order endpoint is ever called. Unknown fills always block execution approval.
"""
import argparse
import datetime as dt
import json
import os
from pathlib import Path
import shutil
import subprocess

OUT = Path('step23_kiwoom_results/step28_status_redacted.json')

def run_cli(args, timeout):
    return subprocess.run(['kiwoomcli', *args], text=True, capture_output=True, timeout=timeout, check=False)

def main():
    p = argparse.ArgumentParser(description='Read-only STEP28 fills capability and open-order audit')
    p.add_argument('command', choices=['check'])
    p.add_argument('--profile', default='quant_bin')
    p.add_argument('--budget-usd', type=float, default=3000.0)
    p.add_argument('--timeout', type=int, default=30)
    p.add_argument('--confirm-real-read', action='store_true')
    a = p.parse_args()
    if a.budget_usd <= 0 or a.budget_usd > 3000:
        p.error('budget must be >0 and <=3000 USD')
    if not a.confirm_real_read:
        p.error('account reads require --confirm-real-read')
    status = {
        'step': 28, 'result': 'BLOCKED', 'execution_approved': False,
        'orders_sent': 0, 'profile_alias': a.profile,
        'budget_cap_usd': a.budget_usd,
        'checked_at_utc': dt.datetime.now(dt.timezone.utc).isoformat(),
        'open_orders': 'UNKNOWN', 'fills': 'NOT_VERIFIED',
        'cumulative_strategy_buy_usd': 'UNKNOWN',
        'remaining_strategy_budget_usd': 'UNKNOWN',
        'reasons': [],
    }
    try:
        if not shutil.which('kiwoomcli'):
            status['reasons'].append('kiwoomcli not found on PATH')
        else:
            # Only documented read-only account endpoint, never overseas orders commands.
            r = run_cli(['overseas', 'accounts', 'open-orders', '--profile', a.profile, '--format', 'json'], a.timeout)
            raw = (r.stdout or '').strip()
            if r.returncode == 0:
                try:
                    obj = json.loads(raw)
                    if isinstance(obj, dict) and obj.get('return_code') not in (None, 0, '0'):
                        status['reasons'].append('open-orders API returned nonzero return_code')
                    else:
                        status['open_orders'] = 'RESPONSE_RECEIVED_UNCLASSIFIED'
                        status['reasons'].append('open-orders response received but order identities and pending amounts not reconciled')
                except ValueError:
                    status['reasons'].append('open-orders response is not valid JSON')
            elif '571758' in (raw + (r.stderr or '')):
                status['open_orders'] = 'NONE_REPORTED_BY_API_571758'
            else:
                status['reasons'].append('open-orders request failed (details withheld for privacy)')
            # Help is read-only; discover exact supported history command rather than guessing.
            h = run_cli(['overseas', 'accounts', '--help'], a.timeout)
            status['fills_discovery'] = 'accounts help available' if h.returncode == 0 else 'accounts help unavailable'
            if h.returncode == 0:
                words = h.stdout.lower()
                status['fills_help_keywords'] = [s for s in ['history', 'fills', 'executions', 'trades', 'orders'] if s in words]
            status['reasons'].append('strategy-specific filled orders and cumulative spend not reconciled')
    except subprocess.TimeoutExpired:
        status['reasons'].append('read-only CLI request timed out')
    except OSError:
        status['reasons'].append('read-only CLI could not be started')
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(status, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print('STEP28: BLOCKED')
    print('Open orders:', status['open_orders'])
    print('Cumulative strategy fills: UNKNOWN')
    print('Execution NOT approved; no orders sent.')
    print('Status:', OUT)
    print('Next: inspect read-only CLI help for the exact overseas fills/history endpoint.')

if __name__ == '__main__':
    main()
