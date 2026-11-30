#!/usr/bin/env python3
"""V174: isolated, offline bridge between V172 request hash and V144 slot key.
No broker access, no real ledger/journal/checkpoint writes.
"""
import argparse
import json
import sqlite3
import tempfile
from pathlib import Path
from order_protocol_v172 import request
from order_journal_v144 import initialize, reserve, JournalBlocked

class BridgeBlocked(ValueError):
    pass

def journal_key_for(req):
    if not isinstance(req, dict) or req.get('strategy_id') != 'qqqm_ab_01' or req.get('symbol') != 'QQQM' or req.get('exchange') != 'NASDAQ':
        raise BridgeBlocked('UNAUTHORIZED_REQUEST')
    if req.get('side') != 'BUY' or req.get('leg') not in ('A','B') or req.get('qty') != 1:
        raise BridgeBlocked('UNAUTHORIZED_LEG_OR_QTY')
    canonical = request(req['side'], req['leg'], req['qty'], req.get('price_usd'), req.get('cycle_day'), req.get('trading_date_ny'))
    if req != canonical:
        raise BridgeBlocked('REQUEST_TAMPER_OR_KEY_MISMATCH')
    return f"qqqm_ab_01:{req['trading_date_ny']}:{req['leg']}"

def attach_bridge(con, req, key):
    """Only for an isolated SQLite database; never invoke against production."""
    con.execute('''CREATE TABLE IF NOT EXISTS request_key_bridge_v174 (
      request_key TEXT PRIMARY KEY, journal_key TEXT NOT NULL UNIQUE,
      canonical_request TEXT NOT NULL,
      FOREIGN KEY(journal_key) REFERENCES intents(intent_key))''')
    canonical = json.dumps(req, sort_keys=True, separators=(',', ':'))
    existing = con.execute('SELECT request_key, canonical_request FROM request_key_bridge_v174 WHERE journal_key=?', (key,)).fetchone()
    if existing:
        if existing != (req['intent_key'], canonical):
            raise BridgeBlocked('SLOT_ALREADY_MAPPED_TO_DIFFERENT_REQUEST')
        return 'EXISTING_IDENTICAL_MAPPING_NOOP'
    con.execute('INSERT INTO request_key_bridge_v174 VALUES (?,?,?)', (req['intent_key'],key,canonical))
    return 'MAPPING_CREATED'

def run():
    a = request('BUY','A',1,'304.71',1,'20261111')
    b = request('BUY','B',1,'275.73',1,'20261111')
    with tempfile.TemporaryDirectory(prefix='qqqm_v174_isolated_') as d:
        path = Path(d)/'isolated.sqlite3'
        initialize(path)
        outcomes=[]
        for req in (a,b):
            key = journal_key_for(req)
            reserved = reserve(path,trading_day=req['trading_date_ny'],slot=req['leg'],side=req['side'],qty=req['qty'])
            assert reserved == key
            with sqlite3.connect(path) as con:
                con.execute('PRAGMA foreign_keys=ON')
                outcomes.append(attach_bridge(con,req,key))
                outcomes.append(attach_bridge(con,req,key))
        changed = dict(a, price_usd='304.72')
        tamper_blocked=False
        try: journal_key_for(changed)
        except BridgeBlocked: tamper_blocked=True
        assert tamper_blocked
        changed_slot=request('BUY','A',1,'304.72',1,'20261111')
        collision_blocked=False
        try:
            with sqlite3.connect(path) as con:
                attach_bridge(con,changed_slot,journal_key_for(changed_slot))
        except BridgeBlocked: collision_blocked=True
        assert collision_blocked
        duplicate_reservation_blocked=False
        try: reserve(path,trading_day='20261111',slot='A',side='BUY',qty=1)
        except JournalBlocked: duplicate_reservation_blocked=True
        assert duplicate_reservation_blocked
        with sqlite3.connect(path) as con:
            assert con.execute('SELECT COUNT(*) FROM request_key_bridge_v174').fetchone()[0] == 2
            assert con.execute('SELECT COUNT(*) FROM intents').fetchone()[0] == 2
        with sqlite3.connect(path) as con:
            assert con.execute('SELECT COUNT(*) FROM request_key_bridge_v174').fetchone()[0] == 2
    return {'status':'V174_ISOLATED_INTENT_KEY_BRIDGE_VERIFIED',
        'v172_to_v144_mapping_verified':True,'canonical_request_integrity_verified':True,
        'same_slot_changed_price_blocked':collision_blocked,'tampered_request_blocked':tamper_blocked,
        'duplicate_reservation_blocked':duplicate_reservation_blocked,
        'isolated_restart_mapping_persisted':True,'real_durable_journal_integrated':False,
        'real_journal_written':False,'real_checkpoint_written':False,'broker_orders_sent':0,
        'live_orders_enabled':False,'safe_to_enable_live_orders':False,
        'next_required':'Read-only production compatibility audit; authenticated broker ACK/reconciliation, fills, settled cash, fresh quote and LOC cutoff'}

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--rehearse-intent-bridge-v174',action='store_true',required=True)
    p.parse_args()
    print(json.dumps(run(),ensure_ascii=False,indent=2))
if __name__=='__main__': main()
