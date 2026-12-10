"""공통 실행 엔진 (종목 무관): 사전점검 -> 전략 계획 -> 안전검사 -> 예약 -> 1회 전송 -> ACK 분류 -> 대사."""
import json
from dataclasses import replace
import time as _time
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP

from . import journal
from .common import Blocked, CENT, NY, cycle_position, dec, now_utc
from .safety import arm_ok, check_plan, check_snapshot, check_unresolved
from .transport import ACK_OK, classify_ack
from .types import Ctx, OrderPlan
from datetime import time


def ledger_position(strategy, rows, rebase=None):
    """기준점 + 그 이후 이 전략 저널의 체결분. 기준점 = 시드 포지션 또는 마지막 rebase(수동 매매 확인 후 재설정).
    매도는 평균단가 불변(이동평균)."""
    if rebase:
        shares, cost = rebase["shares"], dec(rebase["avg_cost"], "REBASE_COST") * rebase["shares"]
        snap = _open_snapshot(rebase)                    # 재설정 순간 열려 있던 주문 {intent_key: 그때 체결수량}
        rows = [it if it["created_utc"] > rebase["created_utc"] else {**it, "filled_qty": it["filled_qty"] - snap[it["intent_key"]]}
                for it in rows if it["created_utc"] > rebase["created_utc"] or it["intent_key"] in snap]
    else:
        shares, cost = strategy.initial_shares, strategy.initial_cost * strategy.initial_shares
    for it in rows:
        q = it["filled_qty"]
        if not q:
            continue
        if it["fill_price"] is None:
            raise Blocked("FILLED_INTENT_WITHOUT_FILL_PRICE_" + it["intent_key"])
        px = dec(it["fill_price"], "FILL_PRICE")
        if it["side"] == "BUY":
            shares += q; cost += px * q
        else:
            if q > shares:
                raise Blocked(f"LEDGER_SELL_EXCEEDS_HOLDINGS_{it['intent_key']}_sold={q}_held={shares}")
            avg = cost / shares
            shares -= q; cost = avg * shares
    avg = (cost / shares).quantize(CENT, rounding=ROUND_HALF_UP) if shares else Decimal("0")
    return {"shares": shares, "avg_cost": avg}


def _open_snapshot(rebase):
    """rebase 사유에 기록된 '열린 주문의 그때 체결수량' (|open={...}). 없으면 빈 dict."""
    import json as _json
    r = str((rebase or {}).get("reason") or "")
    if "|open=" not in r:
        return {}
    try:
        d = _json.loads(r.split("|open=", 1)[1].split("|", 1)[0])
        return {str(k): int(v) for k, v in d.items()}
    except Exception:
        raise Blocked("REBASE_OPEN_SNAPSHOT_INVALID")


def _prev_count(rebase, tag):
    """같은 기준일의 이전 rebase 가 이미 반영한 수동 매수(mb)/매도(ms) 누적 수량."""
    r = str((rebase or {}).get("reason") or "")
    for part in r.split("|"):
        if part.startswith(tag + "="):
            try:
                return int(part[len(tag) + 1:])
            except ValueError:
                return 0
    return 0


def _manual_counts(db, strategy, hist, from_day):
    """from_day 이후 이 프로그램이 내지 않은 (매수 체결, 매도 체결) 수량."""
    mine = {(it["trading_day"], it["broker_order_no"]) for it in journal.intents(db) if it["broker_order_no"]}
    b = s = 0
    for r in hist:
        key = (str(r.get("ord_dt", "")).strip(), str(r.get("ord_no", "")).strip())
        if key[0] < from_day or key in mine:
            continue
        q = int(Decimal(str(r.get("cntr_qty", "0"))))
        side = str(r.get("slby_tp_nm", ""))
        if "매수" in side:
            b += q
        elif "매도" in side:
            s += q
    return b, s


def _rebase_tail(db, strategy, hist, rows, today, allow_open):
    """rebase 사유 꼬리: 오늘 기준 수동 매수/매도 누적(mb/ms) + 열린 주문 체결수량 스냅샷."""
    import json as _json
    b, s = _manual_counts(db, strategy, hist, today)
    tail = f"|mb={b}|ms={s}"
    if allow_open:
        op = {it["intent_key"]: it["filled_qty"] for it in rows if it["state"] in ("ACKED", "PARTIAL")}
        if op:
            tail += "|open=" + _json.dumps(op, separators=(",", ":"))
    return tail


def _new_manual(db, strategy, hist, rebase, which):
    """마지막 기준점 이후 새로 생긴 수동 매수(which='b')/매도('s') 수량 (같은 날 이미 반영한 분은 뺀다)."""
    base_day = rebase["trading_day"] if rebase else strategy.history_start
    b, s = _manual_counts(db, strategy, hist, base_day)
    return (b - _prev_count(rebase, "mb")) if which == "b" else (s - _prev_count(rebase, "ms"))


def _session_over(ny, trading_day):
    d = ny.strftime("%Y%m%d")
    return d > trading_day or (d == trading_day and ny.time() >= time(16, 30))


def _dup_order_no(db, key, trading_day, ord_no):
    """같은 거래일 안에서 이미 다른 주문이 쓴 주문번호인가. 키움 주문번호는 날짜마다 다시 매겨져서 날짜가 다르면 같은 번호여도 정상이다
    ([2026-12-08] K2 qld 12/7 S 주문번호가 12/2 매수 번호와 같아 정상 주문이 UNKNOWN 으로 멈춘 사고)."""
    return any(i["broker_order_no"] == ord_no and i["trading_day"] == trading_day and i["intent_key"] != key
               for i in journal.intents(db))


def reconcile(db, io, strategy, sc, ny):
    """읽기전용 대사: 브로커 주문내역 -> 저널 상태/체결 반영."""
    rows = io.orders(strategy)
    by_key = {(str(r.get("ord_dt", "")).strip(), str(r.get("ord_no", "")).strip()): r for r in rows}
    mine = journal.intents(db, strategy.strategy_id)
    known = {(it["trading_day"], it["broker_order_no"]) for it in journal.intents(db) if it["broker_order_no"]}   # [2026-12-08] 키움 주문번호는 날짜마다 다시 매겨짐 -> (거래일, 번호)
    for it in mine:
        if it["state"] not in ("ACKED", "PARTIAL", "UNKNOWN"):
            continue
        row = by_key.get((it["trading_day"], it["broker_order_no"] or ""))
        if row is None and it["state"] == "UNKNOWN" and not it["broker_order_no"]:
            want = "매수" if it["side"] == "BUY" else "매도"
            cands = [r for (d, n), r in by_key.items()
                     if d == it["trading_day"] and (d, n) not in known and r.get("slby_tp_nm") == want
                     and int(Decimal(str(r.get("ord_qty", "0")))) == it["qty"]]
            if len(cands) == 1:            # 유일 후보일 때만 자동 연결
                row = cands[0]
                no = str(row["ord_no"]).strip()
                journal.set_state(db, it["intent_key"], "ACKED", broker_order_no=no, expect=("UNKNOWN",))
                it["state"], it["broker_order_no"] = "ACKED", no
                known.add((it["trading_day"], no))
        if row is None:
            continue
        if str(row.get("stk_cd", "")).strip() != strategy.symbol:
            raise Blocked("RECONCILE_SYMBOL_MISMATCH")
        ord_qty = int(Decimal(str(row.get("ord_qty", "0"))))
        filled = int(Decimal(str(row.get("cntr_qty", "0"))))
        remain = int(Decimal(str(row.get("ord_remnq", "0"))))
        if ord_qty != it["qty"] or filled > ord_qty:
            raise Blocked("RECONCILE_QTY_MISMATCH")
        if filled:
            journal.set_meta(db, it["intent_key"], fill_price=str(dec(row.get("cntr_uv"), "CNTR_UV")))
        cncl = int(Decimal(str(row.get("cncl_qty", "0") or "0")))
        if filled == ord_qty:
            new = "FILLED"
        elif cncl > 0 and remain == 0 and filled + cncl == ord_qty:
            new = "CANCELLED"              # [2026-12-02] 키움 주문내역에 취소수량이 찍힘 (앱에서 직접 취소 등): 잔량 0 이면 바로 취소로
        elif _session_over(ny, it["trading_day"]) and io.snapshot(strategy, sc).open_orders == 0:
            new = "CANCELLED"              # 장 종료 후 브로커 미체결 0건: 잔량 소멸 (부분체결분은 filled_qty 로 유지)
        elif filled > 0 and remain > 0:
            new = "PARTIAL"
        else:
            new = "ACKED" if it["state"] == "UNKNOWN" else it["state"]
        if new != it["state"] or filled != it["filled_qty"]:
            journal.set_state(db, it["intent_key"], new, filled_qty=filled)
    return rows


def manual_cancel_reconcile(db, rows, hist, snap, now, min_age_sec=180):
    """[2026-12-02] 앱에서 직접 취소한 주문: 장부에는 접수(ACKED/PARTIAL)인데 키움 미체결 목록에 그 주문번호가 없고,
    낸 지 min_age_sec 이 지났으면 취소로 정리한다 (체결분은 주문내역의 체결수량으로 남긴다). 정리한 건수를 돌려준다.
    키움 미체결 주문번호를 다 읽지 못했으면(None) 아무것도 하지 않는다."""
    nos = getattr(snap, "open_order_nos", None)
    if nos is None:
        return 0
    by_key = {(str(r.get("ord_dt", "")).strip(), str(r.get("ord_no", "")).strip()): r for r in hist or []}
    n = 0
    for it in rows:
        if it["state"] not in ("ACKED", "PARTIAL") or not it["broker_order_no"] or it["broker_order_no"] in nos:
            continue
        sent = it.get("sent_utc") if hasattr(it, "get") else it["sent_utc"]
        try:
            age = (now - datetime.fromisoformat(sent)).total_seconds() if sent else 0
        except ValueError:
            age = 0
        if age < min_age_sec:
            continue                                                # 방금 낸 주문은 미체결 목록에 늦게 잡힐 수 있음
        row = by_key.get((it["trading_day"], it["broker_order_no"]))
        filled = it["filled_qty"] if row is None else int(Decimal(str(row.get("cntr_qty", "0"))))
        if filled > it["qty"]:
            continue
        if row is not None and filled:
            journal.set_meta(db, it["intent_key"], fill_price=str(dec(row.get("cntr_uv"), "CNTR_UV")))
        journal.set_state(db, it["intent_key"], "FILLED" if filled == it["qty"] else "CANCELLED", filled_qty=filled,
                          expect=("ACKED", "PARTIAL"))
        n += 1
    return n


def manual_bought_qty(db, strategy, hist, rebase):
    """마지막 기준점(rebase 또는 history_start) 이후, 이 프로그램이 내지 않은 매수 체결 수량 합 (= 앱에서 직접 산 수량)."""
    base_day = rebase["trading_day"] if rebase else strategy.history_start
    mine = {(it["trading_day"], it["broker_order_no"]) for it in journal.intents(db) if it["broker_order_no"]}
    bought = 0
    for r in hist:
        key = (str(r.get("ord_dt", "")).strip(), str(r.get("ord_no", "")).strip())
        if "매수" in str(r.get("slby_tp_nm", "")) and key[0] >= base_day and key not in mine:
            bought += int(Decimal(str(r.get("cntr_qty", "0"))))
    return bought


def buy_rebase(db, strategy, rows, hist, ledger, rebase, today, snap, allow_open=False):
    """브로커 수량이 장부보다 많을 때(앱에서 직접 매수): 열린 주문이 없고, 주문내역에 장부 밖 매수 체결이
    차이 이상 확인될 때만 장부를 브로커 수량/평단으로 재설정한다. 그 외에는 Blocked.
    (설정 auto_rebase_manual_buy=true 인 전략만 사용)"""
    if not allow_open and any(it["state"] in ("ACKED", "PARTIAL") for it in rows):
        raise Blocked("BROKER_ABOVE_LEDGER_BUT_JOURNAL_HAS_OPEN_ORDERS")
    diff = snap.broker_qty - ledger["shares"]
    bought = _new_manual(db, strategy, hist, rebase, "b")
    if bought < diff:
        raise Blocked(f"BROKER_ABOVE_LEDGER_BUT_NO_MATCHING_BUY_IN_HISTORY_diff={diff}_bought={bought}")
    if snap.broker_avg_cost is None or snap.broker_avg_cost <= 0:
        raise Blocked("MANUAL_BUY_BROKER_AVG_COST_UNKNOWN")
    avg = snap.broker_avg_cost
    journal.add_rebase(db, strategy_id=strategy.strategy_id, trading_day=today, shares=snap.broker_qty, avg_cost=avg,
                       reason=f"manual_buy_detected_bought={bought}_ledger_was={ledger['shares']}"
                              + _rebase_tail(db, strategy, hist, rows, today, allow_open))
    return {"shares": snap.broker_qty, "avg_cost": Decimal(str(avg))}, \
        f"수동 매수 감지: 장부 {ledger['shares']}주 -> 키움 {snap.broker_qty}주(평단 {avg})로 맞춤, 자동매매 계속"


def manual_sold_qty(db, strategy, hist, rebase):
    """마지막 기준점(rebase 또는 history_start) 이후, 이 프로그램이 내지 않은 매도 체결 수량 합 (= 앱에서 직접 판 수량)."""
    base_day = rebase["trading_day"] if rebase else strategy.history_start
    mine = {(it["trading_day"], it["broker_order_no"]) for it in journal.intents(db) if it["broker_order_no"]}
    sold = 0
    for r in hist:
        key = (str(r.get("ord_dt", "")).strip(), str(r.get("ord_no", "")).strip())
        if "매도" in str(r.get("slby_tp_nm", "")) and key[0] >= base_day and key not in mine:
            sold += int(Decimal(str(r.get("cntr_qty", "0"))))
    return sold


def partial_rebase(db, strategy, rows, hist, ledger, rebase, today, snap, allow_open=False):
    """브로커 수량이 장부보다 적지만 0 은 아닐 때(일부 수동 매도): 열린 주문이 없고, 주문내역에
    장부 밖 매도 체결이 차이 이상 확인될 때만 장부를 브로커 수량/평단으로 재설정한다. 그 외에는 Blocked.
    (설정 auto_rebase_manual_sell=true 인 전략만 사용, NQ30 의 '앱에서 직접 매도 → 장부 맞춤' 과 같은 동작)"""
    if not allow_open and any(it["state"] in ("ACKED", "PARTIAL") for it in rows):
        raise Blocked("BROKER_BELOW_LEDGER_BUT_JOURNAL_HAS_OPEN_ORDERS")
    diff = ledger["shares"] - snap.broker_qty
    sold = _new_manual(db, strategy, hist, rebase, "s")
    if sold < diff:
        raise Blocked(f"BROKER_BELOW_LEDGER_BUT_NO_MATCHING_SELL_IN_HISTORY_diff={diff}_sold={sold}")
    avg = snap.broker_avg_cost if snap.broker_avg_cost is not None else ledger["avg_cost"]
    journal.add_rebase(db, strategy_id=strategy.strategy_id, trading_day=today, shares=snap.broker_qty, avg_cost=avg,
                       reason=f"manual_partial_sell_detected_sold={sold}_ledger_was={ledger['shares']}"
                              + _rebase_tail(db, strategy, hist, rows, today, allow_open))
    return {"shares": snap.broker_qty, "avg_cost": Decimal(str(avg))}, \
        f"수동 매도 감지: 장부 {ledger['shares']}주 -> 키움 {snap.broker_qty}주(평단 {avg})로 맞춤, 자동매수 계속"


def pending_transfers(db, strategy, sc):
    """설정 transfer_in 중 아직 장부에 반영되지 않은 입고 목록 [{"id","shares"}]."""
    items = sc.get("transfer_in") or []
    if not isinstance(items, list):
        raise Blocked("TRANSFER_IN_CONFIG_INVALID")
    done = set(journal.rebase_reasons(db, strategy.strategy_id))
    out = []
    for t in items:
        if not isinstance(t, dict) or not str(t.get("id", "")).strip() or isinstance(t.get("shares"), bool) \
                or not isinstance(t.get("shares"), int) or t["shares"] <= 0:
            raise Blocked("TRANSFER_IN_CONFIG_INVALID")
        if f"transfer_in:{t['id']}" not in done:
            out.append(t)
    return out


def transfer_rebase(db, strategy, sc, rows, ledger, today, snap):
    """다른 증권사에서 옮겨 온 주식(입고): 키움 수량 = 장부 + 미반영 입고 수량 이고 열린 주문이 없을 때만
    장부를 키움 수량/평단으로 재설정한다. 입고가 아직 안 들어왔으면(키움 = 장부) 아무것도 하지 않는다."""
    pend = pending_transfers(db, strategy, sc)
    if not pend or snap.broker_qty <= ledger["shares"]:
        return ledger, None
    add = sum(t["shares"] for t in pend)
    if snap.broker_qty != ledger["shares"] + add:
        raise Blocked(f"TRANSFER_IN_QTY_MISMATCH_broker={snap.broker_qty}_ledger={ledger['shares']}_transfer={add}")
    if any(it["state"] in ("ACKED", "PARTIAL") for it in rows):
        raise Blocked("TRANSFER_IN_WAITING_OPEN_ORDERS")
    if snap.broker_avg_cost is None or snap.broker_avg_cost <= 0:
        raise Blocked("TRANSFER_IN_BROKER_AVG_COST_UNKNOWN")
    for i, t in enumerate(pend):                    # 입고 건마다 기록 (마지막 건이 최종 기준점)
        journal.add_rebase(db, strategy_id=strategy.strategy_id, trading_day=today,
                           shares=snap.broker_qty if i == len(pend) - 1 else ledger["shares"],
                           avg_cost=snap.broker_avg_cost if i == len(pend) - 1 else ledger["avg_cost"],
                           reason=f"transfer_in:{t['id']}")
    return {"shares": snap.broker_qty, "avg_cost": Decimal(str(snap.broker_avg_cost))}, \
        (f"입고 반영: 장부 {ledger['shares']}주 + 입고 {add}주 -> 키움 {snap.broker_qty}주"
         f"(평단 {snap.broker_avg_cost})로 맞춤, 자동매매 계속")


def avg_rebase(db, strategy, rows, hist, ledger, rebase, today, snap, allow_open=False):
    """수량은 같은데 평단이 1% 넘게 다를 때: 마지막 기준점 이후 앱에서 직접 산 체결과 판 체결이 모두 확인되면
    (같은 수량을 사고팔아 평단만 바뀐 경우) 장부 평단을 키움 값으로 맞춘다. 확인이 안 되면 그대로 둔다(None)."""
    if snap.broker_avg_cost is None or ledger["shares"] <= 0 or snap.broker_qty != ledger["shares"]:
        return ledger, None
    if abs(snap.broker_avg_cost - ledger["avg_cost"]) / ledger["avg_cost"] <= Decimal("0.01"):
        return ledger, None
    if not allow_open and any(it["state"] in ("ACKED", "PARTIAL") for it in rows):
        return ledger, None
    b, s_ = _new_manual(db, strategy, hist, rebase, "b"), _new_manual(db, strategy, hist, rebase, "s")
    if b <= 0 or s_ <= 0:
        return ledger, None
    avg = snap.broker_avg_cost
    journal.add_rebase(db, strategy_id=strategy.strategy_id, trading_day=today, shares=snap.broker_qty, avg_cost=avg,
                       reason=f"manual_buy_sell_same_qty_bought={b}_sold={s_}"
                              + _rebase_tail(db, strategy, hist, rows, today, allow_open))
    return {"shares": snap.broker_qty, "avg_cost": Decimal(str(avg))}, \
        f"수동 매수·매도 감지(수량 동일 {snap.broker_qty}주): 장부 평단 {ledger['avg_cost']} -> {avg} 로 맞춤, 자동매매 계속"


def flat_rebase(db, strategy, rows, hist, ledger, rebase, today, allow_open=False):
    """브로커 0주인데 장부는 양수: 주문내역에 장부 밖 매도 체결(수동 매도)이 장부 수량 이상 확인되고
    열린 주문이 없을 때만 장부를 0주로 재설정한다. 그 외에는 Blocked."""
    if not allow_open and any(it["state"] in ("ACKED", "PARTIAL") for it in rows):
        raise Blocked("BROKER_ZERO_BUT_JOURNAL_HAS_OPEN_ORDERS")
    sold = _new_manual(db, strategy, hist, rebase, "s")
    if sold < ledger["shares"]:
        raise Blocked(f"BROKER_ZERO_BUT_NO_MATCHING_SELL_IN_HISTORY_ledger={ledger['shares']}_sold={sold}")
    journal.add_rebase(db, strategy_id=strategy.strategy_id, trading_day=today, shares=0, avg_cost=0,
                       reason=f"manual_sell_detected_history_sold={sold}_ledger_was={ledger['shares']}"
                              + _rebase_tail(db, strategy, hist, rows, today, allow_open))
    return {"shares": 0, "avg_cost": Decimal("0")}, \
        f"수동 매도 감지: 브로커 0주, 이력상 매도 {sold}주 -> 장부를 0주로 재설정 (이후 A 만 진행)"


SENT_STATES = ("ACKED", "PARTIAL", "FILLED", "CANCELLED", "UNKNOWN")   # 브로커로 전송이 시도된 의도 (RESERVED/REJECTED 제외)


def cycle_start_date(sc, rows, ny):
    """사이클 1일차 = 처음 자동매수가 전송된 거래일. 전송 이력이 없으면 오늘(첫 주문이 나가는 날이 1일차).
    sc['cycle_start_date'] 를 명시하면 그 날짜를 우선한다."""
    if sc.get("cycle_start_date"):
        return sc["cycle_start_date"]
    days = [it["trading_day"] for it in rows if it["state"] in SENT_STATES and it["side"] == "BUY"]
    if days:
        d = min(days)
        return f"{d[:4]}-{d[4:6]}-{d[6:]}"
    return ny.date().isoformat()


def _cycle_start(strategy, sc, rows, ny, sessions):
    return strategy.cycle_start(cycle_start_date(sc, rows, ny), rows, ny, sessions)


def filled_sells_in_cycle(rows, start, cycle_no, cycle_len, sessions):
    """현재 사이클(cycle_no) 안에서 체결(부분체결 포함)된 매도 횟수. 날짜별 회차는 시작일 기준 거래일 수로 계산한다."""
    n, base = 0, start.replace("-", "")
    for it in rows:
        if it["side"] != "SELL" or not it["filled_qty"] or it["trading_day"] < base or it.get("slot") in ("X", "P1", "P2", "P3"):
            continue                                                    # 청산(X)·부분 매도(P1~P3)는 '사이클당 익절 1회'에 세지 않는다
        try:
            ny = datetime.strptime(it["trading_day"], "%Y%m%d").replace(hour=12, tzinfo=NY)
            info = sessions.info(ny, start)
        except Blocked:
            continue
        if info["is_session"] and cycle_position(info["n_sessions"], cycle_len)[0] == cycle_no:
            n += 1
    return n


def sold_slots_in_cycle(rows, start, cycle_no, cycle_len, sessions):
    """[2026-12-10] 현재 사이클 안에서 체결(부분체결 포함)된 매도 슬롯 이름 집합 (오늘 포함)."""
    out, base = set(), start.replace("-", "")
    for it in rows:
        if it["side"] != "SELL" or not it["filled_qty"] or it["trading_day"] < base:
            continue
        try:
            ny = datetime.strptime(it["trading_day"], "%Y%m%d").replace(hour=12, tzinfo=NY)
            info = sessions.info(ny, start)
        except Blocked:
            continue
        if info["is_session"] and cycle_position(info["n_sessions"], cycle_len)[0] == cycle_no:
            out.add(it.get("slot"))
    return out


def exit_filled_before_today(rows, start, cycle_no, cycle_len, sessions, today):
    """[2026-12-08] 현재 사이클(cycle_no) 안에서 '오늘 이전' 거래일에 전량 청산(슬롯 X) 매도가 체결(부분체결 포함)된 적이 있으면 True.
    오늘 낸 청산은 제외한다(같은 날 이후 처리는 existing_slots_today 의 X 가 맡는다)."""
    base = start.replace("-", "")
    for it in rows:
        if it.get("slot") != "X" or it["side"] != "SELL" or not it["filled_qty"]:
            continue
        if it["trading_day"] < base or it["trading_day"] >= today:
            continue
        try:
            ny = datetime.strptime(it["trading_day"], "%Y%m%d").replace(hour=12, tzinfo=NY)
            info = sessions.info(ny, start)
        except Blocked:
            continue
        if info["is_session"] and cycle_position(info["n_sessions"], cycle_len)[0] == cycle_no:
            return True
    return False


def skip_detail(why, plan, snap, cash_left, sc, pending_buy_usd=Decimal("0")):
    d = {"notional": f"{plan.price * plan.qty:.2f}"}
    if why == "SKIPPED_BUDGET_BELOW_ONE_SHARE":
        for part in str(plan.note).split("|")[1:]:
            k, _, v = part.partition("=")
            d[k] = v
    if why == "SKIPPED_OVER_NOTIONAL_CAP":
        d["cap"] = str(sc.get("max_order_notional_usd"))
    elif why == "SKIPPED_INSUFFICIENT_ORDERABLE_CASH":
        d["cash_left"] = f"{cash_left:.2f}"
    elif why == "SKIPPED_PRICE_ABOVE_QUOTE_PREMIUM":
        d["ask"] = str(snap.ask)
    elif why in ("SKIPPED_OVER_TOTAL_INVESTED_CAP", "SKIPPED_TOTAL_INVESTED_UNKNOWN"):
        from .safety import projected_total_krw
        proj = projected_total_krw(plan, snap, sc, pending_buy_usd)
        d["projected_krw"] = None if proj is None else f"{proj:.0f}"
        d["cap_krw"] = str(sc.get("max_total_invested_krw"))
    return d


def cancel_open_orders(strategy, sc, db, io, transport, mine_open, snap, report, *, live, sleep=None):
    """전략이 wants_cancel_all 을 요구하면 이 전략(프로그램)이 낸 미체결 주문을 전부 취소한다.
    반환: 'CONTINUE'(dry-run 미리보기만) | 'RERUN'(취소 확인 완료 -> 전체 동기화부터 다시) | 'STOP'(report 에 상태 기록)."""
    if transport is None or not hasattr(transport, "build_cancel"):
        report.update(status="BLOCKED", reason="NO_CANCEL_TRANSPORT"); return "STOP"
    reqs = []
    for it in mine_open:
        try:
            reqs.append((it, transport.build_cancel(strategy, it["broker_order_no"], live=live)))
        except Blocked as exc:
            report.update(status="BLOCKED", reason=str(exc)); return "STOP"
    if not live:
        for it, req in reqs:
            item = {"cancel_slot": it["slot"], "order_no": it["broker_order_no"], "status": "DRY_RUN_CANCEL_NOT_SENT", "request": req}
            if hasattr(transport, "preview"):
                try:
                    item["cli_preview"] = transport.preview(req)
                except Exception as exc:
                    item["cli_preview"] = {"error": type(exc).__name__}
            report["orders"].append(item)
        return "CONTINUE"
    rejected = False
    for it, req in reqs:
        item = {"cancel_slot": it["slot"], "order_no": it["broker_order_no"], "request": req}
        try:
            resp = transport.send(req)
        except BaseException as exc:
            item["status"] = "CANCEL_SEND_EXCEPTION"; report["orders"].append(item)
            report.update(status="BLOCKED", reason="CANCEL_SEND_EXCEPTION_MANUAL_CHECK_REQUIRED"); return "STOP"
        body = getattr(resp, "body", resp)
        ok = isinstance(body, dict) and str(body.get("return_code")) in ACK_OK
        item["status"] = "CANCEL_SENT" if ok else "CANCEL_REJECTED"
        report["orders"].append(item)
        report["broker_orders_sent"] += 1
        rejected = rejected or not ok
    if rejected:                                    # 이미 체결됐을 수 있음: 이번 실행은 여기서 멈추고 다음 실행의 대사가 상태를 맞춘다
        report.setdefault("notes", []).append("취소 거절(이미 체결됐을 수 있음) - 다음 실행에서 상태 확인 후 다시 판단")
        report.setdefault("status", "OK"); return "STOP"
    target = max(0, snap.open_orders - len(mine_open))
    for _ in range(5):                              # 키움 미체결 건수가 줄어든 것을 확인한 뒤에만 장부를 취소로 바꾼다
        if io.snapshot(strategy, sc).open_orders <= target:
            break
        (sleep or _time.sleep)(2)
    else:
        report.update(status="BLOCKED", reason="CANCEL_NOT_CONFIRMED_MANUAL_CHECK_REQUIRED"); return "STOP"
    by_key = {(str(r.get("ord_dt", "")).strip(), str(r.get("ord_no", "")).strip()): r for r in io.orders(strategy)}
    for it, _ in reqs:
        row = by_key.get((it["trading_day"], it["broker_order_no"]))
        filled = it["filled_qty"] if row is None else int(Decimal(str(row.get("cntr_qty", "0"))))
        if filled > it["qty"]:
            report.update(status="BLOCKED", reason="CANCEL_RECONCILE_QTY_MISMATCH"); return "STOP"
        if row is not None and filled:
            journal.set_meta(db, it["intent_key"], fill_price=str(dec(row.get("cntr_uv"), "CNTR_UV")))
        journal.set_state(db, it["intent_key"], "CANCELLED", filled_qty=filled, expect=("ACKED", "PARTIAL"))
    report.setdefault("notes", []).append(f"미체결 주문 {len(reqs)}건 취소 확인")
    return "RERUN"


def lowest_open_sell(strategy, db, today, hist, snap, plans, existing, live, sc):
    """같은 종목에 걸려 있거나 이번 실행에서 나갈 매도 주문 중 가장 낮은 가격 (없으면 None).
    키움은 같은 종목의 미체결 매도보다 높거나 같은 매수를 '자전거래'로 보고 거절한다 ([2000], 2026-12-03/04 ant_qld A).
    출처: ① 저널의 오늘 접수 매도(전 전략) ② 키움 미체결 매도(앱에서 낸 주문 포함) ③ 이번 실행에서 나갈 매도 계획."""
    prices = []
    for it in journal.intents(db):
        if (it["symbol"] == strategy.symbol and it["side"] == "SELL" and it["state"] in ("ACKED", "PARTIAL")
                and it["trading_day"] == today and it["qty"] - it["filled_qty"] > 0):
            try:
                prices.append(dec(it["limit_price"], "P"))
            except Exception:
                pass
    nos = getattr(snap, "open_order_nos", None)
    if nos is not None:
        open_nos = {str(n).strip() for n in nos}
        for r in hist or []:
            if str(r.get("slby_tp_nm", "")).strip() != "매도" or str(r.get("ord_no", "")).strip() not in open_nos:
                continue
            try:
                remain = int(Decimal(str(r.get("ord_remnq", "") or (int(Decimal(str(r.get("ord_qty", "0")))) - int(Decimal(str(r.get("cntr_qty", "0"))))))))
                if remain > 0:
                    prices.append(dec(r.get("ord_uv"), "P"))
            except Exception:
                pass
    for pl in plans:
        if pl.side == "SELL" and pl.slot not in existing and not (live and not sc.get("sell_enabled")):
            prices.append(pl.price)
    prices = [x for x in prices if x and x > 0]
    return min(prices) if prices else None


def _sent_after(it, t0):
    """주문이 t0(이 전략의 잔고·주문가능액 조회 시작 시각) 이후에 전송됐는가. 그 이전에 전송된 접수 주문은 이미 키움 주문가능액에 반영돼 있다.
    전송 시각이 없거나 읽을 수 없으면 조회 전 주문으로 본다 (키움이 잔고 부족이면 거절하므로 무해)."""
    t = it.get("sent_utc")
    if not t:
        return False
    try:
        sent = datetime.fromisoformat(t)
        return sent.tzinfo is not None and sent >= t0
    except (ValueError, TypeError):
        return False


def run_strategy(strategy, sc, g, db, sessions, io, now, *, live=False, transport=None, arm_token=None, _after_cancel=False, _rebuy=None):
    report = {"strategy": strategy.strategy_id, "symbol": strategy.symbol, "live": live,
              "orders": [], "signals": [], "broker_orders_sent": 0}
    journal.initialize(db)
    if live:
        if sc.get("enabled") is not True:                              # 꺼진 전략은 이름을 직접 지정해도 실주문 불가 (dry-run 만 허용)
            raise Blocked("STRATEGY_DISABLED_NO_LIVE")
        if not arm_ok(arm_token, now):
            raise Blocked("LIVE_NOT_ARMED")
        if transport is None:
            raise Blocked("NO_TRANSPORT")
    try:
        ny = now.astimezone(NY)
        start = _cycle_start(strategy, sc, journal.intents(db, strategy.strategy_id), ny, sessions)
        s = sessions.info(ny, start)
        if not s["is_session"]:
            report.update(status="NO_ACTION", reason="US_MARKET_CLOSED"); return report
        cycle_no, cycle_day = cycle_position(s["n_sessions"], strategy.cycle_len)
        if not (s["open"] <= ny < s["close"]):
            report.update(status="NO_ACTION", reason="OUTSIDE_REGULAR_SESSION"); return report
        if hasattr(strategy, "idle_reason"):                          # [2026-11-29] 할 일 없는 전략은 브로커 조회 없이 건너뜀 (NQ60)
            rows0 = journal.intents(db, strategy.strategy_id)
            led0 = ledger_position(strategy, rows0, journal.last_rebase(db, strategy.strategy_id))
            why0 = strategy.idle_reason(ny, s, led0["shares"], rows0)
            if why0:
                report.update(status="NO_ACTION", reason=why0); return report
        hist = reconcile(db, io, strategy, sc, ny)
        today = ny.strftime("%Y%m%d")
        rows = journal.intents(db, strategy.strategy_id)
        start2 = _cycle_start(strategy, sc, rows, ny, sessions)        # 대사로 체결이 새로 반영됐으면 사이클 재계산
        if start2 != start:
            start, s = start2, sessions.info(ny, start2)
            cycle_no, cycle_day = cycle_position(s["n_sessions"], strategy.cycle_len)
        check_unresolved(rows, today)
        snap_t0 = datetime.now(timezone.utc)                              # 이 시각 이후 전송된 주문만 주문가능액에 아직 안 들어갔다
        snap = io.snapshot(strategy, sc)
        rebase = journal.last_rebase(db, strategy.strategy_id)
        ledger = ledger_position(strategy, rows, rebase)
        rebase_note = None
        if snap.broker_qty == 0 and ledger["shares"] > 0:
            ledger, rebase_note = flat_rebase(db, strategy, rows, hist, ledger, rebase, today,
                                              allow_open=sc.get("auto_rebase_allow_open_orders") is True)
        elif sc.get("auto_rebase_manual_sell") is True and 0 < snap.broker_qty < ledger["shares"]:
            ledger, rebase_note = partial_rebase(db, strategy, rows, hist, ledger, rebase, today, snap,
                                                 allow_open=sc.get("auto_rebase_allow_open_orders") is True)
        elif snap.broker_qty > ledger["shares"]:
            ledger, rebase_note = transfer_rebase(db, strategy, sc, rows, ledger, today, snap)
            if rebase_note is None and sc.get("auto_rebase_manual_buy") is True and snap.broker_qty > ledger["shares"]:
                ledger, rebase_note = buy_rebase(db, strategy, rows, hist, ledger, rebase, today, snap,
                                                 allow_open=sc.get("auto_rebase_allow_open_orders") is True)
        elif sc.get("auto_rebase_manual_buy") is True and sc.get("auto_rebase_manual_sell") is True:
            ledger, rebase_note = avg_rebase(db, strategy, rows, hist, ledger, rebase, today, snap,
                                             allow_open=sc.get("auto_rebase_allow_open_orders") is True)
        if sc.get("auto_rebase_manual_sell") is True:                    # [2026-12-02] 앱에서 취소한 주문은 장부도 취소로
            mine_open_n = sum(1 for it in rows if it["state"] in ("ACKED", "PARTIAL"))
            if snap.open_orders < mine_open_n:
                k = manual_cancel_reconcile(db, rows, hist, snap, now)
                if k:
                    rows = journal.intents(db, strategy.strategy_id)
                    rebase_note = ((rebase_note + " / ") if rebase_note else "") + f"앱에서 취소된 주문 {k}건을 장부에서도 취소로 정리"
        check_snapshot(strategy, snap, ledger, rows, today, manual_open_ok=sc.get("allow_manual_open_orders") is True)
    except Blocked as exc:
        report.update(status="BLOCKED", reason=str(exc)); return report
    if rebase_note:
        report.setdefault("notes", []).append(rebase_note)
    if "first_live_date" in sc:
        report.setdefault("notes", []).append(("first_live_date 는 더 이상 사용하지 않음(1일차=첫 자동매수 전송일). 필요하면 cycle_start_date 로 고정"))
    report["preflight"] = {"status": "OK", "cycle_start": start, "cycle_no": cycle_no, "cycle_day": cycle_day,
                           "shares": ledger["shares"], "avg_cost": str(ledger["avg_cost"])}

    existing = {it["slot"] for it in rows if it["trading_day"] == today}
    ctx = Ctx(now_ny=ny, session_open=s["open"], session_close=s["close"], cycle_no=cycle_no, cycle_day=cycle_day,
              shares=ledger["shares"], avg_cost=ledger["avg_cost"], ask=snap.ask, bid=snap.bid,
              last_price=snap.last_price, existing_slots_today=existing,
              filled_slots_today={it["slot"] for it in rows if it["trading_day"] == today and it["filled_qty"] > 0},
              ever_bought=any(it["state"] in SENT_STATES and it["side"] == "BUY" for it in rows),
              filled_sells_this_cycle=filled_sells_in_cycle(rows, start, cycle_no, strategy.cycle_len, sessions),
              cycle_sold_slots=sold_slots_in_cycle(rows, start, cycle_no, strategy.cycle_len, sessions),
              exit_done_before_today=exit_filled_before_today(rows, start, cycle_no, strategy.cycle_len, sessions, today),
              history_rows=[dict(it) for it in rows])
    ctx.last_rebase = journal.last_rebase(db, strategy.strategy_id)
    grp = sc.get("group")
    if grp:                                                             # 같은 그룹 전략들이 오늘 낸 1차 진입(E) 건수
        ctx.group_entries_today = sum(1 for it in journal.intents(db) if str(it["strategy_id"]).startswith(str(grp) + "_")
                                      and it["trading_day"] == today and it["slot"] == "E" and it["state"] in SENT_STATES)
    wl = sc.get("wait_for_long")
    if wl:                                                              # 숏(인버스)은 짝 롱 전략이 처음 매수한 뒤부터 매수
        lrows = journal.intents(db, str(wl))
        lreb = journal.last_rebase(db, str(wl))
        ctx.long_started = any(it["state"] in SENT_STATES and it["side"] == "BUY" for it in lrows) or \
            bool(lreb and int(lreb["shares"]) > 0)
    if strategy.wants_trend(ctx) and hasattr(io, "trend"):
        try:
            ctx.trend = io.trend(strategy)
        except Exception:
            ctx.trend = None                                            # 추세 조회 실패는 매도 보류(주문 없음)로 처리
    if hasattr(strategy, "wants_vix") and strategy.wants_vix(ctx):
        ctx.fx_krw_per_usd = snap.fx_krw_per_usd
        try:
            ctx.vix_now = io.vix_now(strategy, ny, int(g.get("vix_max_age_min", 20))) if hasattr(io, "vix_now") else None
        except Exception:
            ctx.vix_now = None                                          # VIX 조회 실패/오래됨은 주문 없음 (전략이 신호 없음으로 보고)
    if hasattr(strategy, "wants_cancel_all") and strategy.wants_cancel_all(ctx):
        mine_open = [it for it in rows if it["state"] in ("ACKED", "PARTIAL")]
        if mine_open and live and not sc.get("sell_enabled"):
            report["signals"].append({"cancel": "NOT_SENT_SELL_DISABLED_IN_CONFIG", "count": len(mine_open)})
        elif mine_open:
            if _after_cancel:
                report.update(status="BLOCKED", reason="CANCEL_LOOP_GUARD"); return report
            out = cancel_open_orders(strategy, sc, db, io, transport, mine_open, snap, report, live=live)
            if out == "STOP":
                report.setdefault("status", "OK"); return report
            if out == "RERUN":
                r = run_strategy(strategy, sc, g, db, sessions, io, now, live=live, transport=transport,
                                 arm_token=arm_token, _after_cancel=True)
                r["orders"] = report["orders"] + r.get("orders", [])              # 취소 기록을 다시 실행한 결과 앞에 붙인다
                r["broker_orders_sent"] = r.get("broker_orders_sent", 0) + report["broker_orders_sent"]
                r["notes"] = report.get("notes", []) + r.get("notes", [])
                return r
    # 키움 주문가능액(fc_ord_alowa)은 접수된 매수(지정가·LOC 모두)를 이미 차감해서 돌려준다 (2026-12-05 실측: A 5건 $892 -> 주문가능액 $897 감소).
    # 전략마다 snapshot 을 새로 조회하므로 앞 전략이 낸 주문도 이미 그 숫자에 들어 있다 -> 접수된 열린 매수를 또 빼면 이중 차감.
    # 조회 시작(snap_t0) 이후에 전송된 매수만 예약으로 뺀다 (보통 0). 같은 전략이 이번 실행에서 내는 주문은 아래 cash_left -= 로 차감한다.
    reserved = sum((dec(it["limit_price"], "P") * (it["qty"] - it["filled_qty"])
                    for it in journal.intents(db)
                    if it["state"] in ("ACKED", "PARTIAL") and it["side"] == "BUY" and _sent_after(it, snap_t0)), Decimal("0"))
    cash_left = snap.cash_orderable - reserved
    pending_buy_usd = sum((dec(it["limit_price"], "P") * (it["qty"] - it["filled_qty"]) for it in rows
                           if it["state"] in ("ACKED", "PARTIAL") and it["side"] == "BUY"), Decimal("0"))
    buffer_ok = (s["close"] - ny).total_seconds() > int(g.get("close_buffer_min", 5)) * 60

    plans = list(strategy.plan_orders(ctx))
    sell_floor = lowest_open_sell(strategy, db, today, hist, snap, plans, existing, live, sc)
    for plan in plans:
        if plan.slot in existing:
            continue
        if plan.side == "BUY" and sell_floor is not None and plan.price >= sell_floor:
            newp = sell_floor - CENT                                    # 자전거래 회피: 같은 종목 미체결 매도보다 낮게 (LOC 는 종가가 그 아래면 똑같이 체결)
            if newp > 0:
                note = f"{plan.note} [자전거래 회피: 매수가 {plan.price}->{newp}, 같은 종목 최저 매도 {sell_floor}]".strip()
                report.setdefault("notes", []).append(f"{plan.slot} 매수가 {plan.price} -> {newp} (같은 종목 최저 매도 {sell_floor} 보다 낮춤, 자전거래 회피)")
                plan = replace(plan, price=newp, note=note)
        if plan.side == "SELL" and live and not sc.get("sell_enabled"):
            report["signals"].append({"slot": plan.slot, "qty": plan.qty, "type": plan.order_type,
                                      "price": str(plan.price), "transmit": "NOT_SENT_SELL_DISABLED_IN_CONFIG"})
            continue
        if not buffer_ok:
            continue                                                    # 장 마감 N분 전부터 신규 제출 금지
        item = {"slot": plan.slot, "type": plan.order_type, "price": str(plan.price), "qty": plan.qty}
        why = check_plan(plan, snap, cash_left, sc, g, ledger["shares"], pending_buy_usd)
        if (why == "SKIPPED_INSUFFICIENT_ORDERABLE_CASH" and plan.side == "BUY" and plan.slot == "A" and not _after_cancel
                and (sc.get("params") or {}).get("cancel_b_for_a") is True):
            # [2026-12-05] A 에 돈이 모자란데 같은 전략의 접수 B(미체결)가 돈을 묶고 있으면: B 취소 -> A 전송 -> 남은 돈으로 B 다시(B2)
            b_open = [it for it in rows if it["slot"] == "B" and it["side"] == "BUY" and it["state"] == "ACKED" and it["filled_qty"] == 0
                      and it["trading_day"] == today and it["broker_order_no"]]
            freed = sum((dec(it["limit_price"], "P") * it["qty"] for it in b_open), Decimal("0"))
            if b_open and cash_left + freed >= plan.price * plan.qty:
                if not live:
                    report.setdefault("notes", []).append("A 현금부족: 실전이면 미체결 B 를 취소하고 A 를 낸 뒤 남은 돈으로 B2 를 다시 냄 (dry-run 은 취소하지 않음)")
                else:
                    out = cancel_open_orders(strategy, sc, db, io, transport, b_open, snap, report, live=live)
                    if out == "STOP":
                        report.setdefault("status", "OK"); return report
                    if out == "RERUN":
                        r = run_strategy(strategy, sc, g, db, sessions, io, now, live=live, transport=transport,
                                         arm_token=arm_token, _after_cancel=True,
                                         _rebuy={"price": str(b_open[0]["limit_price"]), "qty": int(b_open[0]["qty"])})
                        r["orders"] = report["orders"] + r.get("orders", [])
                        r["broker_orders_sent"] = r.get("broker_orders_sent", 0) + report["broker_orders_sent"]
                        r["notes"] = report.get("notes", []) + r.get("notes", [])
                        return r
        if why:
            item["status"] = why; report["orders"].append(item)
            if live:                                                    # 실전 실행에서만 기록(아침 메일 안내용)
                journal.record_skip(db, strategy_id=strategy.strategy_id, trading_day=today, plan=plan, reason=why,
                                    detail=json.dumps(skip_detail(why, plan, snap, cash_left, sc, pending_buy_usd)))
            continue
        if transport is None:
            item["status"] = "DRY_RUN_NO_TRANSPORT"; report["orders"].append(item); continue
        try:
            req = transport.build(strategy, plan, live=live)
        except Blocked as exc:
            item["status"] = "BLOCKED_" + str(exc); report["orders"].append(item); continue
        item["request"] = req
        if not live:
            item["status"] = "DRY_RUN_NOT_SENT"
            if hasattr(transport, "preview"):
                try:
                    item["cli_preview"] = transport.preview(req)
                except Exception as exc:
                    item["cli_preview"] = {"error": type(exc).__name__}
            report["orders"].append(item); continue
        try:
            key = journal.reserve(db, strategy_id=strategy.strategy_id, symbol=strategy.symbol,
                                  trading_day=today, plan=plan)
        except Blocked as exc:
            item["status"] = "BLOCKED_" + str(exc); report["orders"].append(item); continue
        journal.set_meta(db, key, request_json=json.dumps(req))
        if not journal.claim_send(db, key):
            item["status"] = "BLOCKED_DUPLICATE_SEND"; report["orders"].append(item); continue
        try:
            resp = transport.send(req)                                  # 전체 시스템에서 유일한 실주문 지점
            report["broker_orders_sent"] += 1
        except BaseException as exc:                                    # 타임아웃/예외: 접수 여부 불명 -> UNKNOWN 유지
            journal.set_meta(db, key, response_json=json.dumps({"exception": type(exc).__name__}), sent_utc=now_utc())
            item.update(status="UNKNOWN_EXCEPTION_NO_RETRY", intent_key=key)
            report["orders"].append(item)
            report.update(status="BLOCKED", reason="SEND_EXCEPTION_UNKNOWN_STATE_MANUAL_RECONCILE_REQUIRED")
            return report
        state, ord_no, why2 = classify_ack(resp)
        if state == "ACKED" and _dup_order_no(db, key, today, ord_no):
            state, ord_no, why2 = "UNKNOWN", None, "DUPLICATE_BROKER_ORDER_NO_ACROSS_INTENTS"
        body = getattr(resp, "body", resp)
        journal.set_meta(db, key, response_json=json.dumps(body, default=str), sent_utc=now_utc())
        if state == "ACKED":
            journal.set_state(db, key, "ACKED", broker_order_no=ord_no, expect=("UNKNOWN",))
            cash_left -= plan.price * plan.qty
            if plan.side == "BUY":
                pending_buy_usd += plan.price * plan.qty
            if _rebuy and plan.slot == "A" and plan.side == "BUY":       # 취소했던 B 를 A 다음에 남은 돈으로 다시 냄 (슬롯 B2, 같은 가격, 살 수 있는 만큼)
                bp = dec(_rebuy["price"], "P")
                q = min(int(_rebuy["qty"]), int(cash_left // bp)) if bp > 0 else 0
                if q >= 1:
                    plans.append(OrderPlan("B2", "BUY", q, "LIMIT", bp, "B 취소 후 재주문(A 먼저)"))
                else:
                    report.setdefault("notes", []).append("B 재주문 없음: A 를 낸 뒤 남은 돈으로 1주도 못 삼")
        elif state == "REJECTED":
            journal.set_state(db, key, "REJECTED", expect=("UNKNOWN",))
        item.update(status=state, reason=why2, intent_key=key, broker_order_no=ord_no)
        report["orders"].append(item)
        if state == "UNKNOWN":
            report.update(status="BLOCKED", reason="ACK_UNCLEAR_MANUAL_RECONCILE_REQUIRED")
            return report

    report["signals"].extend(strategy.sell_signals(ctx))
    report.setdefault("status", "OK")
    return report
