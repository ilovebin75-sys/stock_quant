"""V154: read-only conservative cash comparison and local CLI capability discovery.
No orderable-quantity call is guessed or sent. No broker order transmission.
"""
from decimal import Decimal, InvalidOperation
import shutil
import subprocess


def dec(v):
    try:
        d = Decimal(str(v))
        return d if d.is_finite() and d >= 0 else None
    except (TypeError, ValueError, InvalidOperation):
        return None


def cash_reference(cash, quote):
    dep = dec(cash.get('usd_deposit_reported'))
    payment = dec(cash.get('usd_payment_allowed_reported'))
    reported = dec(cash.get('usd_orderable_reported'))
    price = dec(quote.get('last_price_magnitude_usd'))
    if price == 0:
        price = None
    # Not an orderability determination: no pending cash movements, FX conversion,
    # fees, or stock-specific margin data are authenticated here.
    reference = min(dep, payment) if dep is not None and payment is not None else None
    return {
        'usd_deposit_reported':str(dep) if dep is not None else None,
        'usd_payment_allowed_reported':str(payment) if payment is not None else None,
        'usd_orderable_reported':str(reported) if reported is not None else None,
        'cash_only_reference_usd':str(reference) if reference is not None else None,
        'qqqm_last_reference_usd':str(price) if price is not None else None,
        'reference_cash_less_than_last_price':reference < price if reference is not None and price is not None else None,
        'stock_orderable_qty_verified':False,
        'margin_100_percent_verified':False,
        'buy_eligibility_verified':False,
        'reason':'STOCK_SPECIFIC_ORDERABLE_QTY_AND_MARGIN_REQUIRE_BROKER_VERIFICATION',
    }


def cli_capabilities():
    exe = shutil.which('kiwoomcli')
    if not exe:
        return {'help_query_success':False,'reason':'KIWOOMCLI_NOT_ON_PATH'}
    # --help only. Do not probe an undocumented orderable command against live account.
    try:
        p = subprocess.run([exe,'overseas','accounts','--help'],capture_output=True,text=True,timeout=12,check=False)
    except (OSError,subprocess.TimeoutExpired):
        return {'help_query_success':False,'reason':'LOCAL_HELP_UNAVAILABLE'}
    if p.returncode != 0:
        return {'help_query_success':False,'reason':'LOCAL_HELP_NONZERO_EXIT'}
    lines = (p.stdout or '').splitlines()
    hints = [s.strip()[:180] for s in lines if any(t in s.lower() for t in ('orderable','buying-power','margin','order-qty','orderable-quantity','주문가능','증거금'))]
    return {'help_query_success':True,'candidate_help_lines':hints[:12],
            'orderable_api_verified':False,'reason':'HELP_TEXT_IS_NOT_BROKER_MARGIN_VERIFICATION'}


def audit(preflight):
    return {'status':'BROKER_V154_CASH_CAPACITY_AND_CLI_DISCOVERY_READ_ONLY',
            'cash_reference':cash_reference(preflight.get('cash',{}),preflight.get('quote',{})),
            'cli_capabilities':cli_capabilities(),
            'broker_orderable_qty_verified':False,'loc_acceptance_verified':False,
            'order_transport_connected':False,'live_order_eligible':False,'broker_orders_sent':0}
