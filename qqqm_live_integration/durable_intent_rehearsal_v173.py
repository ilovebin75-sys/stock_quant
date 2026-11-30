#!/usr/bin/env python3
"""V173 offline durable intent rehearsal. No real journal or broker calls."""
import argparse
import json
import sqlite3
import tempfile
from pathlib import Path
from order_journal_v144 import initialize, reserve, status, JournalBlocked
from order_protocol_v172 import request, classify_ack


def run():
    a = request('BUY', 'A', 1, '304.71', 1, '20261111')
    b = request('BUY', 'B', 1, '275.73', 1, '20261111')
    with tempfile.TemporaryDirectory(prefix='qqqm_v173_isolated_') as tmp:
        db = Path(tmp) / 'synthetic_intents.sqlite3'
        initialize(db)
        assert status(db)['intent_count'] == 0
        key_a = reserve(db, trading_day='20261111', slot='A', side='BUY', qty=1)
        key_b = reserve(db, trading_day='20261111', slot='B', side='BUY', qty=1)
        assert key_a != key_b and a['intent_key'] != b['intent_key']
        blocked = False
        try:
            reserve(db, trading_day='20261111', slot='A', side='BUY', qty=1)
        except JournalBlocked as exc:
            blocked = str(exc) == 'DUPLICATE_INTENT_BLOCKED'
        assert blocked
        # Reopen the same database to simulate process restart.
        assert status(db)['intent_count'] == 2
        assert status(db)['unresolved_count'] == 2
        with sqlite3.connect(db) as con:
            states = dict(con.execute('SELECT slot,state FROM intents'))
        assert states == {'A': 'RESERVED', 'B': 'RESERVED'}
        unknown_ack = classify_ack(None, a['intent_key'])
        plausible_ack = classify_ack({'return_code': 0, 'ord_no': '12345678'}, a['intent_key'])
        assert unknown_ack['auto_retry_allowed'] is False
        assert plausible_ack['ack_authenticated'] is False
        assert plausible_ack['auto_retry_allowed'] is False
        assert status(db)['intent_count'] == 2
    return {
        'status': 'V173_ISOLATED_DURABLE_INTENT_RESTART_REHEARSAL_PASSED',
        'isolated_journal_initialized': True,
        'isolated_a_b_intents_reserved': True,
        'isolated_duplicate_reservation_blocked': True,
        'isolated_restart_preserved_pending_intents': True,
        'unknown_ack_auto_retry_blocked': True,
        'plausible_ack_still_unauthenticated': True,
        'v172_request_key_to_v144_journal_key_mapping_implemented': False,
        'real_durable_journal_integrated': False,
        'real_journal_written': False,
        'real_checkpoint_written': False,
        'broker_orders_sent': 0,
        'live_orders_enabled': False,
        'safe_to_enable_live_orders': False,
        'next_required': 'Unify request and journal intent keys; authenticated ACK and broker reconciliation; partial fills, settled cash, quote, LOC cutoff'
    }


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--rehearse-durable-intent-v173', action='store_true', required=True)
    p.parse_args()
    print(json.dumps(run(), indent=2, ensure_ascii=False))

if __name__ == '__main__':
    main()
