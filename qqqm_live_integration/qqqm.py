#!/usr/bin/env python3
"""QQQM live-broker preflight; intentionally NO order transmission or ledger writes."""
import argparse
import json
import sys
import subprocess
import sqlite3
import shutil
import re
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
from decimal import Decimal

PROFILE='quant_bin'
API_ID='ust21180'
PATH='/api/us/acnt'
HIST_ORDER='000042873'

class Blocked(Exception):
    pass

def is_confirmed_empty_open_orders(name, combined):
    """Only the observed Kiwoom empty-open-orders error is accepted."""
    if name != 'open-orders':
        return False
    # Kiwoom CLI can wrap the message, omit a space after '계좌의',
    # and escape parentheses. Never treat the error number alone as empty.
    normalized = re.sub(r'\s+', '', combined).replace('\\', '')
    return ('571758' in normalized
            and '미체결내역이없습니다' in normalized
            and '해당계좌의' in normalized)


def current_broker_and_ledger():
    """Read-only probes. Never infer trading permission from these probes."""
    exe = shutil.which('kiwoomcli')
    if not exe:
        raise Blocked('KIWOOMCLI_NOT_ON_PATH')
    base = [exe, 'overseas', 'accounts']
    def run(name, extra):
        cmd = base + [name] + extra + ['--profile', PROFILE, '--format', 'json']
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
        try:
            payload = json.loads(result.stdout)
        except (ValueError, TypeError):
            payload = None
        if result.returncode != 0:
            # Empty-order error is documented in the actual account output, but
            # any other error (or ambiguous message) must fail closed.
            combined = (result.stdout + result.stderr)
            if is_confirmed_empty_open_orders(name, combined):
                return {'query_status': 'BROKER_NO_OPEN_ORDERS_RESPONSE', 'qqqm_open_orders': 0}
            raise Blocked('BROKER_' + name.upper().replace('-', '_') + '_QUERY_FAILED' + ('_ERROR_571758_UNRECOGNIZED' if '571758' in combined else ''))
        if not isinstance(payload, dict) or str(payload.get('return_code')) != '0':
            raise Blocked('BROKER_' + name.upper().replace('-', '_') + '_UNVERIFIED_RESPONSE')
        return payload
    balance = run('balance', [])
    open_orders = run('open-orders', ['--exchange', 'NASDAQ', '--code', 'QQQM', '--pages', '0'])
    # Inspect only QQQM-specific broker fields; never disclose account identifiers.
    ledger = Path.home() / 'stock_quant/quant_common_v55/state/qqqm_strategy.sqlite3'
    if not ledger.is_file():
        raise Blocked('STRATEGY_LEDGER_NOT_FOUND')
    uri = ledger.as_uri() + '?mode=ro'
    try:
        with sqlite3.connect(uri, uri=True, timeout=3) as conn:
            tables = [r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
            initial_rows = []
            initial_columns = []
            journal_columns = []
            if 'initial_position' in tables:
                initial_columns = [r[1] for r in conn.execute('PRAGMA table_info(initial_position)')]
                initial_rows = [tuple(str(x) for x in row) for row in conn.execute(
                    'SELECT * FROM initial_position LIMIT 5')]
            if 'order_journal_v56' in tables:
                journal_columns = [r[1] for r in conn.execute('PRAGMA table_info(order_journal_v56)')]
            journal_count = conn.execute('SELECT COUNT(*) FROM order_journal_v56').fetchone()[0] if 'order_journal_v56' in tables else None
    except sqlite3.Error:
        raise Blocked('STRATEGY_LEDGER_READ_FAILED')
    result_list = balance.get('result_list')
    if not isinstance(result_list, list):
        raise Blocked('BALANCE_RESULT_LIST_MISSING')
    # Use exact symbol tokens only. Do not accidentally match a name or account ID.
    symbol_fields = ('stk_cd', 'stock_code', 'symbol', 'code', 'pdno')
    matched = [row for row in result_list if isinstance(row, dict) and
               any(str(row.get(k, '')).strip().upper() == 'QQQM' for k in symbol_fields)]
    if len(matched) != 1:
        raise Blocked('QQQM_BALANCE_ROW_NOT_UNIQUE_OR_NOT_FOUND_' + str(len(matched)))
    qrow = matched[0]
    # Whitelist quantity and average-cost fields, not account IDs, valuations, or secrets.
    qty_names = ('rmnd_qty','rmndq','hold_qty','hldg_qty','qty','stk_qty',
                 'poss_qty','ord_psbl_qty','trde_poss_qty','ovrs_cblc_qty',
                 'frgn_stk_qty','cntr_qty','prch_qty','bal_qty')
    price_names = ('avg_prc','avg_price','avg_buy_prc','avg_buy_price',
                   'prch_avg_pric','prch_avg_prc','avg_pric','pchs_avg_pric',
                   'buy_avg_pric','prch_uv','pchs_avg_pric')
    selected = {k: str(v) for k,v in qrow.items() if k in qty_names + price_names + symbol_fields}
    # Fail closed: verified live quantities, unique initial position, and no journal activity.
    def whole_number(value, field):
        try:
            n = Decimal(str(value).strip())
        except Exception:
            raise Blocked(field + '_INVALID')
        if not n.is_finite() or n < 0 or n != n.to_integral_value():
            raise Blocked(field + '_INVALID')
        return int(n)
    if str(qrow.get('stk_cd', '')).strip().upper() != 'QQQM':
        raise Blocked('BALANCE_SYMBOL_UNVERIFIED')
    broker_qty = whole_number(qrow.get('qty'), 'BROKER_QTY')
    broker_poss_qty = whole_number(qrow.get('poss_qty'), 'BROKER_POSS_QTY')
    if len(initial_rows) != 1 or not initial_columns:
        raise Blocked('INITIAL_POSITION_NOT_UNIQUE')
    initial = dict(zip(initial_columns, initial_rows[0]))
    if (initial.get('strategy_id') != 'qqqm_ab_01'
        or initial.get('symbol') != 'QQQM'
        or initial.get('source_order_no') != HIST_ORDER
        or whole_number(initial.get('shares'), 'INITIAL_SHARES') != 1
        or Decimal(str(initial.get('average_cost_usd', '-1'))) != Decimal('276.73')):
        raise Blocked('INITIAL_POSITION_MISMATCH')
    if journal_count is None or journal_count != 0:
        raise Blocked('JOURNAL_REQUIRES_FILL_RECONCILIATION')
    if broker_qty != 1 or broker_poss_qty != 1:
        raise Blocked('BROKER_AND_LEDGER_QUANTITY_MISMATCH')
    if open_orders.get('query_status') != 'BROKER_NO_OPEN_ORDERS_RESPONSE' or open_orders.get('qqqm_open_orders') != 0:
        # A normal API success is not enough until its response schema is authenticated.
        raise Blocked('OPEN_ORDERS_SCHEMA_NOT_VERIFIED')
    return {
        'reconciliation_status': 'CURRENT_BROKER_LEDGER_RECONCILED_READ_ONLY',
        'broker_qqqm_shares': broker_qty,
        'broker_qqqm_available_shares': broker_poss_qty,
        'strategy_qqqm_shares': 1,
        'balance_query': 'SUCCESS_QQQM_ROW_FOUND_SCHEMA_REVIEW_REQUIRED',
        'qqqm_balance_row_fields': sorted(qrow.keys()),
        'qqqm_balance_candidate_values': selected,
        'qqqm_balance_match_count': len(matched),
        'balance_response_fields': sorted(balance.keys()),
        'open_orders_query': open_orders.get('query_status', 'SUCCESS_SCHEMA_NOT_YET_VALIDATED'),
        'open_orders_response_fields': sorted(open_orders.keys()),
        'ledger_query': 'READ_ONLY_SUCCESS_SCHEMA_NOT_YET_VALIDATED',
        'ledger_tables': tables,
        'initial_position_columns': initial_columns,
        'initial_position_rows': [{k: v for k, v in zip(initial_columns, row) if not any(x in k.lower() for x in ('account','token','secret','password','auth'))} for row in initial_rows],
        'order_journal_columns': journal_columns,
        'order_journal_row_count': journal_count,
        'initial_position_rows_count': len(initial_rows),
        'initial_order_marker_present': any('qqqm_ab_01' in ' '.join(row) for row in initial_rows),
        'current_holdings_verified': True,
        'open_orders_verified': True,
        'strategy_ledger_verified': True,
    }

def audit_broker_qqqm_history(client):
    """Live, read-only history check: reject unaccounted QQQM orders.

    This is intentionally strict while the ledger supports only its initial share.
    It must be replaced with fill-by-fill accounting before real trading.
    """
    end = datetime.now(ZoneInfo('America/New_York')).strftime('%Y%m%d')
    if end < '20261105':
        raise Blocked('BROKER_CLOCK_BEFORE_INITIAL_ORDER')
    seen_cursors = set()
    seen_orders = set()
    qqqm_orders = []
    page_count = 0
    previous_has_next = True
    for resp in client.iterate_pages(
        api_id=API_ID, path=PATH, method='POST',
        body={'strt_dt':'20261105', 'end_dt':end}, max_pages=0
    ):
        page_count += 1
        if page_count > 100:
            raise Blocked('RECOVERY_HISTORY_PAGE_LIMIT')
        if not previous_has_next:
            raise Blocked('RECOVERY_HISTORY_EXTRA_PAGE')
        body = resp.body
        if not isinstance(body, dict) or str(body.get('return_code')) != '0':
            raise Blocked('RECOVERY_HISTORY_BROKER_ERROR')
        records = body.get('result_list')
        if not isinstance(records, list):
            raise Blocked('RECOVERY_HISTORY_MISSING_LIST')
        for item in records:
            if not isinstance(item, dict):
                raise Blocked('RECOVERY_HISTORY_INVALID_ROW')
            if str(item.get('stk_cd', '')).strip().upper() != 'QQQM':
                continue
            number = str(item.get('ord_no', '')).strip()
            date = str(item.get('ord_dt', '')).strip()
            if not number or not date:
                raise Blocked('RECOVERY_HISTORY_MISSING_ORDER_ID')
            identity = (date, number)
            if identity in seen_orders:
                raise Blocked('RECOVERY_HISTORY_DUPLICATE_ORDER')
            seen_orders.add(identity)
            qqqm_orders.append(item)
        cont = resp.continuation
        previous_has_next = bool(cont.has_next)
        if previous_has_next:
            key = cont.next_key
            if not key or key in seen_cursors:
                raise Blocked('RECOVERY_HISTORY_INVALID_CURSOR')
            seen_cursors.add(key)
    if page_count == 0 or previous_has_next:
        raise Blocked('RECOVERY_HISTORY_INCOMPLETE')
    # Until fill accounting is implemented, an additional QQQM order is a
    # hard stop, not something we silently attribute to this strategy.
    if len(qqqm_orders) != 1:
        raise Blocked('RECOVERY_HISTORY_UNACCOUNTED_QQQM_ORDERS_' + str(len(qqqm_orders)))
    order = qqqm_orders[0]
    if (str(order.get('ord_no', '')).strip() != HIST_ORDER
        or str(order.get('ord_dt', '')).strip() != '20261105'
        or str(order.get('slby_tp_nm', '')).strip() != '매수'
        or Decimal(str(order.get('ord_qty', '-1'))) != 1
        or Decimal(str(order.get('cntr_qty', '-1'))) != 1
        or Decimal(str(order.get('ord_remnq', '-1'))) != 0
        or Decimal(str(order.get('cntr_uv', '-1'))) != Decimal('276.73')):
        raise Blocked('RECOVERY_HISTORY_INITIAL_ORDER_MISMATCH')
    return {'status':'BROKER_QQQM_HISTORY_MATCHED_INITIAL_LEDGER',
            'from_date':'20261105','to_date':end,
            'pages':page_count,'qqqm_orders':len(qqqm_orders),
            'unaccounted_orders':0, '_verified_order_rows':qqqm_orders}

def main():
    p=argparse.ArgumentParser(description='QQQM live account preflight (orders disabled)')
    p.add_argument('--live-check',action='store_true',help='Query real Kiwoom account, read-only')
    p.add_argument('--initialize-order-journal',action='store_true',help='After successful live checks, initialize separate durable intent journal (NO ORDERS)')
    p.add_argument('--trade',action='store_true',help='V270 실행기 DRY-RUN (주문 전송 없음)')
    p.add_argument('--trade-live',action='store_true',help='V270 실행기 실주문 (ARM 토큰 + order_spec.verified 필요)')
    p.add_argument('--inspect-balance',action='store_true',help='QQQM 잔고 행 필드 출력')
    p.add_argument('--config',default=str(Path.home()/'stock_quant/runner_config_v270.json'))
    args=p.parse_args()
    if args.trade or args.trade_live or args.inspect_balance:
        import kiwoom_io_v270
        flag='--live' if args.trade_live else ('--inspect' if args.inspect_balance else None)
        sys.argv=[sys.argv[0],'--config',args.config]+([flag] if flag else [])
        return kiwoom_io_v270.main()
    if not args.live_check:
        p.error('Specify --live-check, --trade or --trade-live')
    try:
        from kiwoom.core.runtime import get_client
        from kiwoom_cli.commands.mapped import get_implemented_command
        definition=get_implemented_command('overseas accounts','orders-by-period')
        if (definition.api_id,definition.path,definition.method)!=(API_ID,PATH,'POST'):
            raise Blocked('API_MAPPING_CHANGED')
        if getattr(definition,'safety_policy',None) not in (None,'account_read'):
            raise Blocked('UNEXPECTED_SAFETY_POLICY')
        client=get_client(profile=PROFILE)
        # Date window is a *historical* broker read, not a statement of current holdings.
        pages=[]; seen=set(); rows=[]
        for resp in client.iterate_pages(api_id=API_ID,path=PATH,method='POST',
                     body={'strt_dt':'20261105','end_dt':'20261105'},max_pages=0):
            if len(pages)>=100: raise Blocked('PAGE_LIMIT')
            b=resp.body
            if not isinstance(b,dict) or str(b.get('return_code'))!='0': raise Blocked('BROKER_RESPONSE_ERROR')
            batch=b.get('result_list')
            if not isinstance(batch,list): raise Blocked('MISSING_ORDER_LIST')
            cont=resp.continuation
            if pages and not pages[-1]['has_next']: raise Blocked('UNEXPECTED_EXTRA_PAGE')
            if cont.has_next:
                key=cont.next_key
                if not key or key in seen: raise Blocked('CURSOR_INVALID_OR_REPEATED')
                seen.add(key)
            pages.append({'number':len(pages)+1,'rows':len(batch),'has_next':bool(cont.has_next)})
            rows.extend(batch)
        if not pages or pages[-1]['has_next']: raise Blocked('INCOMPLETE_HISTORY')
        found=[r for r in rows if isinstance(r,dict) and str(r.get('ord_no','')).strip()==HIST_ORDER]
        if len(found)!=1: raise Blocked('HISTORICAL_ORDER_NOT_UNIQUE')
        r=found[0]
        if r.get('stk_cd')!='QQQM' or r.get('slby_tp_nm')!='매수' or Decimal(str(r.get('cntr_qty','-1')))!=1 or Decimal(str(r.get('cntr_uv','-1')))!=Decimal('276.73'):
            raise Blocked('HISTORICAL_FILL_MISMATCH')
        current = current_broker_and_ledger()
        recovery = audit_broker_qqqm_history(client)
        verified_rows = recovery.pop('_verified_order_rows')
        from position_accounting_v147 import project, AccountingBlocked
        try:
            position_v147 = project(verified_rows)
        except AccountingBlocked as exc:
            raise Blocked('POSITION_V147_' + str(exc))
        if position_v147['strategy_qqqm_shares'] != current['broker_qqqm_shares']:
            raise Blocked('POSITION_V147_BROKER_BALANCE_MISMATCH')
        from fill_audit_v146 import verify_initial_execution, FillAuditBlocked
        try:
            daily_fill_audit = verify_initial_execution(PROFILE)
        except FillAuditBlocked as exc:
            raise Blocked('FILL_AUDIT_V146_' + str(exc))
        from order_journal_v144 import initialize, status as journal_status, JournalBlocked
        journal_path = Path.home() / 'stock_quant/qqqm_live_integration/state/qqqm_intents_v144.sqlite3'
        if args.initialize_order_journal:
            journal = initialize(journal_path)
        else:
            try:
                journal = journal_status(journal_path)
            except JournalBlocked:
                journal = {'journal_initialized':False, 'unresolved_count':None}
        from recovery_v145 import reconcile as reconcile_recovery, RecoveryBlocked
        if journal.get('journal_initialized'):
            try:
                recovery_gate = reconcile_recovery(journal_path, verified_rows)
            except RecoveryBlocked as exc:
                raise Blocked('RECOVERY_V145_' + str(exc))
        else:
            recovery_gate = {'status':'JOURNAL_NOT_INITIALIZED','recovery_verified':False,'live_order_eligible':False}
        from attribution_v148 import audit as audit_attribution, AttributionBlocked
        try:
            attribution_v148 = audit_attribution(journal_path, verified_rows) if journal.get('journal_initialized') else {
                'status':'JOURNAL_NOT_INITIALIZED', 'live_order_eligible':False}
        except AttributionBlocked as exc:
            raise Blocked('ATTRIBUTION_V148_' + str(exc))
        if journal.get('unresolved_count') not in (0, None):
            raise Blocked('UNRESOLVED_DURABLE_INTENTS_REQUIRE_BROKER_RECOVERY')
        from ack_recovery_v149 import audit_protocol
        ack_protocol_v149 = audit_protocol()
        from strategy_rules_v150 import audit as strategy_rules_audit
        strategy_rules_v150 = strategy_rules_audit()
        from buy_scheduler_v151 import audit as buy_scheduler_audit
        buy_scheduler_v151 = buy_scheduler_audit()
        from broker_preflight_v152 import audit as broker_preflight_audit
        broker_preflight_v152 = broker_preflight_audit()
        from broker_preflight_v153 import audit as broker_preflight_v153_audit
        from broker_preflight_v152 import run_cli as broker_read_only_cli
        broker_preflight_v153 = broker_preflight_v153_audit(broker_read_only_cli)
        from broker_capacity_v154 import audit as broker_capacity_v154_audit
        broker_capacity_v154 = broker_capacity_v154_audit(broker_preflight_v153)
        from broker_orderable_v155 import audit as broker_orderable_v155_audit
        broker_orderable_v155 = broker_orderable_v155_audit(broker_read_only_cli, position_v147, broker_preflight_v153)
        from cash_provenance_v156 import audit as cash_provenance_v156_audit
        cash_provenance_v156 = cash_provenance_v156_audit(broker_read_only_cli, broker_orderable_v155)
        from dynamic_recovery_v157 import audit as audit_dynamic_v157, RecoveryBlocked as DynamicRecoveryBlocked
        try:
            dynamic_recovery_v157 = audit_dynamic_v157(
                verified_rows, current['broker_qqqm_shares'],
                current['strategy_qqqm_shares'], current['order_journal_row_count'])
        except DynamicRecoveryBlocked as exc:
            raise Blocked('DYNAMIC_RECOVERY_V157_' + str(exc))
        from journal_recovery_v158 import audit as journal_recovery_audit, RecoveryBlocked as JournalRecoveryBlocked
        try:
            journal_recovery_v158 = journal_recovery_audit(journal_path, verified_rows)
        except JournalRecoveryBlocked as exc:
            raise Blocked('JOURNAL_RECOVERY_V158_' + str(exc))
        from execution_audit_v159 import audit as execution_audit_v159_audit, ExecutionAuditBlocked
        daily_payload, daily_error = broker_read_only_cli([
            'overseas','accounts','order-fills-daily','--date','20261105',
            '--order','order-asc','--side','all','--exchange','NASDAQ',
            '--code','QQQM','--pages','0'])
        if daily_error:
            raise Blocked('EXECUTION_AUDIT_V159_DAILY_QUERY_' + daily_error)
        try:
            execution_audit_v159 = execution_audit_v159_audit(daily_payload, verified_rows)
        except ExecutionAuditBlocked as exc:
            raise Blocked('EXECUTION_AUDIT_V159_' + str(exc))
        from cumulative_replay_v160 import audit_initial as audit_cumulative_v160, ReplayBlocked
        try:
            cumulative_replay_v160 = audit_cumulative_v160(daily_payload, verified_rows)
        except ReplayBlocked as exc:
            raise Blocked('CUMULATIVE_REPLAY_V160_' + str(exc))
        from durable_checkpoint_v161 import audit_initial as audit_checkpoint_v161, CheckpointBlocked
        try:
            durable_checkpoint_v161 = audit_checkpoint_v161(cumulative_replay_v160)
        except CheckpointBlocked as exc:
            raise Blocked('DURABLE_CHECKPOINT_V161_' + str(exc))
        from restart_integration_v162 import audit as audit_restart_v162, IntegrationBlocked
        try:
            restart_integration_v162 = audit_restart_v162(journal_path, None, verified_rows)
        except IntegrationBlocked as exc:
            raise Blocked('RESTART_INTEGRATION_V162_' + str(exc))
        from checkpoint_diagnostics_v163 import audit as audit_checkpoint_diagnostics_v163
        checkpoint_diagnostics_v163 = audit_checkpoint_diagnostics_v163(
            journal_path, Path.home() / 'stock_quant/qqqm_live_integration/state/qqqm_checkpoints_v161.sqlite3')
        from bootstrap_rehearsal_v164 import audit as audit_bootstrap_v164, RehearsalBlocked
        try:
            bootstrap_rehearsal_v164 = audit_bootstrap_v164(cumulative_replay_v160, checkpoint_diagnostics_v163)
        except RehearsalBlocked as exc:
            raise Blocked('BOOTSTRAP_REHEARSAL_V164_' + str(exc))
        from bootstrap_preflight_v165 import audit as audit_bootstrap_preflight_v165
        bootstrap_preflight_v165 = audit_bootstrap_preflight_v165(
            current, recovery, cumulative_replay_v160, journal_recovery_v158,
            checkpoint_diagnostics_v163, bootstrap_rehearsal_v164)
        if not bootstrap_preflight_v165['preflight_conditions_passed']:
            raise Blocked('BOOTSTRAP_PREFLIGHT_V165_' + ','.join(bootstrap_preflight_v165['blocking_reasons']))
        from backup_readiness_v166 import audit as audit_backup_readiness_v166
        backup_readiness_v166 = audit_backup_readiness_v166(
            bootstrap_preflight_v165,
            Path.home() / 'stock_quant/quant_common_v55/state/qqqm_strategy.sqlite3',
            journal_path,
            Path.home() / 'stock_quant/qqqm_live_integration/state/qqqm_checkpoints_v161.sqlite3',
            Path.home() / 'stock_quant/qqqm_live_integration/backups/pre_bootstrap_v166')
        from online_backup_v167 import inspect as inspect_online_backup_v167
        online_backup_v167 = inspect_online_backup_v167(
            Path.home() / 'stock_quant/quant_common_v55/state/qqqm_strategy.sqlite3',
            journal_path,
            Path.home() / 'stock_quant/qqqm_live_integration/state/qqqm_checkpoints_v161.sqlite3',
            Path.home() / 'stock_quant/qqqm_live_integration/backups/pre_bootstrap_v167')
        if not backup_readiness_v166['backup_readiness_conditions_passed']:
            raise Blocked('BACKUP_READINESS_V166_' + ','.join(backup_readiness_v166['blocking_reasons']))
        if journal_recovery_v158['unresolved_issue_count']:
            raise Blocked('JOURNAL_RECOVERY_V158_UNRESOLVED_BROKER_OR_JOURNAL_ISSUES')
        result={'status':'CURRENT_BROKER_LEDGER_RECONCILED_READ_ONLY',
                'broker_profile':PROFILE,'historical_order':HIST_ORDER,
                'historical_fill_qty':1,'historical_fill_price_usd':'276.73',
                'pages':pages,'checked_at_ny':datetime.now(ZoneInfo('America/New_York')).isoformat(),
                'current_sources':current,'broker_history_recovery':recovery,
                'durable_order_journal':journal, 'restart_recovery_v145':recovery_gate,
                'daily_fill_audit_v146':daily_fill_audit,
                'dynamic_position_v147':position_v147,
                'order_attribution_v148':attribution_v148,
                'ack_protocol_v149':ack_protocol_v149,
                'strategy_rules_v150':strategy_rules_v150,
                'buy_scheduler_v151':buy_scheduler_v151,
                'broker_preflight_v152':broker_preflight_v152,
                'broker_preflight_v153':broker_preflight_v153,
                'broker_capacity_v154':broker_capacity_v154,
                'broker_orderable_v155':broker_orderable_v155,
                'cash_provenance_v156':cash_provenance_v156,
                'dynamic_recovery_v157':dynamic_recovery_v157,
                'journal_recovery_v158':journal_recovery_v158,
                'execution_audit_v159':execution_audit_v159,
                'cumulative_replay_v160':cumulative_replay_v160,
                'durable_checkpoint_v161':durable_checkpoint_v161,
                'restart_integration_v162':restart_integration_v162,
                'checkpoint_diagnostics_v163':checkpoint_diagnostics_v163,
                'bootstrap_rehearsal_v164':bootstrap_rehearsal_v164,
                'bootstrap_preflight_v165':bootstrap_preflight_v165,
                'backup_readiness_v166':backup_readiness_v166,
                'online_backup_v167':online_backup_v167,
                'current_holdings_verified':True,'open_orders_verified':True,
                'strategy_ledger_verified':True,'live_orders_enabled':False,
                'broker_orders_sent':0,'ledger_mutated':False,
                'next_required':'V167 online backup available only via separate explicit command; verify backup and restoration report before checkpoint; orders disabled'}
        print(json.dumps(result,ensure_ascii=False,indent=2))
    except Exception as exc:
        print(json.dumps({'status':'LIVE_CHECK_BLOCKED','reason':str(exc),
            'live_orders_enabled':False,'broker_orders_sent':0,'ledger_mutated':False},ensure_ascii=False,indent=2))
        sys.exit(2)

if __name__=='__main__':main()
