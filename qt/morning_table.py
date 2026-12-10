#!/usr/bin/env python3
"""아침 리포트 맨 앞 요약표 (읽기 전용, 주문 없음): 켜진 전략별 체결/미체결 매수·매도 건수.
기준일 = 가장 최근 뉴욕 거래일(장이 열리기 전이면 직전 거래일). 한국 기준으로는 그 거래일의 전날 밤 B 주문 + 새벽 LOC 주문이 한 묶음.
  - 체결: 키움 주문내역의 체결수량 >= 주문수량 (내역이 없으면 저널의 상태/체결수량)
  - 미체결: 그 외 (부분체결 포함, 장 마감 후 소멸·취소 포함)
  - 이월: 기준일 이전에 낸 주문이 아직 걸려 있는 것 (익절 지정가 등)
  - 건너뜀: 안전검사/현금 부족 등으로 주문이 나가지 못한 건
nq30 은 별도 프로그램이라 그 저널(kiwoom_journal.jsonl)을 읽어 같은 방식으로 한 줄로 합산한다.
"""
import json
import unicodedata
from datetime import datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

NQ30_JOURNAL = "~/nq30_quant/kiwoom_journal.jsonl"
SENT = ("ACKED", "PARTIAL", "FILLED", "CANCELLED", "UNKNOWN")


def _int(v):
    try:
        return int(Decimal(str(v)))
    except Exception:
        return 0


def fill_kind(qty, filled_qty, state, row):
    """'filled' | 'partial' | 'open' | 'unsent'. 키움 내역(row)이 있으면 그 값을 우선한다."""
    if state in ("REJECTED", "RESERVED"):
        return "unsent"
    if row is not None:
        q, f = _int(row.get("ord_qty")), _int(row.get("cntr_qty"))
        return "filled" if f >= q > 0 else "partial" if f > 0 else "open"
    if state == "FILLED" or (filled_qty and filled_qty >= qty):
        return "filled"
    return "partial" if filled_qty else "open"


def ref_trading_day(now_ny, sessions):
    d = now_ny.date()
    if now_ny.time() < time(9, 30):
        d -= timedelta(days=1)
    return sessions.last_session_on_or_before(d)


def tally(items, ref_day):
    """items: dict(day, side, kind, state, qty, desc). -> 집계 dict"""
    t = dict(bf=0, sf=0, bo=0, so=0, carry_b=0, carry_s=0, unsent=0, unknown=0, sent=[], open_lines=[], carry_lines=[])
    for it in items:
        side = "b" if it["side"] == "BUY" else "s"
        k = it["kind"]
        if it["state"] == "UNKNOWN":
            t["unknown"] += 1
        if k == "unsent":
            if it["day"] == ref_day:
                t["unsent"] += 1
            continue
        if it["day"] == ref_day:
            t["sent"].append(it.get("slot") or "?")
            if k == "filled":
                t[side + "f"] += 1
            else:
                t[side + "o"] += 1
                t["open_lines"].append(it["desc"] + (" (부분체결)" if k == "partial" else ""))
        elif it["day"] < ref_day and k != "filled" and it["state"] in ("ACKED", "PARTIAL"):
            t["carry_" + side] += 1
            t["carry_lines"].append(it["desc"])
    return t


def _w(s):
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in s)


def _pad(s, n):
    return s + " " * max(0, n - _w(s))


def sent_text(t):
    """기준일에 실제 전송된 주문: 슬롯 이름(A,B,S...) 또는 건수. 없으면 '없음'."""
    n = len(t["sent"])
    if n == 0:
        return "없음"
    if n <= 4 and all(len(x) <= 3 for x in t["sent"]):
        return ",".join(sorted(t["sent"]))
    return f"{n}건"


SKIP_LABELS = {
    "SKIPPED_INSUFFICIENT_ORDERABLE_CASH": "현금부족",
    "SKIPPED_BUDGET_BELOW_ONE_SHARE": "예산으로 1주 미만",
    "SKIPPED_OVER_NOTIONAL_CAP": "1건 한도초과",
    "SKIPPED_PRICE_ABOVE_QUOTE_PREMIUM": "호가 괴리",
    "SKIPPED_OVER_TOTAL_INVESTED_CAP": "총매입 한도초과",
}


def skip_text(skips):
    """skips: 건수(int) 또는 {사유코드: 건수}. 사유가 있으면 '건너뜀 2(현금부족 2)' 형태."""
    if not skips:
        return ""
    if isinstance(skips, dict):
        parts = [f"{SKIP_LABELS.get(k, str(k).replace('SKIPPED_', ''))} {n}" for k, n in sorted(skips.items())]
        return f"건너뜀 {sum(skips.values())}({', '.join(parts)})"
    return f"건너뜀 {skips}"


def note_text(t, skips):
    bits = []
    if skips:
        bits.append(skip_text(skips))
    if t["unsent"]:
        bits.append(f"전송거절 {t['unsent']}")
    if t["unknown"]:
        bits.append(f"⚠접수불명 {t['unknown']}")
    if t["carry_b"] or t["carry_s"]:
        bits.append(f"이월 매수{t['carry_b']}/매도{t['carry_s']}")
    return ", ".join(bits) or "-"


def render_table(ref_day, rows):
    """rows: [(label, tally, skips)] -> 텍스트"""
    head = ("전략", "나간주문", "체결매수", "체결매도", "미체결매수", "미체결매도", "비고")
    body = [(lab, sent_text(t), str(t["bf"]), str(t["sf"]), str(t["bo"]), str(t["so"]), note_text(t, sk)) for lab, t, sk in rows]
    tot = [sum(t[k] for _, t, _ in rows) for k in ("bf", "sf", "bo", "so")]
    body.append(("합계", f"{sum(len(t['sent']) for _, t, _ in rows)}건", *map(str, tot), ""))
    widths = [max(_w(r[i]) for r in [head] + body) for i in range(6)]
    fmt = lambda r: " | ".join(_pad(r[i], widths[i]) for i in range(6)) + " | " + r[6]
    out = [f"■ 어제 체결/미체결 요약 (뉴욕 {ref_day} 거래일: 전날 밤 B + 새벽 LOC, 건수 기준)", fmt(head), "-" * (sum(widths) + 15)]
    out += [fmt(r) for r in body]
    detail = []
    for lab, t, _ in rows:
        for line in t["open_lines"][:8]:
            detail.append(f"  · {lab} 미체결: {line}")
        for line in t["carry_lines"][:4]:
            detail.append(f"  · {lab} 이월: {line}")
    if detail:
        out.append("")
        out += detail
    out.append("  (미체결 = 부분체결 포함. LOC/지정가는 장 마감 후 소멸하므로 미체결이면 그날은 체결 못 한 것. 이월 = 전날 이전에 낸 주문이 아직 걸려 있음)")
    return "\n".join(out)


SLOT_KO = {"S": "익절", "X": "전량청산", "P1": "매도1", "P2": "매도2", "P3": "매도3"}
TYPE_KO = {"LIMIT": "지정가", "LOC": "LOC"}


def _desc(it_slot, side, qty, otype, price):
    kind = TYPE_KO.get(str(otype).upper(), str(otype))
    label = SLOT_KO.get(it_slot, it_slot) if side == "SELL" else it_slot
    return f"{label} {'매수' if side == 'BUY' else '매도'} {qty}주 {kind} @ {Decimal(str(price)).quantize(Decimal('0.01'))}"


def _orders_retry(io, st, sleep=None):
    """키움 주문내역 조회(읽기 전용). 429(초당 요청 한도)·시간초과면 잠깐 쉬고 최대 3번 다시 시도한다. [2026-12-06]"""
    import time as _time
    sleep = sleep or _time.sleep
    last = None
    for wait in (0.0, 0.5, 1.5, 3.0):
        if wait:
            sleep(wait)
        try:
            return io.orders(st)
        except Exception as exc:
            last = exc
            msg = f"{type(exc).__name__}: {exc}"
            if not ("429" in msg or "Timeout" in msg or "timed out" in msg):
                raise                                              # 한도·시간초과가 아닌 오류는 바로 올린다
    raise last


def qt_items(rows, hist):
    by = {(str(r.get("ord_dt", "")).strip(), str(r.get("ord_no", "")).strip()): r for r in hist}
    out = []
    for it in rows:
        row = by.get((it["trading_day"], it["broker_order_no"] or ""))
        if row is None and it["broker_order_no"]:                  # 키움 주문일은 한국 날짜일 수 있어 번호로도 찾는다
            row = next((r for (d, n), r in by.items() if n == it["broker_order_no"]), None)
        out.append(dict(day=it["trading_day"], slot=it["slot"], side=it["side"], state=it["state"], qty=it["qty"],
                        kind=fill_kind(it["qty"], it["filled_qty"], it["state"], row),
                        desc=_desc(it["slot"], it["side"], it["qty"], it["order_type"], it["limit_price"])))
    return out


def nq30_items(jrows, hist_by_no):
    latest = {}
    for r in jrows:
        latest[r["key"]] = r
    out = []
    for r in latest.values():
        if r.get("state") in ("RESERVED", "MANUAL_SYNC", "PREVIEW") or not r.get("ny_day"):
            continue
        if r["state"] == "SKIPPED":
            continue
        row = hist_by_no.get(str(r.get("ord_no", "")).strip())
        out.append(dict(day=r["ny_day"].replace("-", ""), slot=r["key"].split(":")[-1], side=r["side"], state=r["state"], qty=r["qty"],
                        kind=fill_kind(r["qty"], 0, r["state"], row),
                        desc=f"{r['ticker']} {r['key'].split(':')[-1]} {'매수' if r['side'] == 'BUY' else '매도'} {r['qty']}주 {str(r.get('order_type', 'limit')).upper()} @ {float(r['price']):.2f}"))
    return out


def build(config_path, io_factory=None, now_ny=None, sessions=None, nq30_path=NQ30_JOURNAL):
    from .core import journal
    from .core.broker import KiwoomIO, XnysSession
    from .core.common import NY
    from .report import enabled_ids
    from .strategies import load_strategy
    cfg = json.loads(Path(config_path).expanduser().read_text())
    gl = cfg.get("global", {})
    db = gl.get("journal_path", "~/stock_quant/qt_state/journal.sqlite3")
    journal.initialize(db)
    now_ny = now_ny or datetime.now(NY)
    sessions = sessions or XnysSession()
    ref = ref_trading_day(now_ny, sessions)
    ref_day = ref.strftime("%Y%m%d")
    try:
        io = (io_factory or KiwoomIO)(gl.get("profile", "quant_bin"))
    except Exception:
        io = None
    out_rows = []
    for sid in enabled_ids(cfg):
        sc = cfg["strategies"][sid]
        try:
            st = load_strategy(sid, sc)
            rows = journal.intents(db, sid)
            hist = _orders_retry(io, st) if io else []
            if io:
                import time as _time
                _time.sleep(0.3)                                   # 전략 사이 간격: 키움 초당 5건 한도 회피 [2026-12-06]
            t = tally(qt_items(rows, hist), ref_day)
            sent = {(i["trading_day"], i["slot"]) for i in rows}
            skips = {}
            seen = set()
            for k in journal.recent_skips(db, sid, ref_day):
                key = (k["trading_day"], k["slot"])
                if k["trading_day"] == ref_day and key not in sent and key not in seen:
                    seen.add(key)
                    skips[k["reason"]] = skips.get(k["reason"], 0) + 1
            out_rows.append((sid, t, skips))
        except Exception as exc:
            import sys
            print(f"[요약표] {sid} 조회 실패: {type(exc).__name__}: {exc}", file=sys.stderr)
            out_rows.append((sid + "(조회실패)", tally([], ref_day), 0))
    p = Path(nq30_path).expanduser()
    if p.is_file():
        try:
            jrows = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]
            cand = [r for r in jrows if r.get("ny_day", "").replace("-", "") == ref_day and r.get("ticker")]
            hist_by_no = {}
            if io:
                for tk in sorted({r["ticker"] for r in cand}):
                    try:
                        for r in io.orders(SimpleNamespace(symbol=tk.upper(), history_start=ref_day)):
                            hist_by_no[str(r.get("ord_no", "")).strip()] = r
                    except Exception:
                        pass
            nt = tally([x for x in nq30_items(jrows, hist_by_no) if x["day"] == ref_day], ref_day)   # nq30 주문은 당일 소멸이라 이월 집계 안 함
            out_rows.append(("nq30", nt, 0))
        except Exception:
            out_rows.append(("nq30(조회실패)", tally([], ref_day), 0))
    text = render_table(ref_day, out_rows)
    try:                                                              # [2026-12-04] 정리 루틴 한 줄
        from .core import sweep
        text += "\n  " + sweep.summary_line(db, now_ny)
    except Exception:
        pass
    return text


def section(config_path):
    try:
        return build(config_path)
    except Exception as exc:
        return f"■ 어제 체결/미체결 요약 생성 실패 ({type(exc).__name__}) ⚠"


if __name__ == "__main__":                      # 미리보기: python -m qt.morning_table  (화면에만 출력, 메일 발송 없음)
    print(section(str(Path.home() / "stock_quant/qt_config.json")))
