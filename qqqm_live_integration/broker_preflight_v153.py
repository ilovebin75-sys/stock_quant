"""V153: conservative parsing of observed Kiwoom cash and quote schemas. Read-only."""
from decimal import Decimal, InvalidOperation
from datetime import datetime
from zoneinfo import ZoneInfo
import re


def amount(value):
    try:
        n = Decimal(str(value).replace(',', '').strip())
        return n if n.is_finite() and n >= 0 else None
    except (InvalidOperation, TypeError, ValueError):
        return None


def cash_audit(payload):
    rows = payload.get('result_list') if isinstance(payload, dict) and str(payload.get('return_code')) == '0' else None
    matches = [r for r in rows if isinstance(r, dict) and r.get('crnc_code') == 'USD'] if isinstance(rows, list) else []
    if len(matches) != 1:
        return {'query_success': isinstance(rows, list), 'cash_verified': False, 'reason': 'USD_CASH_ROW_NOT_UNIQUE'}
    row = matches[0]
    available = amount(row.get('fc_ord_alowa'))
    deposit = amount(row.get('fc_entra'))
    payment = amount(row.get('fc_pymn_alowa'))
    return {'query_success': True, 'usd_orderable_reported': str(available) if available is not None else None,
            'usd_deposit_reported': str(deposit) if deposit is not None else None,
            'usd_payment_allowed_reported': str(payment) if payment is not None else None,
            'cash_fields_parsed': all(x is not None for x in (available, deposit, payment)),
            'cash_verified': False, 'reason': 'BROKER_ORDERABLE_AMOUNT_NOT_PROOF_OF_100_PERCENT_CASH_MARGIN'}


def quote_audit(payload, now=None):
    now = now or datetime.now(ZoneInfo('America/New_York'))
    ok = isinstance(payload, dict) and str(payload.get('return_code')) == '0'
    symbol_ok = ok and payload.get('stk_cd') == 'QQQM' and payload.get('stex_tp') == 'ND' and payload.get('curr_unit') == 'USD'
    raw = str(payload.get('cur_prc', '')) if ok else ''
    try:
        last = abs(Decimal(raw))
        if not last.is_finite() or last <= 0: last = None
    except (InvalidOperation, ValueError):
        last = None
    # info endpoint supplies no reliable timestamp, and may not provide executable bid/ask.
    return {'query_success': ok, 'symbol_exchange_currency_verified': bool(symbol_ok),
            'last_price_magnitude_usd': str(last) if last is not None else None,
            'last_price_direction_sign': raw[:1] if raw[:1] in ('+', '-') else None,
            'quote_timestamp_available': False, 'executable_bid_ask_verified': False,
            'market_price_verified': False,
            'reason': 'QUOTE_INFO_HAS_NO_VERIFIED_FRESH_TIMESTAMP_OR_EXECUTABLE_ASK'}


def audit(run_cli):
    cash, cash_err = run_cli(['overseas','accounts','cash'])
    quote, quote_err = run_cli(['overseas','quotes','info','--exchange','NASDAQ','--code','QQQM'])
    return {'status':'REAL_BROKER_V153_SCHEMA_PARSED_READ_ONLY',
            'cash':{**cash_audit(cash), 'query_error':cash_err},
            'quote':{**quote_audit(quote), 'query_error':quote_err},
            'loc':{'broker_order_type_verified':False,'reason':'LIVE_LOC_ACCEPTANCE_AND_CUTOFF_UNVERIFIED'},
            'cash_100_percent_margin_verified':False,
            'order_transport_connected':False,'live_order_eligible':False,'broker_orders_sent':0}
