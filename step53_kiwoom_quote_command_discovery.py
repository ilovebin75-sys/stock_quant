#!/usr/bin/env python3
"""STEP53: Discover documented Kiwoom CLI quote/help commands, read-only.

Does not request prices, access an account, or place orders.
"""
import argparse
import json
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

OUT = Path('step23_kiwoom_results/step53_quote_cli_discovery_redacted.json')
CANDIDATES = [
    ['kiwoomcli', '--help'],
    ['kiwoomcli', 'overseas', '--help'],
    ['kiwoomcli', 'overseas', 'stocks', '--help'],
    ['kiwoomcli', 'overseas', 'market', '--help'],
    ['kiwoomcli', 'overseas', 'quotes', '--help'],
]
KEYWORDS = re.compile(r'quote|price|market|stock|ticker|symbol|current|realtime|시세|현재가|호가|종목|주가', re.I)

def main():
    ap = argparse.ArgumentParser(description='Read-only CLI help discovery; no broker orders')
    ap.add_argument('command', choices=['check'])
    ap.add_argument('--timeout', type=int, default=10)
    args = ap.parse_args()
    if not 1 <= args.timeout <= 30:
        ap.error('--timeout must be 1..30')
    records = []
    available = shutil.which('kiwoomcli') is not None
    if available:
        for command in CANDIDATES:
            try:
                p = subprocess.run(command, capture_output=True, text=True, timeout=args.timeout, check=False)
                # Only output help lines containing public command names, with tight sanitization.
                matches = []
                for line in (p.stdout or '').splitlines():
                    line = line.strip()
                    if KEYWORDS.search(line) and len(line) <= 150 and re.fullmatch(r'[\w\s.,:;(){}\[\]/|<>+*=-]+', line):
                        matches.append(line[:150])
                    if len(matches) >= 12:
                        break
                records.append({'help_command': ' '.join(command), 'exit_code': p.returncode, 'matching_help_lines': matches})
            except (subprocess.TimeoutExpired, OSError) as exc:
                records.append({'help_command': ' '.join(command), 'status': type(exc).__name__})
    data = {'step': 53, 'status': 'BLOCKED_DISCOVERY_ONLY', 'checked_at_utc': datetime.now(timezone.utc).isoformat(), 'cli_available': available, 'help_checks': records, 'quote_freshness': 'NOT_VERIFIED', 'order_execution': 'DISABLED'}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    print('STEP53: BLOCKED (QUOTE COMMAND DISCOVERY ONLY)')
    print('kiwoomcli_available:', available)
    for rec in records:
        print('\nHELP:', rec['help_command'], 'exit_code:', rec.get('exit_code', rec.get('status')))
        for line in rec.get('matching_help_lines', []):
            print(' ', line)
    print('\nQuote freshness: NOT VERIFIED')
    print('Status:', OUT)
    print('Execution NOT approved; NO broker orders sent.')

if __name__ == '__main__':
    main()
