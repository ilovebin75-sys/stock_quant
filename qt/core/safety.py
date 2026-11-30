"""공통 안전검사 (종목 무관). 전략 파일은 이걸 건드리지 않는다."""
import re
from datetime import datetime, timedelta
from decimal import Decimal, ROUND_CEILING
from pathlib import Path

from .common import Blocked, CENT, NY, dec


def arm_ok(token, ny_now):
    """당일 토큰 'I_ACCEPT_REAL_ORDERS_YYYYMMDD' 또는 기간 토큰 'I_ACCEPT_REAL_ORDERS_UNTIL_YYYYMMDD'(오늘~최대 31일)."""
    if not isinstance(token, str):
        return False
    today = ny_now.astimezone(NY).date()
    m = re.fullmatch(r"I_ACCEPT_REAL_ORDERS_(UNTIL_)?(\d{8})", token.strip())
    if not m:
        return False
    try:
        d = datetime.strptime(m.group(2), "%Y%m%d").date()
    except ValueError:
        return False
    if m.group(1):
        return today <= d <= today + timedelta(days=31)
    return d == today


def arm_status(token, ny_now):
    """토큰 상태. state: ok(기간 토큰) | daily(당일 토큰) | expired | none | invalid. days_left: 뉴욕 날짜 기준 남은 일수(오늘=0)."""
    if not token:
        return {"state": "none", "days_left": None, "until": None}
    today = ny_now.astimezone(NY).date()
    m = re.fullmatch(r"I_ACCEPT_REAL_ORDERS_(UNTIL_)?(\d{8})", str(token).strip())
    if not m:
        return {"state": "invalid", "days_left": None, "until": None}
    try:
        d = datetime.strptime(m.group(2), "%Y%m%d").date()
    except ValueError:
        return {"state": "invalid", "days_left": None, "until": None}
    if d < today:
        return {"state": "expired", "days_left": (d - today).days, "until": d.isoformat()}
    if m.group(1):
        if d > today + timedelta(days=31):
            return {"state": "invalid", "days_left": None, "until": d.isoformat()}   # 31일 초과: 프로그램이 인정하지 않음
        return {"state": "ok", "days_left": (d - today).days, "until": d.isoformat()}
    return {"state": "daily" if d == today else "invalid", "days_left": 0, "until": d.isoformat()}


def read_arm(g):
    import os
    v = os.environ.get("QQQM_LIVE_ARM")
    if v:
        return v.strip()
    f = Path(g.get("arm_file", "~/stock_quant/qqqm_arm.txt")).expanduser()
    return f.read_text().strip() if f.is_file() else None


def kill_switch_on(g):
    return Path(g.get("stop_file", "~/stock_quant/STOP")).expanduser().exists()


def validate_config(cfg):
    """활성 전략들의 종목이 겹치면 거부 (브로커 수량 대조가 종목 단위라 전략 간 공유 불가)."""
    seen = {}
    for sid, sc in cfg["strategies"].items():
        if not sc.get("enabled", False):
            continue
        sym = sc.get("symbol")
        if not sym:
            raise Blocked("STRATEGY_SYMBOL_MISSING_" + sid)
        if sym in seen:
            raise Blocked(f"DUPLICATE_SYMBOL_{sym}_IN_{seen[sym]}_AND_{sid}")
        seen[sym] = sid


def check_snapshot(strategy, snap, ledger, journal_rows, today, manual_open_ok=False):
    """브로커 상태 vs 장부. 하나라도 어긋나면 Blocked.
    manual_open_ok=True (설정 allow_manual_open_orders): 앱에서 직접 낸 미체결 주문이 있어도 멈추지 않는다
    → 키움 미체결 건수 >= 프로그램 미체결 건수, 매도가능수량 <= 기대값(앱 매도 주문이 수량을 묶음)이면 통과."""
    if snap.broker_qty != ledger["shares"]:
        raise Blocked(f"BROKER_LEDGER_QTY_MISMATCH_broker={snap.broker_qty}_ledger={ledger['shares']}")
    # 매도가능수량 = 보유수량 - 접수된(미체결) 매도 주문 수량. 대기 중인 매도 주문이 수량을 묶는 것이 정상이다.
    pending_sell = sum(it["qty"] - it["filled_qty"] for it in journal_rows
                       if it["side"] == "SELL" and it["state"] in ("ACKED", "PARTIAL"))
    expected = snap.broker_qty - pending_sell
    if (not (0 <= snap.broker_poss_qty <= expected)) if manual_open_ok else snap.broker_poss_qty != expected:
        raise Blocked(f"SELLABLE_QTY_MISMATCH_sellable={snap.broker_poss_qty}_expected={expected}_pending_sell={pending_sell}")
    if snap.broker_avg_cost is not None and ledger["shares"] > 0:
        if abs(snap.broker_avg_cost - ledger["avg_cost"]) / ledger["avg_cost"] > Decimal("0.01"):
            raise Blocked("BROKER_LEDGER_AVG_COST_DIVERGES_OVER_1PCT")
    if snap.quote_date != today or snap.cash_date != today:
        raise Blocked("QUOTE_OR_CASH_DATE_NOT_CURRENT_NY")
    if not (snap.bid > 0 and snap.ask >= snap.bid):
        raise Blocked("QUOTE_INVALID")
    mine = sum(1 for it in journal_rows if it["state"] in ("ACKED", "PARTIAL"))
    if (snap.open_orders < mine) if manual_open_ok else snap.open_orders != mine:
        raise Blocked(f"OPEN_ORDER_COUNT_MISMATCH_broker={snap.open_orders}_journal={mine}")


def check_unresolved(journal_rows, today):
    for it in journal_rows:
        if it["state"] in ("UNKNOWN", "RESERVED"):
            raise Blocked(f"UNRESOLVED_INTENT_{it['intent_key']}_{it['state']}_MANUAL_RECONCILE_REQUIRED")
        if it["state"] in ("ACKED", "PARTIAL") and it["trading_day"] != today:
            raise Blocked(f"STALE_OPEN_INTENT_{it['intent_key']}")


def projected_total_krw(plan, snap, sc, pending_buy_usd=Decimal("0")):
    """이 주문까지 포함한 예상 총 매입금액(원) = 현재 매입금액 + (접수된 매수 + 이 주문) x 환율.
    환율이나 현재 매입금액을 알 수 없으면 None."""
    fx = snap.fx_krw_per_usd
    if fx is None or fx <= 0:
        p = (sc.get("params") or {}).get("fx_krw_per_usd")
        fx = dec(p, "FX") if p else None
    if fx is None:
        return None
    if snap.broker_qty > 0:
        if snap.book_amount_krw is None:
            return None
        held = snap.book_amount_krw
    else:
        held = Decimal("0")
    return held + (pending_buy_usd + plan.price * plan.qty) * fx


def check_plan(plan, snap, cash_left, sc, g, shares=None, pending_buy_usd=Decimal("0")):
    """주문 1건 검사. 통과하면 None, 아니면 SKIPPED_* 사유 문자열."""
    if plan.side == "BUY" and plan.qty == 0 and str(plan.note).startswith("BUDGET_BELOW_ONE_SHARE"):
        return "SKIPPED_BUDGET_BELOW_ONE_SHARE"                    # 예산으로 1주도 못 삼 (정상 건너뜀, 아침 리포트 안내)
    if type(plan.qty) is not int or plan.qty < 1 or plan.price <= 0:
        return "SKIPPED_INVALID_PLAN"
    if plan.side == "SELL":
        if shares is None or plan.qty > shares or plan.qty > snap.broker_poss_qty:
            return "SKIPPED_SELL_QTY_EXCEEDS_HOLDINGS"           # 장부 수량과 키움 매도가능수량을 모두 넘지 못함
        return None
    if plan.side != "BUY":
        return "SKIPPED_INVALID_SIDE"
    if plan.price * plan.qty > dec(sc.get("max_order_notional_usd", "0"), "CAP"):
        return "SKIPPED_OVER_NOTIONAL_CAP"
    # 호가 x 배율 상한도 센트 단위로 올림해서 비교한다 (전략이 센트로 반올림한 가격이 상한과 같은 배율일 때 반올림 오차로 막히지 않게)
    limit = (snap.ask * dec(g.get("max_buy_premium", "1.15"), "PREMIUM")).quantize(CENT, rounding=ROUND_CEILING)
    if plan.price > limit:
        return "SKIPPED_PRICE_ABOVE_QUOTE_PREMIUM"
    total_cap = sc.get("max_total_invested_krw")                   # 종목별 총 매입금액 한도(원). 평가금액은 한도와 무관
    if total_cap:
        proj = projected_total_krw(plan, snap, sc, pending_buy_usd)
        if proj is None:
            return "SKIPPED_TOTAL_INVESTED_UNKNOWN"
        if proj > dec(total_cap, "TOTAL_CAP"):
            return "SKIPPED_OVER_TOTAL_INVESTED_CAP"
    if cash_left < plan.price * plan.qty:
        return "SKIPPED_INSUFFICIENT_ORDERABLE_CASH"
    return None
