"""V155: real read-only ust31490 orderable quantity diagnostics; NEVER place orders."""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

FIELDS = ('stk_profa_rt','profa_rt','aplc_rt')

def money(value):
    try:
        n=Decimal(str(value).replace(',','').strip())
        return n if n.is_finite() and n >= 0 else None
    except (InvalidOperation, ValueError, TypeError):
        return None

def count(value):
    n=money(value)
    return int(n) if n is not None and n == n.to_integral_value() else None

def parse(payload, price):
    result={'query_success':False,'margin_100_percent_verified':False,'orderable_qty_100_verified':False,
            'buy_eligibility_verified':False,'reference_price_usd':str(price)}
    if not isinstance(payload,dict) or str(payload.get('return_code'))!='0':
        return {**result,'reason':'BROKER_RESPONSE_NOT_SUCCESS'}
    rates={k:str(payload.get(k,'')).strip() for k in FIELDS}
    qty=count(payload.get('ord_alowq_100'))
    amt=money(payload.get('ord_alowa_100'))
    ordinary=money(payload.get('ord_alowa'))
    dep=money(payload.get('fc_entra'))
    pred=money(payload.get('pred_rebuy_alowa_100'))
    margin_ok=all(v=='100%' for v in rates.values())
    quantity_ok=qty is not None and amt is not None
    # Quantity is a broker-reported snapshot, not a promise of settled-cash eligibility.
    return {**result,'query_success':True,'margin_rates':rates,
            'margin_100_percent_verified':margin_ok,
            'orderable_qty_100':qty,'orderable_amount_100_usd':str(amt) if amt is not None else None,
            'ordinary_orderable_usd':str(ordinary) if ordinary is not None else None,
            'usd_deposit_usd':str(dep) if dep is not None else None,
            'pred_rebuy_amount_100_usd':str(pred) if pred is not None else None,
            'orderable_qty_100_verified':bool(margin_ok and quantity_ok),
            'one_share_reported_orderable':bool(margin_ok and quantity_ok and qty>=1),
            'settled_cash_one_share_sufficient':dep >= price if dep is not None else None,
            'reason':'BROKER_ORDERABLE_QUANTITY_IS_NOT_SETTLED_CASH_OR_LIVE_ORDER_AUTHORIZATION'}

def audit(run_cli, position, preflight):
    avg=money(position.get('strategy_average_cost_usd'))
    quote=money(preflight.get('quote',{}).get('last_price_magnitude_usd'))
    prices={}
    if avg is not None and avg>1:
        prices['B_limit']=(avg-Decimal('1')).quantize(Decimal('.01'),rounding=ROUND_HALF_UP)
    if quote is not None and quote>0:
        prices['A_LOC_reference_only']=(quote*Decimal('1.10')).quantize(Decimal('.01'),rounding=ROUND_HALF_UP)
    results={}
    for label,price in prices.items():
        payload,error=run_cli(['overseas','orders','orderable-quantity','--exchange','NASDAQ','--code','QQQM','--price',str(price)])
        results[label]={**parse(payload,price),'query_error':error}
    return {'status':'BROKER_V155_STOCK_SPECIFIC_ORDERABLE_READ_ONLY',
            'api_id':'ust31490','queries':results,
            'all_queries_succeeded':len(results)==2 and all(v['query_success'] for v in results.values()),
            'all_margin_100_percent':len(results)==2 and all(v['margin_100_percent_verified'] for v in results.values()),
            'quote_freshness_verified':False,'loc_acceptance_verified':False,
            'settled_cash_source_verified':False,'order_transport_connected':False,
            'live_order_eligible':False,'broker_orders_sent':0,
            'reason':'QUOTE_FRESHNESS_LOC_ACK_PARTIAL_FILL_AND_CASH_SOURCE_STILL_UNVERIFIED'}
