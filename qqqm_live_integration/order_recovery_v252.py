"""V252: offline broker order/fill reconciliation. No network or live DB."""

import json
from decimal import Decimal, InvalidOperation


class ReconcileError(Exception):
    pass


def integer(value, name):
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        raise ReconcileError(name + "_INVALID")

    if not d.is_finite() or d < 0 or d != d.to_integral_value():
        raise ReconcileError(name + "_INVALID")

    return int(d)


def reconcile(intent, broker_order, broker_fill):
    if not all(isinstance(x, dict) for x in
               (intent, broker_order, broker_fill)):
        raise ReconcileError("INVALID_RECORD")

    order_no = str(intent.get("broker_order_no", "")).strip()
    if not order_no:
        raise ReconcileError("BROKER_ORDER_NO_MISSING")

    if order_no == "000042873":
        raise ReconcileError("HISTORICAL_ORDER_NOT_NEW_INTENT")

    for row in (broker_order, broker_fill):
        if str(row.get("ord_no", "")).strip() != order_no:
            raise ReconcileError("ORDER_NO_MISMATCH")

        if str(row.get("stk_cd", "")).strip() != "QQQM":
            raise ReconcileError("SYMBOL_MISMATCH")

        if str(row.get("ord_dt", "")).strip() != str(
            intent.get("trading_day", "")
        ):
            raise ReconcileError("TRADING_DATE_MISMATCH")

    if intent.get("side") not in ("BUY", "SELL"):
        raise ReconcileError("SIDE_INVALID")

    expected_side = "매수" if intent["side"] == "BUY" else "매도"

    for row in (broker_order, broker_fill):
        if row.get("slby_tp_nm") != expected_side:
            raise ReconcileError("SIDE_MISMATCH")

    qty = integer(intent.get("qty"), "INTENT_QTY")
    order_qty = integer(broker_order.get("ord_qty"), "ORDER_QTY")
    fill_order_qty = integer(broker_fill.get("ord_qty"), "FILL_ORDER_QTY")
    filled = integer(broker_fill.get("cntr_qty"), "FILLED_QTY")
    order_filled = integer(broker_order.get("cntr_qty"), "ORDER_FILLED_QTY")

    if qty < 1 or qty != order_qty or qty != fill_order_qty:
        raise ReconcileError("ORDER_QUANTITY_MISMATCH")

    if filled != order_filled or filled > qty:
        raise ReconcileError("FILLED_QUANTITY_MISMATCH")

    remaining = integer(
        broker_order.get("ord_remnq"), "REMAINING_QTY"
    )
    cancelled = integer(
        broker_order.get("cncl_qty"), "CANCELLED_QTY"
    )

    if filled + remaining + cancelled != qty:
        raise ReconcileError("QUANTITY_CONSERVATION_FAILED")

    if filled == qty:
        state = "FILLED"
    elif filled > 0:
        state = "PARTIAL"
    elif remaining == qty:
        state = "ACKED"
    else:
        state = "UNKNOWN"

    # A plausible broker row is not sufficient to authenticate
    # an actual transport ACK or execution-level fills.
    return {
        "status": "RECONCILED_EVIDENCE_ONLY",
        "broker_order_no": order_no,
        "provisional_state": state,
        "filled_qty": filled,
        "remaining_qty": remaining,
        "cancelled_qty": cancelled,
        "authenticated_ack": False,
        "execution_level_fills_authenticated": False,
        "journal_updated": False,
        "auto_retry_allowed": False,
        "live_orders_enabled": False,
    }


def audit():
    intent = {
        "broker_order_no": "000099991",
        "trading_day": "20261111",
        "side": "BUY",
        "qty": 2,
    }

    order = {
        "ord_no": "000099991",
        "stk_cd": "QQQM",
        "ord_dt": "20261111",
        "slby_tp_nm": "매수",
        "ord_qty": "2",
        "cntr_qty": "1",
        "ord_remnq": "1",
        "cncl_qty": "0",
    }

    fill = dict(order)

    partial = reconcile(intent, order, fill)
    assert partial["provisional_state"] == "PARTIAL"
    assert partial["filled_qty"] == 1

    completed_order = dict(order, cntr_qty="2", ord_remnq="0")
    completed_fill = dict(fill, cntr_qty="2", ord_remnq="0")

    completed = reconcile(intent, completed_order, completed_fill)
    assert completed["provisional_state"] == "FILLED"

    duplicate_history_blocked = False
    try:
        reconcile(
            dict(intent, broker_order_no="000042873"),
            order,
            fill,
        )
    except ReconcileError as exc:
        duplicate_history_blocked = (
            str(exc) == "HISTORICAL_ORDER_NOT_NEW_INTENT"
        )

    assert duplicate_history_blocked

    return {
        "status": "V252_OFFLINE_RECOVERY_PASS",
        "partial_fill": partial,
        "completed_fill": completed,
        "historical_order_reuse_blocked": True,
        "broker_orders_sent": 0,
        "live_orders_enabled": False,
        "safe_to_enable_live_orders": False,
    }


if __name__ == "__main__":
    print(json.dumps(audit(), indent=2))
    print("V252_PASS")
