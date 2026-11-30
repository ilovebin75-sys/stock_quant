#!/usr/bin/env python3
"""V171 read-only checkpoint and CLI command surface discovery. Never invokes order commands."""
import argparse, json, sqlite3, subprocess, shutil
from pathlib import Path
from decimal import Decimal

ORDER='000042873'

def audit(base, cli=None):
    base=Path(base).expanduser()
    p=base/'qqqm_live_integration/state/qqqm_checkpoints_v161.sqlite3'
    r={'status':'V171_ORDER_TRANSPORT_READ_ONLY_BLOCKED','blocking_reasons':[],
       'checkpoint_verified':False,'order_cli_help_observed':False,
       'order_ack_authenticated':False,'execution_level_partial_fills_verified':False,
       'settled_cash_verified':False,'fresh_executable_quote_verified':False,
       'loc_acceptance_verified':False,'order_transport_connected':False,
       'live_orders_enabled':False,'broker_orders_sent':0,'ledger_mutated':False,
       'safe_to_enable_live_orders':False}
    try:
        if p.is_symlink() or not p.is_file():raise ValueError('CHECKPOINT_MISSING_OR_SYMLINK')
        # Read-only SQLite; do not create/checkpoint/modify the database.
        conn=sqlite3.connect(p.as_uri()+'?mode=ro',uri=True,timeout=3)
        try:
            conn.execute('PRAGMA query_only=ON')
            if conn.execute('PRAGMA quick_check').fetchone()[0]!='ok':raise ValueError('CHECKPOINT_INTEGRITY_FAILED')
            cols=[x[1] for x in conn.execute('PRAGMA table_info(cumulative_checkpoint_v161)')]
            if not cols:raise ValueError('CHECKPOINT_SCHEMA_MISSING')
            rows=conn.execute('SELECT * FROM cumulative_checkpoint_v161').fetchall()
            if len(rows)!=1:raise ValueError('CHECKPOINT_ROW_COUNT_NOT_ONE')
            row=dict(zip(cols,rows[0]))
            expected={'order_no':ORDER,'symbol':'QQQM','side':'BUY','order_qty':1,'filled_qty':1,'version':0}
            for k,v in expected.items():
                if k not in row or str(row[k])!=str(v):raise ValueError('CHECKPOINT_'+k.upper()+'_MISMATCH')
            if Decimal(str(row.get('notional_usd','-1')))!=Decimal('276.73'):
                raise ValueError('CHECKPOINT_NOTIONAL_MISMATCH')
            r['checkpoint_verified']=True
        finally:conn.close()
    except (OSError,sqlite3.Error,ValueError,TypeError) as exc:
        r['blocking_reasons'].append(str(exc))
    # CLI --help is only a command-surface hint, never proof of broker order acceptance.
    exe=cli or shutil.which('kiwoomcli')
    if not exe:
        r['blocking_reasons'].append('KIWOOMCLI_NOT_FOUND')
    else:
        try:
            # Only top-level --help. NEVER invoke order endpoints, even in preview mode.
            proc=subprocess.run([exe,'--help'],capture_output=True,text=True,timeout=12)
            r['order_cli_help_observed']=proc.returncode==0 and bool(proc.stdout.strip())
            if not r['order_cli_help_observed']:r['blocking_reasons'].append('CLI_HELP_UNAVAILABLE')
            # No raw help in output: may expose account/plugin config.
            r['cli_help_mentions_overseas']=('overseas' in proc.stdout.lower()) if r['order_cli_help_observed'] else False
        except (OSError,subprocess.TimeoutExpired) as exc:
            r['blocking_reasons'].append('CLI_HELP_FAILED_'+type(exc).__name__)
    if r['checkpoint_verified'] and r['order_cli_help_observed']:
        r['status']='V171_CHECKPOINT_AND_CLI_SURFACE_READ_ONLY_VERIFIED'
    r['next_required']='Authenticated broker order schema/ACK and fill attribution; cash, executable quote and LOC acceptance. No orders authorized.'
    return r

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--audit-order-transport-v171',action='store_true',required=True)
    parser.add_argument('--base',default=str(Path.home()/'stock_quant'))
    args=parser.parse_args()
    result=audit(args.base)
    print(json.dumps(result,ensure_ascii=False,indent=2))
    if not result['checkpoint_verified']:raise SystemExit(2)
if __name__=='__main__':main()
