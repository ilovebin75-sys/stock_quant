#!/usr/bin/env python3
"""STEP 22: Kiwoom US-account READ-ONLY diagnostics.

Commands used exclusively:
 kiwoomcli overseas accounts balance --format json --profile PROFILE
 kiwoomcli overseas accounts cash --format json --profile PROFILE
 kiwoomcli overseas accounts open-orders --format json --profile PROFILE

No orders, no credentials stored, no raw account response stored.
Only redacted field schemas and response statuses are written to disk.
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ALLOWED = ('balance', 'cash', 'open-orders')
OUT = Path('step22_kiwoom_results')
SENSITIVE_KEY = re.compile(r'(?i)(account|acct|acnt|계좌|token|secret|key|password|passwd|pwd|auth|주민|전화|성명|이름|name|email|address|주소|종목|stock|code|stk_cd|symbol|currency|통화|amount|금액|balance|잔고|cash|예수금|qty|수량|price|가격|profit|손익|order|주문|체결|no$|_no$|번호)')
SAFE_FIELD = re.compile(r'^[a-zA-Z][a-zA-Z0-9_]{0,63}$')


def safe_keys(obj):
    """Only report field names that cannot be sensitive, never values."""
    if not isinstance(obj, dict):
        return []
    return sorted(k for k in obj if isinstance(k, str) and SAFE_FIELD.fullmatch(k) and not SENSITIVE_KEY.search(k))[:40]


def shape(obj, depth=0):
    """Minimal shape metadata; do not include any account/holding values."""
    if depth >= 3:
        return type(obj).__name__
    if isinstance(obj, dict):
        # Suppress field names that might reveal identities or holdings.
        keys = safe_keys(obj)
        return {'type': 'object', 'safe_fields': keys,
                'contains_nested_data': any(isinstance(v, (dict, list)) for v in obj.values())}
    if isinstance(obj, list):
        return {'type': 'array', 'has_items': bool(obj),
                'first_item_shape': shape(obj[0], depth+1) if obj else None}
    return type(obj).__name__


def run(command, profile, timeout):
    argv = ['kiwoomcli', 'overseas', 'accounts', command,
            '--format', 'json', '--profile', profile]
    try:
        proc = subprocess.run(argv, capture_output=True, text=True,
                              timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        return {'status': 'timeout', 'exit_code': None, 'json_valid': False,
                'shape': None, 'message': 'Timed out; no raw output saved.'}
    except OSError:
        return {'status': 'execution_error', 'exit_code': None, 'json_valid': False,
                'shape': None, 'message': 'CLI could not start; no raw output saved.'}
    if proc.returncode != 0:
        # Never persist stderr/stdout, since they may contain sensitive details.
        return {'status': 'api_or_cli_error', 'exit_code': proc.returncode,
                'json_valid': False, 'shape': None,
                'message': 'Command failed; inspect error locally without sharing raw output.'}
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return {'status': 'non_json_response', 'exit_code': 0,
                'json_valid': False, 'shape': None,
                'message': 'Command succeeded but response was not a single JSON document.'}
    # A successful process exit does not prove API business success.
    # Inspect only whether common response-code keys exist, not their values.
    status_fields = [k for k in ('return_code', 'return_msg', 'rt_cd', 'msg_cd', 'success')
                     if isinstance(data, dict) and k in data]
    return {'status': 'response_received_unverified', 'exit_code': 0,
            'json_valid': True, 'shape': shape(data),
            'status_fields_present': status_fields,
            'message': 'JSON received; API business success and numeric balances NOT verified.'}


def main():
    p = argparse.ArgumentParser(description='Kiwoom read-only account query diagnostic')
    p.add_argument('--profile', default='quant', help='CLI profile alias (default: quant)')
    p.add_argument('--timeout', type=int, default=35)
    p.add_argument('--confirm-real-read', action='store_true',
                   help='Explicitly allow real-account read-only API requests')
    args = p.parse_args()
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,40}', args.profile):
        p.error('Invalid profile alias')
    if not 5 <= args.timeout <= 120:
        p.error('timeout must be 5..120 seconds')
    if not shutil.which('kiwoomcli'):
        p.error('kiwoomcli not found; verify uv tool install kwcli and PATH')
    if not args.confirm_real_read:
        print('READ-ONLY real-account requests are disabled by default.')
        print('To query the selected profile, add --confirm-real-read')
        return 2
    OUT.mkdir(exist_ok=True)
    results = {name: run(name, args.profile, args.timeout) for name in ALLOWED}
    payload = {
        'generated_utc': datetime.now(timezone.utc).isoformat(),
        'broker': 'Kiwoom Securities', 'market': 'US equities',
        'read_only': True, 'orders_enabled': False,
        'profile_alias': '[redacted]', 'queries': results,
        'important': [
            'No raw API response, credentials, holdings, amounts, account numbers, or symbols are saved.',
            'CLI exit code 0 does not prove API-level success; response schema may vary.',
            'This script does not determine buying power or prepare live orders.',
            'Manually inspect even redacted files before sharing.'
        ]
    }
    output = OUT / 'account_readiness_redacted.json'
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
    for name, result in results.items():
        print(f'{name:12s} {result["status"]:30s} exit={result["exit_code"]}')
    print('Saved:', output)
    print('No order was sent. Do not upload raw CLI responses or secrets.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
