"""V170 explicitly approved, one-time INITIAL checkpoint only. NO broker order transport.

Preflight must match V167 verified backups and current logical SQLite sources.
Creates a staged SQLite checkpoint and atomically links it to the final path without
replacing any existing checkpoint. Does not write strategy ledger or intent journal.
"""
import argparse
import json
import os
from pathlib import Path
import sqlite3
import tempfile
from decimal import Decimal
from prebootstrap_verify_v168 import audit as verify_v168
from durable_checkpoint_v161 import apply_snapshots, read_checkpoint

CONFIRM='INITIALIZE_QQQM_INITIAL_CHECKPOINT_ONLY'
ORDER='000042873'


def initialize(base, backup_dir, confirmation):
    report={'status':'V170_REAL_INITIAL_CHECKPOINT_BLOCKED','blocking_reasons':[],
            'real_checkpoint_written':False,'real_strategy_ledger_written':False,
            'real_journal_written':False,'broker_orders_sent':0,
            'live_orders_enabled':False,'safe_to_enable_live_orders':False}
    if confirmation!=CONFIRM:
        report['blocking_reasons'].append('EXPLICIT_CHECKPOINT_CONFIRMATION_REQUIRED')
        return report
    base=Path(base).expanduser()
    final=base/'qqqm_live_integration/state/qqqm_checkpoints_v161.sqlite3'
    staged=None
    try:
        verified=verify_v168(base,backup_dir)
        if verified.get('status')!='V168_PREBOOTSTRAP_READ_ONLY_VERIFIED' or not verified.get('backup_verified'):
            raise ValueError('V168_PRECONDITIONS_FAILED:'+','.join(verified.get('blocking_reasons',[])))
        if final.exists() or final.is_symlink():
            raise ValueError('CHECKPOINT_ALREADY_EXISTS_NO_OVERWRITE')
        if not final.parent.is_dir() or final.parent.is_symlink():
            raise ValueError('CHECKPOINT_PARENT_MISSING_OR_SYMLINK')
        fd, tempname=tempfile.mkstemp(prefix='.qqqm_v170_staged_',suffix='.sqlite3',dir=str(final.parent))
        staged=Path(tempname)
        os.close(fd)
        # sqlite3 backup/checkpoint engine writes ONLY the staged new file.
        snapshots=[{'ord_no':ORDER,'stk_cd':'QQQM','slby_tp_nm':'매수','cntr_qty':'1','cntr_uv':'276.73'}]
        # Reuse engine's tested replay format; abort if the engine refuses the snapshot.
        outcome=apply_snapshots(staged,snapshots,order_no=ORDER,order_qty=1,side='BUY',expected_version=-1)
        if outcome['status']!='ATOMIC_CHECKPOINT_COMMITTED':
            raise ValueError('INITIAL_CHECKPOINT_NOT_COMMITTED')
        with sqlite3.connect(str(staged)) as conn:
            if conn.execute('PRAGMA quick_check').fetchone()[0]!='ok':
                raise ValueError('STAGED_SQLITE_INTEGRITY_FAILED')
            if conn.execute('SELECT COUNT(*) FROM cumulative_checkpoint_v161').fetchone()[0]!=1:
                raise ValueError('STAGED_UNEXPECTED_CHECKPOINT_ROWS')
        checkpoint=read_checkpoint(staged,ORDER)
        if (checkpoint['symbol'],checkpoint['side'],checkpoint['order_qty'],checkpoint['filled_qty'],Decimal(checkpoint['notional_usd']),checkpoint['version'])!=('QQQM','BUY',1,1,Decimal('276.73'),0):
            raise ValueError('STAGED_INITIAL_POSITION_MISMATCH')
        # Recheck source/backup just before publishing. V168 expects final absent.
        reverified=verify_v168(base,backup_dir)
        if reverified.get('status')!='V168_PREBOOTSTRAP_READ_ONLY_VERIFIED':
            raise ValueError('V168_RECHECK_FAILED')
        with staged.open('rb') as file:
            os.fsync(file.fileno())
        # Atomic no-clobber publication: os.link fails if final exists.
        os.link(staged,final)
        report['real_checkpoint_written']=True
        try:
            dir_fd=os.open(str(final.parent),os.O_RDONLY)
            try: os.fsync(dir_fd)
            finally: os.close(dir_fd)
        except OSError:
            # Durable directory fsync is best effort on filesystems that disallow it.
            pass
        actual=read_checkpoint(final,ORDER)
        if (actual['filled_qty'],Decimal(actual['notional_usd']))!=(1,Decimal('276.73')):
            raise ValueError('PUBLISHED_CHECKPOINT_RECHECK_FAILED_MANUAL_REVIEW_REQUIRED')
        report.update(status='V170_REAL_INITIAL_CHECKPOINT_CREATED_VERIFIED',
                      checkpoint_path=str(final),initial_order_no=ORDER,
                      initial_shares=1,initial_notional_usd='276.73',
                      backup_reverified=True,
                      reason='CHECKPOINT_ONLY; NO_BROKER_ORDER_AUTHORIZATION')
    except (ValueError, OSError, sqlite3.Error, KeyError, TypeError) as exc:
        report['blocking_reasons'].append(str(exc))
    finally:
        if staged is not None:
            try: staged.unlink(missing_ok=True)
            except OSError as exc: report['blocking_reasons'].append('STAGED_CLEANUP_FAILED:'+str(exc))
    return report


def main():
    parser=argparse.ArgumentParser(description='One-time initial QQQM checkpoint only. Never sends broker orders.')
    parser.add_argument('--initialize-checkpoint-v170',action='store_true',required=True)
    parser.add_argument('--confirm',required=True)
    parser.add_argument('--base',default=str(Path.home()/'stock_quant'))
    parser.add_argument('--backup-dir',required=True)
    args=parser.parse_args()
    report=initialize(args.base,args.backup_dir,args.confirm)
    print(json.dumps(report,ensure_ascii=False,indent=2))
    if report['status']!='V170_REAL_INITIAL_CHECKPOINT_CREATED_VERIFIED':raise SystemExit(2)

if __name__=='__main__':main()
