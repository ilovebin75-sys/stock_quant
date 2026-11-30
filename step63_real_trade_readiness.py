#!/usr/bin/env python3
"""STEP63: fail-closed real-trading readiness audit. NEVER places orders."""
import argparse, json, subprocess
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

OUT = Path('step23_kiwoom_results/step63_real_trade_readiness.json')
CHECKS = {
    'holdings_baseline_reconciled': False,
    'historical_fills_reconciled': False,
    'open_orders_freshly_verified': False,
    'cash_freshly_verified': False,
    'quotes_timestamp_verified': False,
    'duplicate_order_protection_verified': False,
    'fees_and_order_rules_verified': False,
    'explicit_final_order_approval': False,
}

def help_probe(cmd):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=15, check=False)
        # Never store stdout/stderr: CLI output might include sensitive details.
        return {'available': r.returncode == 0, 'exit_code': r.returncode}
    except (OSError, subprocess.TimeoutExpired):
        return {'available': False, 'exit_code': None}

def main():
    p = argparse.ArgumentParser(description='Readiness audit only; cannot place broker orders')
    p.add_argument('command', choices=['check'])
    p.add_argument('--profile', default='quant_bin')
    args = p.parse_args()
    # Help only. No network/account queries and no broker orders.
    probes = {
        'order_help': help_probe(['kiwoomcli','overseas','orders','--help']),
        'balance_help': help_probe(['kiwoomcli','overseas','accounts','balance','--help']),
        'quote_help': help_probe(['kiwoomcli','overseas','quotes','info','--help']),
    }
    report = {
        'status': 'BLOCKED_READINESS_ONLY',
        'checked_at_ny': datetime.now(ZoneInfo('America/New_York')).isoformat(),
        'profile_label': args.profile,
        'strategy': {'symbols':['TSLA','NVDA','QQQ'], 'budget_usd':3000,
                     'target_weights':{'TSLA':0.257,'NVDA':0.293,'QQQ':0.45},
                     'buy_only':True, 'existing_holdings_sell_allowed':False},
        'checks': CHECKS,
        'help_probes': probes,
        'note': 'Prior outputs are insufficient to independently verify live execution gates. No API account reads or order calls.',
        'order_sent': False,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding='utf-8')
    print('STEP63: BLOCKED (REAL-TRADE READINESS AUDIT)')
    print('Strategy: TSLA/NVDA/QQQ, buy-only, budget $3000')
    for k,v in CHECKS.items(): print(f'{k}: {"VERIFIED" if v else "NOT_VERIFIED"}')
    print('CLI help probes:', probes)
    print('Status:', OUT)
    print('Execution NOT approved; NO broker orders sent.')

if __name__ == '__main__': main()
