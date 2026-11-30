#!/usr/bin/env python3
"""V180 offline ACK evidence and broker-order correlation rehearsal; never places orders."""
import argparse
import json
import sqlite3
import tempfile
from pathlib import Path
from order_protocol_v172 import request, classify_ack
from order_journal_v144 import initialize, reserve
from intent_bridge_v174 import attach_bridge, journal_key_for
from ack_journal_rehearsal_v179 import record_untrusted_ack

HISTORICAL_ORDER = '000042873'


def broker_candidate(req, rows, claimed_order_no):
    """Evidence-only check; a matching row is not authenticated transport ACK."""
    if not isinstance(rows, list) or not isinstance(claimed_order_no, str):
        return 'BROKER_ROWS_OR_ORDER_NUMBER_INVALID'
    matches = [r for r in rows if isinstance(r, dict) and str(r.get('ord_no', '')).strip() == claimed_order_no]
    if len(matches) != 1:
        return 'BROKER_ORDER_NOT_UNIQUELY_FOUND'
    row = matches[0]
    if claimed_order_no == HISTORICAL_ORDER:
        return 'HISTORICAL_INITIAL_POSITION_NOT_NEW_ACK'
    if (str(row.get('stk_cd', '')).strip() != req['symbol'] or
        str(row.get('ord_dt', '')).strip() != req['trading_date_ny'] or
        str(row.get('ord_qty', '')).strip().lstrip('0') != str(req['qty']) or
        str(row.get('slby_tp_nm', '')).strip() != '매수'):
        return 'BROKER_ORDER_ATTRIBUTES_MISMATCH'
    return 'BROKER_ROW_PLAUSIBLE_ACK_STILL_UNAUTHENTICATED'


def run():
    req = request('BUY', 'B', 1, '275.73', 1, '20261111')
    plausible = {'return_code': 0, 'ord_no': '000099991'}
    with tempfile.TemporaryDirectory(prefix='qqqm_v180_isolated_') as td:
        db = Path(td) / 'isolated.sqlite3'
        initialize(db)
        key = reserve(db, trading_day=req['trading_date_ny'], slot=req['leg'], side=req['side'], qty=req['qty'])
        assert key == journal_key_for(req)
        with sqlite3.connect(db) as con:
            con.execute('PRAGMA foreign_keys=ON')
            attach_bridge(con, req, key)
        parsed = classify_ack(plausible, req['intent_key'])
        assert parsed['ack_schema_parseable'] and not parsed['ack_authenticated']
        assert record_untrusted_ack(db, req, plausible) == 'PLAUSIBLE_ACK_UNAUTHENTICATED'
        cases = {
            'historical_order': broker_candidate(req, [{'ord_no': HISTORICAL_ORDER}], HISTORICAL_ORDER),
            'missing_order': broker_candidate(req, [], '000099991'),
            'duplicate_order': broker_candidate(req, [{'ord_no': '000099991'}] * 2, '000099991'),
            'wrong_symbol': broker_candidate(req, [{'ord_no': '000099991', 'stk_cd': 'TSLA', 'ord_dt': '20261111', 'ord_qty': '1', 'slby_tp_nm': '매수'}], '000099991'),
            'plausible_order': broker_candidate(req, [{'ord_no': '000099991', 'stk_cd': 'QQQM', 'ord_dt': '20261111', 'ord_qty': '000000000001', 'slby_tp_nm': '매수'}], '000099991'),
        }
        assert cases == {
            'historical_order': 'HISTORICAL_INITIAL_POSITION_NOT_NEW_ACK',
            'missing_order': 'BROKER_ORDER_NOT_UNIQUELY_FOUND',
            'duplicate_order': 'BROKER_ORDER_NOT_UNIQUELY_FOUND',
            'wrong_symbol': 'BROKER_ORDER_ATTRIBUTES_MISMATCH',
            'plausible_order': 'BROKER_ROW_PLAUSIBLE_ACK_STILL_UNAUTHENTICATED',
        }
        with sqlite3.connect(db) as con:
            assert con.execute('SELECT state FROM intents WHERE intent_key=?', (key,)).fetchone() == ('UNKNOWN',)
            assert con.execute('SELECT COUNT(*) FROM v179_ack_evidence').fetchone()[0] == 1
        with sqlite3.connect(db) as con:
            assert con.execute('SELECT state FROM intents WHERE intent_key=?', (key,)).fetchone() == ('UNKNOWN',)
    return {
        'status': 'V180_ISOLATED_ACK_BROKER_CORRELATION_FAIL_CLOSED_VERIFIED',
        'synthetic_broker_cases_verified': cases,
        'historical_order_not_treated_as_new_ack': True,
        'unverified_ack_remains_unknown_after_restart': True,
        'broker_ack_authenticated': False,
        'broker_transport_connected': False,
        'broker_orders_sent': 0,
        'real_journal_written': False,
        'real_checkpoint_written': False,
        'live_orders_enabled': False,
        'safe_to_enable_live_orders': False,
        'next_required': 'Real redacted order transport ACK and authoritative reconciliation; execution-level fills, settled cash, fresh executable quote, LOC cutoff',
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--rehearse-ack-reconcile-v180', action='store_true', required=True)
    parser.parse_args()
    print(json.dumps(run(), indent=2, ensure_ascii=False))

if __name__ == '__main__':
    main()
