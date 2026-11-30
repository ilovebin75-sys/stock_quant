#!/usr/bin/env python3
"""V172 pure offline order request / ACK validation. NEVER sends broker orders."""
import argparse
import hashlib
import json
import re
from decimal import Decimal, InvalidOperation

STRATEGY = 'qqqm_ab_01'
ACK_KEYS = ('return_code', 'ord_no')


def request(side, leg, qty, price, cycle_day, trading_date):
    if side != 'BUY' or leg not in ('A', 'B'):
        raise ValueError('UNAUTHORIZED_SIDE_OR_LEG')
    if type(qty) is not int or qty != 1:
        raise ValueError('QTY_NOT_ONE')
    if type(cycle_day) is not int or not 1 <= cycle_day <= 40:
        raise ValueError('CYCLE_DAY_INVALID')
    if not re.fullmatch(r'20\d{6}', str(trading_date)):
        raise ValueError('TRADING_DATE_INVALID')
    try:
        p = Decimal(str(price))
    except (InvalidOperation, ValueError):
        raise ValueError('PRICE_INVALID')
    if not p.is_finite() or p <= 0 or p.as_tuple().exponent < -2:
        raise ValueError('PRICE_INVALID')
    # Not a permission to trade. Stable key prevents accidentally generating
    # a new identifier on retry; durable journal must enforce uniqueness later.
    payload = {'strategy_id': STRATEGY, 'symbol': 'QQQM', 'exchange': 'NASDAQ',
               'side': side, 'leg': leg, 'qty': qty, 'price_usd': f'{p:.2f}',
               'order_type': 'loc' if leg == 'A' else 'limit',
               'cycle_day': cycle_day, 'trading_date_ny': str(trading_date)}
    key = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    payload['intent_key'] = key
    return payload


def classify_ack(response, expected_intent_key, journal_state='PENDING_SEND'):
    """Offline parser. A plausible response is NOT authenticated broker ACK."""
    result = {'ack_schema_parseable': False, 'ack_authenticated': False,
              'broker_order_no': None, 'decision': 'BLOCK_MANUAL_RECONCILIATION',
              'auto_retry_allowed': False, 'safe_to_enable_live_orders': False}
    if journal_state not in ('PENDING_SEND', 'UNKNOWN', 'ACKED'):
        result['reason'] = 'UNKNOWN_JOURNAL_STATE'
        return result
    if not isinstance(expected_intent_key, str) or not re.fullmatch(r'[0-9a-f]{64}', expected_intent_key):
        result['reason'] = 'INVALID_INTENT_KEY'
        return result
    if not isinstance(response, dict):
        result['reason'] = 'MISSING_OR_NON_OBJECT_ACK'
        return result
    if not all(k in response for k in ACK_KEYS):
        result['reason'] = 'ACK_REQUIRED_FIELDS_MISSING'
        return result
    # Never accept arbitrary 'ord_no' without broker-authenticated source,
    # exact request correlation, and persisted journal transition.
    code = str(response['return_code'])
    order_no = str(response['ord_no'])
    if code not in ('0', '0000') or not re.fullmatch(r'\d{6,20}', order_no):
        result['reason'] = 'ACK_REJECTED_OR_MALFORMED'
        return result
    result['ack_schema_parseable'] = True
    result['broker_order_no'] = order_no
    result['reason'] = 'SCHEMA_ONLY_NO_AUTHENTICATED_SOURCE_OR_DURABLE_CORRELATION'
    return result


def audit():
    a = request('BUY', 'A', 1, '304.71', 1, '20261111')
    b = request('BUY', 'B', 1, '275.73', 1, '20261111')
    assert a['intent_key'] != b['intent_key']
    assert a == request('BUY', 'A', 1, '304.71', 1, '20261111')
    sample = classify_ack({'return_code': 0, 'ord_no': '000042873'}, a['intent_key'])
    return {'status': 'V172_OFFLINE_ORDER_PROTOCOL_FAIL_CLOSED_VERIFIED',
            'request_schema_verified': True, 'stable_intent_keys_verified': True,
            'buy_a_order_type': 'loc', 'buy_b_order_type': 'limit',
            'ack_schema_parseable': sample['ack_schema_parseable'],
            'ack_authenticated': False, 'durable_intent_journal_integrated': False,
            'broker_order_no_example_is_synthetic': True,
            'broker_transport_connected': False, 'broker_orders_sent': 0,
            'ledger_mutated': False, 'live_orders_enabled': False,
            'safe_to_enable_live_orders': False,
            'next_required': 'Authenticated ACK correlation and durable journal state transitions; execution-level fills, settled cash, fresh quote, LOC acceptance'}


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--audit-order-protocol-v172', required=True, action='store_true')
    p.parse_args()
    print(json.dumps(audit(), indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
