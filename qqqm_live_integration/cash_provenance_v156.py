"""V156: broker cash-source reconciliation diagnostics, strictly read-only.
No cash figure is asserted to be settled; no order routing.
"""
from decimal import Decimal, InvalidOperation

SAFE_KEYS = ('crnc_code','fc_entra','fc_pymn_alowa','fc_ord_alowa',
             'ord_alowa','ord_alowa_100','pred_rebuy_alowa_100',
             'tdy_rebuy_alowa_100','fc_uncl_amt','krw_ord_rqst_yn')

def amount(v):
    try:
        n=Decimal(str(v).replace(',','').strip())
        return n if n.is_finite() and n>=0 else None
    except (ValueError, TypeError, InvalidOperation):
        return None

def inspect(cash, detail, orderable):
    rows=cash.get('result_list') if isinstance(cash,dict) and str(cash.get('return_code'))=='0' else None
    usd=[r for r in rows if isinstance(r,dict) and r.get('crnc_code')=='USD'] if isinstance(rows,list) else []
    if len(usd)!=1:
        return {'status':'CASH_SOURCE_UNVERIFIED','reason':'USD_CASH_ROW_NOT_UNIQUE','cash_source_verified':False}
    row=usd[0]
    deposit=amount(row.get('fc_entra'))
    ordinary=amount(row.get('fc_ord_alowa'))
    reported=amount(orderable.get('ord_alowa_100')) if isinstance(orderable,dict) else None
    predicted=amount(orderable.get('pred_rebuy_alowa_100')) if isinstance(orderable,dict) else None
    orderable_deposit=amount(orderable.get('fc_entra')) if isinstance(orderable,dict) else None
    exact_match=(None not in (deposit,ordinary,reported,predicted,orderable_deposit)
                 and reported==deposit+predicted and deposit==orderable_deposit)
    detail_ok=isinstance(detail,dict) and str(detail.get('return_code'))=='0'
    # Only field names, not unreviewed account values, are included in diagnostics.
    return {'status':'CASH_COMPONENTS_RECONCILED_READ_ONLY' if exact_match else 'CASH_COMPONENTS_NOT_RECONCILED',
            'usd_deposit_usd':str(deposit) if deposit is not None else None,
            'ordinary_orderable_usd':str(ordinary) if ordinary is not None else None,
            'orderable_100_usd':str(reported) if reported is not None else None,
            'predicted_rebuy_100_usd':str(predicted) if predicted is not None else None,
            'reported_components_arithmetic_match':bool(exact_match),
            'cash_detail_query_success':detail_ok,
            'cash_detail_top_level_field_names':sorted(detail.keys())[:80] if detail_ok else [],
            'cash_detail_result_list_row_count':len(detail['result_list']) if detail_ok and isinstance(detail.get('result_list'),list) else None,
            'cash_source_verified':False,
            'settled_cash_verified':False,
            'reason':'REBUY_COMPONENT_NOT_PROOF_OF_SETTLEMENT_OR_SAME_DAY_TRADING_PERMISSION'}

def audit(run_cli, orderable_report):
    cash, cash_error=run_cli(['overseas','accounts','cash'])
    detail, detail_error=run_cli(['overseas','accounts','cash-detail'])
    q=orderable_report.get('queries',{}) if isinstance(orderable_report,dict) else {}
    # Require both A and B orderable results to agree on funding fields.
    a=q.get('A_LOC_reference_only',{})
    b=q.get('B_limit',{})
    consistent=all(a.get(k)==b.get(k) and a.get(k) is not None for k in
                   ('orderable_amount_100_usd','pred_rebuy_amount_100_usd','usd_deposit_usd'))
    broker_orderable={'ord_alowa_100':b.get('orderable_amount_100_usd'),
                      'pred_rebuy_alowa_100':b.get('pred_rebuy_amount_100_usd'),
                      'fc_entra':b.get('usd_deposit_usd')} if consistent else {}
    result=inspect(cash,detail,broker_orderable)
    return {'status':'BROKER_V156_CASH_PROVENANCE_READ_ONLY',
            'cash_query_success':cash_error is None,
            'cash_detail_query_error':detail_error,
            'orderable_a_b_funding_fields_match':consistent,
            **result,
            'loc_acceptance_verified':False,'ack_authenticated':False,
            'live_order_eligible':False,'order_transport_connected':False,'broker_orders_sent':0}
