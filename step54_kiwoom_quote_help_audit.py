#!/usr/bin/env python3
"""STEP54: Discover exact Kiwoom quote/orderbook CLI arguments (help only)."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
from datetime import datetime, timezone

COMMANDS = [
    ['kiwoomcli','overseas','quotes','info','--help'],
    ['kiwoomcli','overseas','orderbooks','--help'],
    ['kiwoomcli','overseas','quotes','daily-price','--help'],
]
OUT = Path('step23_kiwoom_results/step54_quote_help_redacted.json')

def main():
    parser = argparse.ArgumentParser(description='Read-only CLI help discovery; no broker API or orders')
    parser.add_argument('action', choices=['check'])
    args = parser.parse_args()
    print('STEP54: BLOCKED (QUOTE ARGUMENT DISCOVERY ONLY)')
    print('No market data or account requests; help text only.\n')
    records=[]
    for cmd in COMMANDS:
        print('COMMAND:', ' '.join(cmd))
        try:
            proc=subprocess.run(cmd, capture_output=True, text=True, timeout=15, env=os.environ.copy())
            # Only print selected help lines, not full stdout/stderr (defense in depth).
            lines=(proc.stdout or '').splitlines()
            selected=[]
            for line in lines:
                s=line.strip()
                if s.startswith('usage:') or s.startswith('positional arguments:') or s.startswith('options:') or s.startswith('optional arguments:') or s.startswith('--') or s.startswith('{'):
                    selected.append(s[:240])
            print('exit_code:',proc.returncode)
            for line in selected[:45]:
                print(' ',line)
            if not selected:
                print('  No recognized help lines; inspect locally with command above.')
            records.append({'command':cmd,'exit_code':proc.returncode,'help_lines':selected[:45]})
        except (OSError,subprocess.TimeoutExpired) as exc:
            print('  Help unavailable:',type(exc).__name__)
            records.append({'command':cmd,'status':type(exc).__name__})
        print()
    OUT.parent.mkdir(parents=True,exist_ok=True)
    data={'step':54,'checked_at_utc':datetime.now(timezone.utc).isoformat(),'mode':'HELP_ONLY','results':records,'execution_approved':False}
    OUT.write_text(json.dumps(data,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print('Quote freshness: NOT VERIFIED')
    print('Status:',OUT)
    print('Execution NOT approved; NO broker orders sent.')

if __name__=='__main__':
    main()
