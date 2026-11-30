#!/usr/bin/env python3
"""주간 매매실적 리포트 (읽기 전용, 주문 없음) -> 메일 + 텔레그램.
  python -m qt.weekly_report                 지난주(뉴욕 월~금) 실적을 화면에 출력
  python -m qt.weekly_report --send          메일 + 텔레그램 발송
  python -m qt.weekly_report --week-of 2026-11-13   그 날짜가 속한 주(토/일이면 그 주, 평일이면 지난주)
  python -m qt.weekly_report --source journal       계좌 전체 대신 프로그램(qt) 주문만
자동 발송: bash ~/stock_quant/qt/setup_weekly.sh (한국시간 토·일 08:00)

대상 (기본 --source account)
- 키움 계좌의 해외주식 주문내역 전체(종목 필터 없음): 프로그램 자동주문 + 키움 앱 수동주문 + 다른 프로그램 주문.
  체결 내역에 '자동'(qt 저널에 있는 주문번호) / '수동' 구분 표시. 국내주식은 포함하지 않음.
- 키움 조회가 실패하면 qt 저널(프로그램 주문)만으로 계산하고 경고를 붙인다.

계산 기준
- 매수/매도 횟수 = 체결된 주문 건수(부분체결 포함), 금액 = 체결수량 x 체결단가 (통화별, 대부분 USD)
- 실현손익 = (매도 체결단가 - 그 시점 이동평균 단가) x 매도수량.
  평균단가는 기준일(설정 weekly.base_date, 없으면 전략 history_start 중 가장 이른 날)부터 키움 체결을 순서대로 다시 계산.
  기준일 이전부터 갖고 있던 종목은 설정 weekly.base_positions {"티커": {"shares": N, "avg_cost": "가격"}} 로 시작 수량/단가를 넣는다.
  다시 계산한 수량이 현재 키움 잔고와 다르면 그 종목에 ⚠ 경고 (기준일 이전 보유분이 빠진 경우 등).
- 총 투입금액 = 매수금액 합, 총 수익금액 = 이익 난 매도 합, 총 손실금액 = 손실 난 매도 합, 총 손익금액 = 합계
- 수익률 = 총 손익금액 / 매도한 주식의 매입원가 (실현 수익률). 투입금액 대비 비율도 참고로 표시
- 수수료/세금/환율은 반영하지 않음 (체결가 기준). 키움 주문내역의 ord_dt 는 뉴욕 거래일(엔진 대사와 같은 키).
"""
import argparse
import json
import sys
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from .core import journal
from .core.common import CENT, NY

CONFIG = str(Path.home() / "stock_quant/qt_config.json")
Z = Decimal("0")


# ---------- 기간 ----------
def week_range(today):
    """보고 대상 주의 (월, 금). 토/일이면 그 주, 월~금이면 지난주 (수동 실행용)."""
    wd = today.weekday()                                  # 월=0 ... 일=6
    monday = today - timedelta(days=wd) if wd >= 5 else today - timedelta(days=wd + 7)
    return monday, monday + timedelta(days=4)


def _d(v):
    try:
        return Decimal(str(v).replace(",", "").strip().lstrip("+"))
    except Exception:
        return Z


def _sort_t(ord_dt, ord_time):
    """같은 뉴욕 거래일 안의 순서. ord_time 은 한국시각이라 정규장(23:30~06:00 KST)은 자정을 넘는다:
    12시 이후(저녁) -> 자정 이후(새벽) 순."""
    t = str(ord_time or "").strip()
    return f"{ord_dt}{'0' if t >= '12' else '1'}{t}"


# ---------- 키움 계좌 전체 ----------
def account_orders(io, start, end):
    """키움 해외주식 주문내역 전체 (종목 필터 없음). KiwoomIO.orders 와 같은 API/페이지 검사."""
    from .core.broker import ORDERS_API_ID, ORDERS_PATH
    rows, seen, pages, has_next = [], set(), 0, True
    for resp in io.client.iterate_pages(api_id=ORDERS_API_ID, path=ORDERS_PATH, method="POST",
                                        body={"strt_dt": start, "end_dt": end}, max_pages=0):
        pages += 1
        if pages > 100 or not has_next:
            raise RuntimeError("ORDER_HISTORY_PAGING_ANOMALY")
        b = resp.body
        if not isinstance(b, dict) or str(b.get("return_code")) != "0" or not isinstance(b.get("result_list"), list):
            raise RuntimeError("ORDER_HISTORY_BAD_RESPONSE")
        rows.extend(x for x in b["result_list"] if isinstance(x, dict))
        has_next = bool(resp.continuation.has_next)
        if has_next:
            k = resp.continuation.next_key
            if not k or k in seen:
                raise RuntimeError("ORDER_HISTORY_BAD_CURSOR")
            seen.add(k)
    if pages == 0 or has_next:
        raise RuntimeError("ORDER_HISTORY_INCOMPLETE")
    return rows


def account_balance(io):
    """{티커: 보유수량} (당일 체결 포함 poss_qty)."""
    out = {}
    for x in io._cli("accounts", "balance").get("result_list", []):
        if isinstance(x, dict) and str(x.get("stk_cd", "")).strip():
            out[str(x["stk_cd"]).strip().upper()] = int(_d(x.get("poss_qty")))
    return out


def account_fills(hist, auto_nos=()):
    """키움 주문내역 -> 체결 목록 (주문번호 중복 제거, 체결 0 제외)."""
    out, seen = [], set()
    for r in hist:
        day, no = str(r.get("ord_dt", "")).strip(), str(r.get("ord_no", "")).strip()
        side = {"매수": "BUY", "매도": "SELL"}.get(str(r.get("slby_tp_nm", "")).strip())
        q, px = int(_d(r.get("cntr_qty"))), _d(r.get("cntr_uv"))
        if (day, no) in seen or side is None or q <= 0 or px <= 0:
            continue
        seen.add((day, no))
        out.append({"day": day, "side": side, "qty": q, "price": px,
                    "symbol": str(r.get("stk_cd", "")).strip().upper(), "name": str(r.get("stk_nm", "")).strip(),
                    "cur": str(r.get("crnc_code", "") or "USD").strip() or "USD",
                    "how": "자동" if no in auto_nos else "수동", "no": no, "t": _sort_t(day, r.get("ord_time"))})
    out.sort(key=lambda f: f["t"])
    return out


# ---------- 저널(프로그램 주문) ----------
def fills_of(rows, hist):
    """qt 주문 의도 + (있으면) 키움 주문내역 -> 체결 목록 (시간순). 키움 체결수량/단가 우선."""
    by = {(str(r.get("ord_dt", "")).strip(), str(r.get("ord_no", "")).strip()): r for r in hist}
    out = []
    for it in rows:
        q, px, src = it["filled_qty"] or 0, _d(it["fill_price"]) if it["fill_price"] else Z, "저널"
        row = by.get((it["trading_day"], (it["broker_order_no"] or "").strip()))
        if row is not None:
            kq, kp = int(_d(row.get("cntr_qty"))), _d(row.get("cntr_uv"))
            if kq > 0 and kp > 0:
                q, px, src = kq, kp, "키움"
        if q > 0 and px > 0:
            out.append({"day": it["trading_day"], "side": it["side"], "qty": q, "price": px,
                        "symbol": it.get("symbol", ""), "name": "", "cur": "USD", "how": "자동",
                        "no": it["broker_order_no"] or "", "slot": it["slot"], "src": src,
                        "t": it["sent_utc"] or it["created_utc"]})
    out.sort(key=lambda f: (f["day"], f["t"]))
    return out


def unconfirmed(rows, hist, start, end):
    """기간 안에 전송됐지만 체결 여부를 확인하지 못한 qt 주문 (키움 내역 없음 + 저널 미확정)."""
    by = {(str(r.get("ord_dt", "")).strip(), str(r.get("ord_no", "")).strip()) for r in hist}
    return [it for it in rows if start <= it["trading_day"] <= end and it["state"] in ("ACKED", "UNKNOWN", "PARTIAL")
            and (it["trading_day"], (it["broker_order_no"] or "").strip()) not in by]


# ---------- 계산 ----------
def replay(fills, init_shares, init_avg, rebase=None):
    """이동평균으로 매도마다 'cost'(매입원가), 'pnl'(실현손익)을 붙인다. (fills, 최종 보유수량, 보유 초과 매도 여부)"""
    if rebase:
        shares, cost = rebase["shares"], _d(rebase["avg_cost"]) * rebase["shares"]
        cut = rebase["trading_day"]
        fills = [f for f in fills if f["day"] > cut or (f["day"] == cut and f["t"] > rebase["created_utc"])]
    else:
        shares, cost = init_shares, init_avg * init_shares
    oversold = False
    for f in fills:
        if f["side"] == "BUY":
            shares += f["qty"]; cost += f["price"] * f["qty"]
        else:
            avg = cost / shares if shares else Z
            if f["qty"] > shares:
                oversold = True                            # 기준일 이전 보유분 -> 매입원가를 알 수 없음
            f["cost"] = avg * f["qty"]
            f["pnl"] = (f["price"] - avg) * f["qty"]
            shares = max(shares - f["qty"], 0); cost = avg * shares
    return fills, shares, oversold


def realize(fills, init_shares, init_avg, rebase=None):
    return replay(fills, init_shares, init_avg, rebase)[0]


def summarize(symbol, fills, start, end, name="", cur="USD"):
    wk = [f for f in fills if start <= f["day"] <= end]
    b = [f for f in wk if f["side"] == "BUY"]
    s = [f for f in wk if f["side"] == "SELL"]
    return {"symbol": symbol, "name": name, "cur": cur,
            "buy_n": len(b), "buy_qty": sum(f["qty"] for f in b), "buy_amt": sum((f["price"] * f["qty"] for f in b), Z),
            "sell_n": len(s), "sell_qty": sum(f["qty"] for f in s), "sell_amt": sum((f["price"] * f["qty"] for f in s), Z),
            "sell_cost": sum((f.get("cost", Z) for f in s), Z),
            "profit": sum((f["pnl"] for f in s if f.get("pnl", Z) > 0), Z),
            "loss": sum((f["pnl"] for f in s if f.get("pnl", Z) < 0), Z),
            "pnl": sum((f.get("pnl", Z) for f in s), Z),
            "fills": wk}


# ---------- 표시 ----------
def money(x, cur="USD"):
    x = Decimal(x).quantize(CENT, rounding=ROUND_HALF_UP)
    sym = "$" if cur == "USD" else cur + " "
    return ("-" if x < 0 else "") + sym + f"{abs(x):,.2f}"


usd = money


def sgn(x, cur="USD"):
    x = Decimal(x).quantize(CENT, rounding=ROUND_HALF_UP)
    return ("+" if x > 0 else "") + money(x, cur)


def pct(n, d):
    if not d:
        return "-"
    p = (Decimal(n) / Decimal(d) * 100).quantize(CENT, rounding=ROUND_HALF_UP)
    return ("+" if p > 0 else "") + f"{p}%"


def build_text(start, end, items, warns, now_kst, scope="계좌 전체(해외주식)"):
    day = lambda d: f"{d[:4]}-{d[4:6]}-{d[6:]}"
    out = [f"=== 주간 매매실적 {day(start)}(월) ~ {day(end)}(금) · 뉴욕 거래일 기준 ===",
           f"(대상: {scope} · 작성 {now_kst:%Y-%m-%d %H:%M} 한국시간 · 수수료/세금 미반영)", ""]
    active = sorted([x for x in items if x["buy_n"] or x["sell_n"]], key=lambda x: (x["cur"], x["symbol"]))
    out.append("[종목별]")
    if not active:
        out.append("  이번 주 체결된 매매가 없습니다.")
    for x in active:
        c = x["cur"]
        out.append(f"■ {x['symbol']}" + (f" {x['name']}" if x["name"] else ""))
        out.append(f"  매수 {x['buy_n']}회 ({x['buy_qty']}주)  {money(x['buy_amt'], c)}")
        out.append(f"  매도 {x['sell_n']}회 ({x['sell_qty']}주)  {money(x['sell_amt'], c)}")
        out.append(f"  수익금액 {sgn(x['pnl'], c)}" + (f"  (수익률 {pct(x['pnl'], x['sell_cost'])})" if x["sell_n"] else ""))
    curs = sorted({x["cur"] for x in active}) or ["USD"]
    for c in curs:
        mine = [x for x in items if x["cur"] == c]
        T = lambda k: sum((x[k] for x in mine), Z)
        inv, pr, ls, pl, sc = T("buy_amt"), T("profit"), T("loss"), T("pnl"), T("sell_cost")
        out += ["", "[합계]" if len(curs) == 1 else f"[합계 {c}]",
                f"  총 투입금액   {money(inv, c)}",
                f"  총 수익금액   {sgn(pr, c)}",
                f"  총 손실금액   {sgn(ls, c)}",
                f"  총 손익금액   {sgn(pl, c)}",
                f"  수익률        {pct(pl, sc)}  (손익 ÷ 매도분 매입원가 {money(sc, c)})",
                f"  투입금액 대비 {pct(pl, inv)}"]
    if active:
        out += ["", "[체결 내역]", "  날짜      종목   구분 방식 수량  체결가      금액         손익"]
        rows = sorted((f for x in active for f in x["fills"]), key=lambda f: f["t"])
        cur_of = {x["symbol"]: x["cur"] for x in active}
        for f in rows:
            c = cur_of.get(f["symbol"], "USD")
            pnl = sgn(f["pnl"], c) if f["side"] == "SELL" else ""
            out.append(f"  {f['day']}  {f['symbol']:<6} {'매수' if f['side'] == 'BUY' else '매도'}  {f['how']}  "
                       f"{f['qty']:>4}  {money(f['price'], c):>10}  {money(f['price'] * f['qty'], c):>11}  {pnl}")
    if warns:
        out += [""] + ["⚠ " + w for w in warns]
    return "\n".join(out)


# ---------- 조립 ----------
def _cfg(config_path):
    cfg = json.loads(Path(config_path).expanduser().read_text())
    gl = cfg.get("global", {})
    db = gl.get("journal_path", "~/stock_quant/qt_state/journal.sqlite3")
    journal.initialize(db)
    return cfg, gl, db


def base_date(cfg):
    w = cfg.get("weekly", {})
    if w.get("base_date"):
        return str(w["base_date"]).replace("-", "")
    starts = [str(sc.get("history_start")) for sc in cfg["strategies"].values() if sc.get("history_start")]
    return min(starts) if starts else "20260101"


def collect_account(config_path, start, end, io=None):
    """계좌 전체 (키움 주문내역). io 는 테스트용으로 주입 가능."""
    cfg, gl, db = _cfg(config_path)
    if io is None:
        from .core.broker import KiwoomIO
        io = KiwoomIO(gl.get("profile", "quant_bin"))
    since = min(base_date(cfg), start)
    hist = account_orders(io, since, end)
    auto = {it["broker_order_no"].strip() for it in journal.intents(db) if it["broker_order_no"]}
    fills = account_fills(hist, auto)
    base = cfg.get("weekly", {}).get("base_positions", {})
    try:
        bal = account_balance(io)
    except Exception:
        bal = None
    items, warns = [], []
    for sym in sorted({f["symbol"] for f in fills}):
        fs = [f for f in fills if f["symbol"] == sym]
        if not any(start <= f["day"] <= end for f in fs):
            continue
        bp = base.get(sym, {})
        fs, shares, oversold = replay(fs, int(bp.get("shares", 0)), _d(bp.get("avg_cost", 0)))
        sold = any(f["side"] == "SELL" and start <= f["day"] <= end for f in fs)
        if oversold or (bal is not None and sold and bal.get(sym, 0) != shares):
            warns.append(f"{sym}: 평균단가 계산 수량({shares}주)이 키움 잔고({bal.get(sym, 0) if bal else '?'}주)와 다름 - "
                         f"{since} 이전 보유분은 설정 weekly.base_positions 에 넣어야 수익금액이 정확합니다")
        items.append(summarize(sym, fs, start, end, fs[0]["name"], fs[0]["cur"]))
    return items, warns


def collect_journal(config_path, start, end, use_broker=True):
    """qt 저널에 기록이 있는 전략(켜짐/꺼짐 무관)만."""
    from .strategies import load_strategy
    cfg, gl, db = _cfg(config_path)
    io, warns, items = None, [], []
    for sid, sc in cfg["strategies"].items():
        rows = journal.intents(db, sid)
        if not any(start <= r["trading_day"] <= end for r in rows):
            continue
        st = load_strategy(sid, sc)
        hist = []
        if use_broker:
            try:
                if io is None:
                    from .core.broker import KiwoomIO
                    io = KiwoomIO(gl.get("profile", "quant_bin"))
                hist = io.orders(st)
            except Exception as exc:
                warns.append(f"{st.symbol}: 키움 주문내역 조회 실패({type(exc).__name__}) - 저널 기록으로 계산")
        for it in unconfirmed(rows, hist, start, end):
            warns.append(f"{st.symbol} {it['trading_day']} {it['slot']} 주문 체결 여부 미확인 - 이번 집계에서 빠졌을 수 있음")
        fills = realize(fills_of(rows, hist), st.initial_shares, st.initial_cost, journal.last_rebase(db, sid))
        items.append(summarize(st.symbol, fills, start, end))
    return items, warns


def render(config_path=CONFIG, week_of=None, source="account", use_broker=True):
    from zoneinfo import ZoneInfo
    now_kst = datetime.now(ZoneInfo("Asia/Seoul"))
    mon, fri = week_range(week_of or now_kst.date())        # 한국 날짜 기준: 토 08:00 KST 는 뉴욕 금요일 저녁이라 뉴욕 날짜를 쓰면 지난주가 됨
    s, e = mon.strftime("%Y%m%d"), fri.strftime("%Y%m%d")
    scope = "계좌 전체(해외주식)"
    if source == "account" and use_broker:
        try:
            items, warns = collect_account(config_path, s, e)
        except Exception as exc:
            items, warns = collect_journal(config_path, s, e, use_broker=False)
            warns.insert(0, f"키움 계좌 주문내역 조회 실패({type(exc).__name__}: {exc}) - 프로그램(qt) 주문만 집계했습니다")
            scope = "프로그램(qt) 주문만"
    else:
        items, warns = collect_journal(config_path, s, e, use_broker)
        scope = "프로그램(qt) 주문만"
    usd_pl = sum((x["pnl"] for x in items if x["cur"] == "USD"), Z)
    from .mail_report import account_label
    subject = (f"[{account_label(config_path)}] 주간 매매실적 {mon:%m/%d}~{fri:%m/%d} 손익 {sgn(usd_pl)}"
               + (" ⚠" if warns else ""))                  # 계좌별 제목: [bin계좌] / [k2계좌]
    return subject, build_text(s, e, items, warns, now_kst, scope)


def main(argv=None):
    p = argparse.ArgumentParser(description="주간 매매실적 리포트 (메일 + 텔레그램)")
    p.add_argument("--config", default=CONFIG)
    p.add_argument("--send", action="store_true", help="메일 + 텔레그램 발송 (없으면 화면 출력만)")
    p.add_argument("--week-of", help="YYYY-MM-DD: 그 날짜가 속한 주(토/일이면 그 주, 평일이면 지난주)")
    p.add_argument("--source", choices=("account", "journal"), default="account",
                   help="account=키움 계좌 전체(기본), journal=프로그램(qt) 주문만")
    p.add_argument("--no-broker", action="store_true", help="키움 조회 없이 저널만 사용 (--source journal 과 같이)")
    p.add_argument("--only", choices=("mail", "telegram"), help="한쪽만 발송 (예: 텔레그램만 다시 보내기)")
    a = p.parse_args(argv)
    week_of = date.fromisoformat(a.week_of) if a.week_of else None
    try:
        subject, body = render(a.config, week_of, "journal" if a.no_broker else a.source, not a.no_broker)
    except Exception as exc:
        from .mail_report import account_label
        subject, body = (f"[{account_label(a.config)}] 주간 매매실적 생성 실패 ⚠",
                         f"리포트를 만들지 못했습니다: {type(exc).__name__}: {exc}")
    if not a.send:
        print(subject + "\n\n" + body)
        return
    from .mail_report import load_mail_cfg, notify_telegram, send
    import time
    ok = True
    if a.only != "telegram":
        try:
            send(load_mail_cfg(), subject, body)
            print("메일 발송 완료")
        except Exception as exc:
            print(f"메일 발송 실패: {type(exc).__name__}: {exc}", file=sys.stderr)
            ok = False
    if a.only != "mail":
        tg = None
        for i in range(3):                                 # 텔레그램 서버 일시 오류(502 등) 대비: 최대 3회, 30초 간격
            tg = notify_telegram(subject + "\n\n" + body)
            if tg is not False:
                break
            if i < 2:
                print("텔레그램 30초 후 다시 시도", file=sys.stderr)
                time.sleep(30)
        if tg:
            print("텔레그램 발송 완료")
        elif tg is False:
            ok = False
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
