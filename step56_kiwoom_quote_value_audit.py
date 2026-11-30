#!/usr/bin/env python3
"""STEP56 read-only quote value audit. No order API or executable plan."""
import argparse
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import shutil
import subprocess
from zoneinfo import ZoneInfo

SYMBOLS = ('TSLA', 'NVDA', 'QQQ')
OUTPUT = Path('step23_kiwoom_results/step56_quote_value_audit_redacted.json')

def parse_positive_price(value):
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        return None
    s = str(value).strip().replace(',', '')
    try:
        n = Decimal(s)
    except (InvalidOperation, ValueError):
        return None
    if not n.is_finite() or n <= 0 or n > Decimal('1000000'):
        return None
    return n

def check_one(symbol, profile, timeout):
    cmd = ['kiwoomcli', 'overseas', 'quotes', 'info', '--exchange', 'NASDAQ', '--code', symbol,
           '--format', 'json', '--profile', profile]
    record = {'symbol': symbol, 'status': 'UNVERIFIED', 'exit_code': None,
              'symbol_matches': False, 'exchange_matches': False, 'price_valid': False,
              'price_usd_candidate': None, 'currency_raw': None, 'source_quote_timestamp': None,
              'quote_freshness': 'NOT_VERIFIABLE_FROM_RESPONSE'}
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
        record['exit_code'] = proc.returncode
        if proc.returncode != 0:
            record['status'] = 'CLI_FAILED'
            return record
        data = json.loads(proc.stdout)
        if not isinstance(data, dict) or str(data.get('return_code')) != '0':
            record['status'] = 'BROKER_RESPONSE_UNVERIFIED'
            return record
        code = str(data.get('stk_cd', '')).strip().upper()
        record['symbol_matches'] = code == symbol
        # Broker exchange code may differ from CLI argument; do not assume mapping.
        record['exchange_raw'] = str(data.get('stex_tp', ''))[:24]
        record['exchange_matches'] = record['exchange_raw'].upper() == 'NASDAQ'
        record['currency_raw'] = str(data.get('curr_unit', ''))[:24]
        price = parse_positive_price(data.get('cur_prc'))
        if price is not None:
            record['price_valid'] = True
            record['price_usd_candidate'] = str(price)
        # No documented source timestamp field in STEP55 schema.
        if not record['symbol_matches']:
            record['status'] = 'SYMBOL_MISMATCH_BLOCKED'
        elif not record['price_valid']:
            record['status'] = 'INVALID_PRICE_BLOCKED'
        else:
            record['status'] = 'PRICE_CANDIDATE_ONLY_NOT_FRESHNESS_VERIFIED'
    except subprocess.TimeoutExpired:
        record['status'] = 'TIMEOUT'
    except (json.JSONDecodeError, UnicodeError):
        record['status'] = 'NON_JSON_RESPONSE'
    except OSError:
        record['status'] = 'CLI_EXECUTION_ERROR'
    return record

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('action', choices=['check'])
    p.add_argument('--profile', default='quant_bin', choices=['quant_bin'])
    p.add_argument('--confirm-real-read', action='store_true', required=True)
    p.add_argument('--timeout', type=int, default=20)
    a = p.parse_args()
    if not 3 <= a.timeout <= 60:
        p.error('--timeout must be 3..60')
    if not shutil.which('kiwoomcli'):
        p.error('kiwoomcli not found in PATH')
    results = [check_one(s, a.profile, a.timeout) for s in SYMBOLS]
    now = datetime.now(timezone.utc)
    report = {'step': 56, 'status': 'BLOCKED_READ_ONLY_PRICE_CANDIDATES',
              'retrieved_at_utc': now.isoformat(),
              'retrieved_at_ny': now.astimezone(ZoneInfo('America/New_York')).isoformat(),
              'results': results, 'source_quote_timestamp': 'NOT_PRESENT_IN_KNOWN_SCHEMA',
              'price_freshness': 'UNVERIFIED', 'exchange_code_mapping': 'UNVERIFIED',
              'currency_interpretation': 'UNVERIFIED', 'broker_reconciliation': 'UNVERIFIED',
              'order_submission': 'DISABLED'}
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(report, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
    print('STEP56: BLOCKED (READ-ONLY QUOTE VALUE AUDIT)')
    print('retrieved_at_ny:', report['retrieved_at_ny'])
    for r in results:
        print(f"{r['symbol']}: {r['status']}")
        print('  symbol_matches:', r['symbol_matches'])
        print('  exchange_raw:', r.get('exchange_raw', 'UNKNOWN'))
        print('  currency_raw:', r['currency_raw'])
        print('  price_candidate:', r['price_usd_candidate'])
        print('  quote_freshness:', r['quote_freshness'])
    print('Quote freshness: UNVERIFIED (retrieval time is NOT quote time)')
    print('Broker reconciliation: UNVERIFIED')
    print('Status:', OUTPUT)
    print('Execution NOT approved; NO broker orders sent.')

if __name__ == '__main__':
    main()
