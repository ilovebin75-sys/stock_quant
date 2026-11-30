"""Real Kiwoom read-only probes; no order submission or account mutation."""
import json
import re
import shutil
import subprocess
from datetime import datetime
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

PROFILE = 'quant_bin'

def positive(value):
    try:
        d = Decimal(str(value).replace(',', '').lstrip('+'))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return d if d.is_finite() and d > 0 else None

def run_cli(args):
    exe = shutil.which('kiwoomcli')
    if not exe:
        return None, 'KIWOOMCLI_NOT_ON_PATH'
    try:
        proc = subprocess.run([exe, *args, '--profile', PROFILE, '--format', 'json'],
                              capture_output=True, text=True, timeout=45, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None, 'QUERY_FAILED_OR_TIMEOUT'
    if proc.returncode != 0:
        return None, 'BROKER_CLI_NONZERO_EXIT'
    try:
        payload = json.loads(proc.stdout)
    except (ValueError, TypeError):
        return None, 'INVALID_JSON'
    if not isinstance(payload, dict) or str(payload.get('return_code')) != '0':
        return None, 'BROKER_RETURN_CODE_UNVERIFIED'
    return payload, None

def quote_audit(payload, now=None):
    """No numeric field is accepted as a live executable price without date validation."""
    now = now or datetime.now(ZoneInfo('America/New_York'))
    if payload is None:
        return {'query_success': False, 'market_price_verified': False}
    symbol = str(payload.get('stk_cd', '')).upper().strip()
    raw_date = str(payload.get('dt', '')).strip()
    ask = positive(payload.get('fpr_sel_bid'))
    bid = positive(payload.get('fpr_buy_bid'))
    quote_date_verified = bool(re.fullmatch(r'\d{8}', raw_date)) and raw_date == now.strftime('%Y%m%d')
    valid = symbol == 'QQQM' and quote_date_verified and ask is not None and bid is not None and ask >= bid
    # A date alone does not prove a fresh quote: no timestamp/age guarantee.
    return {'query_success': True, 'symbol_verified': symbol == 'QQQM',
            'quote_date_matches_ny': quote_date_verified,
            'positive_bid_ask': ask is not None and bid is not None,
            'bid_ask_not_crossed': ask is not None and bid is not None and ask >= bid,
            'quote_fields_present': sorted(k for k in ('stk_cd','dt','bid_tm','fpr_sel_bid','fpr_buy_bid','now_pric') if k in payload),
            'quote_snapshot_consistent': bool(valid),
            'market_price_verified': False, 'reason': 'FRESHNESS_AND_EXECUTABLE_REFERENCE_NOT_VERIFIED'}

def audit():
    cash, cash_err = run_cli(['overseas','accounts','cash'])
    quote, quote_err = run_cli(['overseas','quotes','info','--code','QQQM'])
    cash_fields = sorted(k for k in cash if re.search(r'cash|ord|poss|psbl|amt|usd|cur|crnc|buy', k, re.I)) if cash else []
    # No guessed cash field mapping or leverage/margin interpretation.
    return {'status':'REAL_BROKER_READ_ONLY_PREFLIGHT_NO_ORDER_TRANSPORT',
            'broker_profile':PROFILE,
            'cash':{'query_success':cash is not None,'query_error':cash_err,
                    'candidate_field_names':cash_fields,'cash_verified':False,
                    'reason':'ORDERABLE_USD_CASH_SCHEMA_AND_100_PERCENT_MARGIN_NOT_VERIFIED'},
            'quote':{**quote_audit(quote),'query_error':quote_err},
            'loc':{'broker_order_type_verified':False,
                   'reason':'CLI_ORDER_TYPE_LABEL_DOES_NOT_PROVE_LIVE_BROKER_ACCEPTANCE_OR_CUTOFF'},
            'order_transport_connected':False,'live_order_eligible':False,
            'broker_orders_sent':0}
