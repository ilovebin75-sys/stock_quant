#!/usr/bin/env python3
"""STEP21 Kiwoom read-only CLI discovery and account checks. No orders."""
import argparse
import json
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

OUT = Path('step21_kiwoom_results')
# Hardcoded allowlist: only non-order CLI commands. Never shell=True.
COMMANDS = {
    'auth': ['kiwoomcli','auth','status'],
    'accounts-help': ['kiwoomcli','overseas','accounts','--help'],
    'doctor': ['kiwoomcli','doctor'],
}
SENSITIVE = re.compile(r'(?i)(app.?key|app.?secret|access.?token|refresh.?token|authorization|bearer|account.?number|계좌번호|비밀번호|토큰|시크릿|인증키)')
LONG_TOKEN = re.compile(r'(?<![\w])[A-Za-z0-9_\-]{28,}(?![\w])')
ACCOUNT = re.compile(r'(?<!\d)\d{8,14}(?!\d)')

def redact(s):
    lines=[]
    for line in s.splitlines():
        if SENSITIVE.search(line):
            # Entire line can contain credentials; avoid accidental disclosure.
            lines.append('[민감정보 포함 가능 줄 가림]')
        else:
            lines.append(ACCOUNT.sub('[계좌번호 가림]',LONG_TOKEN.sub('[긴 값 가림]',line)))
    return '\n'.join(lines)

def run(name):
    command=COMMANDS[name]
    try:
        p=subprocess.run(command,capture_output=True,text=True,timeout=25,check=False)
        return {'status':'ok' if p.returncode==0 else 'error',
                'exit_code':p.returncode,
                'output':redact((p.stdout or '')+'\n'+(p.stderr or ''))[:12000]}
    except (OSError,subprocess.TimeoutExpired) as exc:
        return {'status':'error','exit_code':None,'output':redact(str(exc))}

def main():
    ap=argparse.ArgumentParser(description='Kiwoom overseas account read-only diagnostics')
    ap.add_argument('--mode',choices=['check','help','all'],default='all')
    args=ap.parse_args()
    OUT.mkdir(exist_ok=True)
    if not shutil.which('kiwoomcli'):
        raise SystemExit('kiwoomcli not found. Run: uv tool install kwcli ; kiwoomcli setup')
    names= {'check':['auth'], 'help':['accounts-help'], 'all':['auth','accounts-help']}[args.mode]
    result={'generated_utc':datetime.now(timezone.utc).isoformat(),
            'broker':'Kiwoom Securities', 'market':'US equities',
            'read_only':True,'orders_enabled':False,
            'commands':{n:run(n) for n in names},
            'note':'CLI auth status does not guarantee overseas trading permission. '
                   'This script never submits orders and does not save raw credentials or holdings.'}
    path=OUT/'readiness_redacted.json'
    path.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    for name,r in result['commands'].items():
        print(f'\n[{name}] {r["status"]} (exit={r["exit_code"]})')
        print(r['output'][:5000])
    print('\nSaved redacted diagnostic:',path)
    print('WARNING: Review file manually before sharing; never share credentials.')

if __name__=='__main__':
    main()
