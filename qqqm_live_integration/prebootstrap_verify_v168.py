"""V168 standalone read-only verification of an existing V167 backup. No broker calls or writes."""
import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import stat
from online_backup_v167 import _verify, _connect_ro, BackupBlocked

class VerificationBlocked(Exception): pass

def regular(path):
    path=Path(path).expanduser()
    if path.is_symlink() or not path.is_file() or not stat.S_ISREG(path.lstat().st_mode):
        raise VerificationBlocked('MISSING_OR_UNSAFE_FILE_'+path.name)
    return path

def snapshot(path, kind):
    with closing(_connect_ro(regular(path))) as conn:
        result=_verify(conn,kind)
        if kind=='ledger':
            rows=conn.execute('SELECT strategy_id,symbol,shares,average_cost_usd,source_order_no FROM initial_position').fetchall()
            result['initial_rows']=[list(map(str,row)) for row in rows]
        else:
            result['intent_count']=conn.execute('SELECT COUNT(*) FROM intents').fetchone()[0]
        return result

def audit(base, backup_dir):
    base=Path(base).expanduser()
    backup_dir=Path(backup_dir).expanduser()
    problems=[]
    report={'status':'V168_PREBOOTSTRAP_READ_ONLY_BLOCKED','blocking_reasons':problems,
            'backup_verified':False,'current_sources_match_backup':False,
            'real_checkpoint_written':False,'real_strategy_ledger_written':False,
            'real_journal_written':False,'broker_orders_sent':0,
            'safe_to_initialize_real_checkpoint_automatically':False,
            'safe_to_enable_live_orders':False}
    try:
        root=base/'qqqm_live_integration/backups'
        if backup_dir.is_symlink() or not backup_dir.is_dir() or backup_dir.parent.resolve()!=root.resolve() or not backup_dir.name.startswith('pre_bootstrap_v167_'):
            raise VerificationBlocked('BACKUP_DIRECTORY_INVALID_OR_OUTSIDE_EXPECTED_ROOT')
        cp=base/'qqqm_live_integration/state/qqqm_checkpoints_v161.sqlite3'
        if cp.exists() or cp.is_symlink(): raise VerificationBlocked('REAL_CHECKPOINT_ALREADY_EXISTS')
        manifest=regular(backup_dir/'backup_report_v167.json')
        raw=json.loads(manifest.read_text())
        if raw.get('status')!='V167_ONLINE_BACKUP_AND_ISOLATED_RESTORE_VERIFIED' or raw.get('restore_tests_passed') is not True:
            raise VerificationBlocked('V167_BACKUP_REPORT_NOT_VERIFIED')
        if Path(raw.get('backup_dir','')).resolve()!=backup_dir.resolve():
            raise VerificationBlocked('V167_BACKUP_REPORT_DIRECTORY_MISMATCH')
        sources={'ledger':base/'quant_common_v55/state/qqqm_strategy.sqlite3',
                 'journal':base/'qqqm_live_integration/state/qqqm_intents_v144.sqlite3'}
        verified={}
        for kind in ('ledger','journal'):
            entry=raw.get('backup_files',{}).get(kind,{})
            dest=regular(backup_dir/(kind+'.sqlite3'))
            if Path(entry.get('path','')).resolve()!=dest.resolve():
                raise VerificationBlocked(kind+'_BACKUP_PATH_MISMATCH')
            digest=hashlib.sha256(dest.read_bytes()).hexdigest()
            if digest!=entry.get('sha256') or dest.stat().st_size!=entry.get('bytes'):
                raise VerificationBlocked(kind+'_BACKUP_HASH_OR_SIZE_MISMATCH')
            if entry.get('isolated_restore_verified') is not True:
                raise VerificationBlocked(kind+'_V167_RESTORE_NOT_VERIFIED')
            backed=snapshot(dest,kind)
            current=snapshot(sources[kind],kind)
            if backed!=current:
                raise VerificationBlocked(kind+'_CURRENT_SOURCE_DIFFERS_FROM_BACKUP')
            verified[kind]={'sha256':digest,'size_bytes':dest.stat().st_size,'sqlite_quick_check':'ok',
                            'source_matches_backup':True,'journal_rows':backed['journal_rows']}
        report.update(status='V168_PREBOOTSTRAP_READ_ONLY_VERIFIED',backup_verified=True,
                      current_sources_match_backup=True,verified_files=verified,
                      backup_dir=str(backup_dir),reason='BACKUP_AND_CURRENT_SOURCES_MATCH; NO CHECKPOINT_INITIALIZATION_OR_ORDER_PERMISSION')
    except (BackupBlocked, VerificationBlocked, OSError, sqlite3.Error, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        problems.append(str(exc))
    return report

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--verify-prebootstrap-v168',action='store_true',required=True)
    parser.add_argument('--base',default=str(Path.home()/'stock_quant'))
    parser.add_argument('--backup-dir',required=True)
    args=parser.parse_args()
    result=audit(args.base,args.backup_dir)
    print(json.dumps(result,indent=2,ensure_ascii=False))
    if not result['backup_verified']:raise SystemExit(2)

if __name__=='__main__':main()
