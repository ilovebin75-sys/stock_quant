"""Real-broker historical execution audit. No order submission or DB writes."""
import json
import shutil
import subprocess
from decimal import Decimal, InvalidOperation

class FillAuditBlocked(Exception):
    pass

def _decimal(row, field):
    try:
        n = Decimal(str(row[field]).strip())
    except (KeyError, InvalidOperation, ValueError, TypeError):
        raise FillAuditBlocked('FILL_' + field.upper() + '_INVALID')
    if not n.is_finite() or n < 0:
        raise FillAuditBlocked('FILL_' + field.upper() + '_INVALID')
    return n

def verify_initial_execution(profile='quant_bin'):
    exe = shutil.which('kiwoomcli')
    if not exe:
        raise FillAuditBlocked('KIWOOMCLI_NOT_FOUND')
    cmd = [exe, 'overseas', 'accounts', 'order-fills-daily',
           '--date', '20261105', '--order', 'order-asc', '--side', 'all',
           '--exchange', 'NASDAQ', '--code', 'QQQM', '--pages', '0',
           '--profile', profile, '--format', 'json']
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        raise FillAuditBlocked('DAILY_FILLS_TRANSPORT_FAILURE')
    if proc.returncode != 0:
        raise FillAuditBlocked('DAILY_FILLS_BROKER_QUERY_FAILED')
    try:
        payload = json.loads(proc.stdout)
    except (TypeError, ValueError):
        raise FillAuditBlocked('DAILY_FILLS_INVALID_JSON')
    if not isinstance(payload, dict) or str(payload.get('return_code')) != '0':
        raise FillAuditBlocked('DAILY_FILLS_API_ERROR')
    rows = payload.get('result_list')
    if not isinstance(rows, list):
        raise FillAuditBlocked('DAILY_FILLS_RESULT_LIST_MISSING')
    # Never silently accept unrelated QQQM orders or duplicates.
    matching = [r for r in rows if isinstance(r, dict) and str(r.get('ord_no','')).strip() == '000042873']
    if len(matching) != 1:
        raise FillAuditBlocked('INITIAL_FILL_NOT_UNIQUE_' + str(len(matching)))
    row = matching[0]
    if (str(row.get('stk_cd', '')).strip().upper() != 'QQQM'
        or str(row.get('slby_tp_nm', '')).strip() != '매수'
        or _decimal(row, 'cntr_qty') != 1
        or _decimal(row, 'cntr_uv') != Decimal('276.73')):
        raise FillAuditBlocked('INITIAL_FILL_MISMATCH')
    return {'status':'HISTORICAL_DAILY_FILL_MATCHED_READ_ONLY',
            'date':'20261105', 'order_no':'000042873',
            'fill_qty':1, 'fill_price_usd':'276.73',
            'matching_rows':1, 'live_order_eligible':False}
