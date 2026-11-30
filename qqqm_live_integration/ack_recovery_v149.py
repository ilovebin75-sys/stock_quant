"""Fail-closed order ACK protocol and durable recovery primitives.

No network calls, no orders, no automatic retry. ACK shape is deliberately
unconfigured until a real, redacted Kiwoom order response is verified.
"""
from datetime import datetime, timezone
from pathlib import Path
import sqlite3

class AckBlocked(Exception):
    pass

TERMINAL = {'FILLED','CANCELLED','REJECTED','RECONCILED'}
UNRESOLVED = {'RESERVED','ACKED','UNKNOWN','PARTIAL'}


def parse_ack(response, *, verified_order_number_field=None):
    """Never infer broker acceptance from HTTP success or return_code alone."""
    if not isinstance(response, dict):
        raise AckBlocked('ACK_RESPONSE_NOT_OBJECT')
    if verified_order_number_field is None:
        raise AckBlocked('ACK_SCHEMA_NOT_AUTHENTICATED')
    # This is intentionally not wired to the live application. The caller must
    # separately establish the broker API contract and match an actual order.
    if verified_order_number_field not in response:
        raise AckBlocked('ACK_ORDER_NUMBER_MISSING')
    number = response[verified_order_number_field]
    if not isinstance(number, str) or not number.isdigit() or len(number) < 5:
        raise AckBlocked('ACK_ORDER_NUMBER_INVALID')
    if str(response.get('return_code')) != '0':
        raise AckBlocked('ACK_BROKER_REJECTED')
    return number


def mark_unknown(path, intent_key):
    """Fail closed on timeout/transport uncertainty; never permit automatic retry.

    Only RESERVED or ACKED intents can become UNKNOWN. A confirmed terminal
    intent cannot be reopened. This does not imply the order was rejected.
    """
    if not intent_key or not isinstance(intent_key, str):
        raise AckBlocked('INTENT_KEY_INVALID')
    p = Path(path)
    if not p.is_file():
        raise AckBlocked('JOURNAL_NOT_INITIALIZED')
    con = sqlite3.connect(p, timeout=10, isolation_level=None)
    try:
        con.execute('PRAGMA busy_timeout=10000')
        con.execute('PRAGMA synchronous=FULL')
        con.execute('BEGIN IMMEDIATE')
        row = con.execute('SELECT state FROM intents WHERE intent_key=?', (intent_key,)).fetchone()
        if row is None or row[0] not in ('RESERVED','ACKED'):
            raise AckBlocked('INTENT_NOT_TRANSITIONABLE')
        now = datetime.now(timezone.utc).isoformat()
        con.execute('UPDATE intents SET state=?,updated_utc=? WHERE intent_key=?', ('UNKNOWN',now,intent_key))
        con.execute('COMMIT')
    except Exception:
        if con.in_transaction:
            con.execute('ROLLBACK')
        raise
    finally:
        con.close()


def audit_protocol():
    """Read-only statement of capabilities; never asserts a live ACK occurred."""
    try:
        parse_ack({'return_code': 0, 'ord_no': '000012345'})
    except AckBlocked as exc:
        if str(exc) != 'ACK_SCHEMA_NOT_AUTHENTICATED':
            raise
    else:
        raise AckBlocked('UNVERIFIED_ACK_UNEXPECTEDLY_ACCEPTED')
    return {
        'status':'FAIL_CLOSED_ACK_PROTOCOL_READY_NO_LIVE_ACK',
        'unverified_ack_rejected':True,
        'ack_schema_authenticated':False,
        'live_ack_observed':False,
        'unknown_order_auto_retry_allowed':False,
        'live_order_eligible':False,
    }
