"""[2026-12-02] 아침 리포트 맨 앞 '전날 주문 점검표' (읽기 전용, 주문 없음).
켜진 전략(NQ60 포함)별로 전날(뉴욕) 프로그램이 낸 주문의 매수·매도 체결 건수, 미체결 건수를 표로 보여 주고,
미체결·거절 주문은 아래에 사유와 함께 나열한다. 체결 여부는 키움 주문내역(체결수량·취소수량)을 기준으로 판단한다
(장 마감 뒤에는 러너가 장부를 정리하지 않으므로 장부 상태만으로는 알 수 없음).
설정 global.report_order_summary = true 인 계좌만 붙는다."""
import json
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

from .core import journal
from .core.common import NY

SLOT_NAME = {"A": "A(LOC)", "B": "B(지정가)", "B2": "B 재주문(A 먼저)", "S": "익절", "X": "청산/전환", "P1": "매도1(EMA5)", "P2": "매도2(EMA10)", "P3": "매도3(EMA20)", "E": "1차(LOC)", "L1": "1차 손절", "L2": "2차 손절",
             "L3": "3차 손절", "L4": "4차 손절", "U2": "2차 추가", "U3": "3차 추가", "U4": "4차 추가", "L": "손절"}


def _int(v):
    try:
        return int(Decimal(str(v or "0").replace(",", "").strip() or "0"))
    except Exception:
        return 0


def fetch_all_orders(io, start, end):
    """키움 주문내역 (모든 종목) start~end. 실패하면 예외."""
    from .core.broker import ORDERS_API_ID, ORDERS_PATH, is_confirmed_empty_history
    rows, seen, pages = [], set(), 0
    it = iter(io.client.iterate_pages(api_id=ORDERS_API_ID, path=ORDERS_PATH, method="POST",
                                      body={"strt_dt": start, "end_dt": end}, max_pages=0))
    while True:
        try:
            resp = next(it)
        except StopIteration:
            break
        except Exception as exc:
            if pages == 0 and is_confirmed_empty_history(exc):
                return []
            raise
        pages += 1
        if pages > 100:
            raise RuntimeError("ORDER_HISTORY_PAGING_ANOMALY")
        b = resp.body
        if not isinstance(b, dict) or str(b.get("return_code")) != "0":
            raise RuntimeError("ORDER_HISTORY_BAD_RESPONSE")
        rows.extend(b.get("result_list") or [])
        if not resp.continuation.has_next:
            break
        k = resp.continuation.next_key
        if not k or k in seen:
            raise RuntimeError("ORDER_HISTORY_BAD_CURSOR")
        seen.add(k)
    return rows


def report_day(intents, now_ny):
    """점검할 날 = 뉴욕 오늘(아침 리포트 시각엔 전날 장) 이하에서 프로그램 주문이 있었던 가장 최근 날."""
    today = now_ny.strftime("%Y%m%d")
    days = sorted({it["trading_day"] for it in intents if it["trading_day"] <= today})
    return days[-1] if days else today


def classify(it, row):
    """프로그램 주문 1건 -> ('체결'|'부분'|'미체결', 사유)."""
    if row is None:
        st = it["state"]
        if st == "REJECTED":
            return "미체결", "키움 거절"
        if st in ("UNKNOWN", "RESERVED"):
            return "미체결", "응답 불명 (확인 필요)"
        if it["filled_qty"] and it["filled_qty"] >= it["qty"]:
            return "체결", ""
        if it["filled_qty"]:
            return "부분", ""
        return "미체결", "키움 주문내역에 없음"
    q, f, c = _int(row.get("ord_qty")) or it["qty"], _int(row.get("cntr_qty")), _int(row.get("cncl_qty"))
    if f >= q:
        return "체결", ""
    if f > 0:
        return "부분", f"{f}/{q}주만 체결" + (", 나머지 취소" if c else "")
    if c > 0:
        return "미체결", "취소됨 (앱 취소 또는 청산 전 취소)"
    return "미체결", "가격 미도달 (장 마감에 소멸)"


RUNS_WINDOW = 100          # 러너 5분 간격 -> 최근 100회 ≈ 8시간 (아침 리포트 시각엔 전날 밤 장 전체)


def _short_reason(why):
    if "TimeoutExpired" in why:
        return "키움 응답 시간 초과"
    return why


def blocked_info(log_path, runs=RUNS_WINDOW, max_bytes=6_000_000):
    """[2026-12-05] 러너 로그 최근 runs 회 실행에서 전략별 멈춤(BLOCKED) 사유·횟수와, 마지막 실행에서도 멈춰 있는 전략.
    -> ({전략: {사유: 횟수}}, {마지막 실행에서도 멈춘 전략}). 예전처럼 6MB 를 통째로 세면 며칠 전 기록까지 섞여서 많아 보였다."""
    import re
    try:
        p = Path(log_path).expanduser()
        with open(p, "rb") as f:
            f.seek(max(0, p.stat().st_size - max_bytes))
            t = f.read().decode("utf-8", "replace")
    except Exception:
        return {}, set()
    blocks = t.split("\n[\n")[-runs:]
    pat = re.compile(r'"strategy": "([^"]+)",[^{}]*?"status": "BLOCKED",\s*"reason": "([^"]+)"')
    out = {}
    for b in blocks:
        for m in pat.finditer(b):
            d = out.setdefault(m.group(1), {}); k = _short_reason(m.group(2)); d[k] = d.get(k, 0) + 1
    still = {m.group(1) for m in pat.finditer(blocks[-1])} if blocks else set()
    return out, still


def blocked_from_log(log_path, max_bytes=6_000_000):
    """예전 이름 유지: {전략: {사유: 횟수}} (최근 RUNS_WINDOW 회 실행)."""
    return blocked_info(log_path, max_bytes=max_bytes)[0]


def build(cfg, intents, hist, day, blocked=None, still=None):
    """점검표 텍스트 (순수 함수). intents = 장부 전체 행, hist = 키움 주문내역(모든 종목)."""
    st_cfg = cfg["strategies"]
    by_no = {(str(r.get("ord_dt", "")).strip(), str(r.get("ord_no", "")).strip()): r for r in hist}
    mine_nos = {it["broker_order_no"] for it in intents if it["broker_order_no"]}
    day_int = [it for it in intents if it["trading_day"] == day]
    stats, details, bad_sids = {}, [], set()
    for it in day_int:
        sid = it["strategy_id"]
        s = stats.setdefault(sid, {"bf": 0, "sf": 0, "bu": 0, "su": 0, "sent": []})
        s["sent"].append(it["slot"])
        kind, why = classify(it, by_no.get((day, it["broker_order_no"] or "")))
        buy = it["side"] == "BUY"
        if kind in ("체결", "부분"):
            s["bf" if buy else "sf"] += 1
        else:
            s["bu" if buy else "su"] += 1
        if kind == "미체결" and ("거절" in why or "응답 불명" in why):
            bad_sids.add(sid)
        if kind != "체결":
            details.append(f"- {sid} {it['symbol']} {SLOT_NAME.get(it['slot'], it['slot'])} {'매수' if buy else '매도'} "
                           f"{it['qty']}주 @${it['limit_price']} → {kind}: {why}")
    app = {}
    for r in hist:                                                  # 프로그램이 내지 않은 주문(앱 직접 주문)
        if str(r.get("ord_dt", "")).strip() == day and str(r.get("ord_no", "")).strip() not in mine_nos \
                and _int(r.get("ord_qty")) > 0:
            sym = str(r.get("stk_cd", "")).strip().upper(); app[sym] = app.get(sym, 0) + 1
    sym_of = {k: str(v.get("symbol", "")).upper() for k, v in st_cfg.items()}
    on = [k for k, v in st_cfg.items() if v.get("enabled") and v.get("group") != "nq60"]
    rows = []
    total = {"bf": 0, "sf": 0, "bu": 0, "su": 0, "n": 0}

    def sent_cell(slots):
        """bin 리포트와 같은 모양: 나간 슬롯을 'B,S' 식으로, 없으면 '없음' (같은 슬롯 여러 번이면 'U2×2')."""
        if not slots:
            return "없음"
        cnt = {}
        for x in slots:
            cnt[x] = cnt.get(x, 0) + 1
        return ",".join(k if v == 1 else f"{k}×{v}" for k, v in cnt.items())

    def line(name, sym, s, a):
        for k in ("bf", "sf", "bu", "su"):
            total[k] += s[k]
        total["n"] += len(s.get("sent", []))
        bl_ = (blocked or {}).get(name) or {}
        serious = any(k != "키움 응답 시간 초과" for k in bl_) or name in (still or set())   # 시간 초과 1회성은 ⚠ 없음 (다음 실행에 자동 재시도)
        mark = " ⚠" if serious or name in bad_sids else ""   # 멈춤·거절·응답불명만 ⚠ (가격 미도달은 정상)
        rows.append(f"| {name} | {sym} | {sent_cell(s.get('sent'))} | {s['bf']} | {s['sf']} | {s['bu']} | {s['su']} | {a or ''} |{mark}")

    z = {"bf": 0, "sf": 0, "bu": 0, "su": 0, "sent": []}
    for sid in on + [k for k in stats if k not in on and st_cfg.get(k, {}).get("group") != "nq60"]:
        line(sid, sym_of.get(sid, ""), stats.get(sid, z), app.get(sym_of.get(sid, "")))
    nq = [k for k, v in st_cfg.items() if v.get("group") == "nq60"]
    nq_tot = {"bf": 0, "sf": 0, "bu": 0, "su": 0, "n": 0}
    for sid in nq:
        if sid in stats:
            line(sid, sym_of[sid], stats[sid], app.get(sym_of[sid]))
            for k in ("bf", "sf", "bu", "su"):
                nq_tot[k] += stats[sid][k]
            nq_tot["n"] += len(stats[sid]["sent"])
    if not any(sid in stats for sid in nq):
        rows.append(f"| NQ60 ({sum(1 for k in nq if st_cfg[k].get('enabled'))}종목) | - | 없음 | 0 | 0 | 0 | 0 | |")
    else:
        rows.append(f"| NQ60 소계 | - | {nq_tot['n']}건 | {nq_tot['bf']} | {nq_tot['sf']} | {nq_tot['bu']} | {nq_tot['su']} | |")
    rows.append(f"| 합계 | | {total['n']}건 | {total['bf']} | {total['sf']} | {total['bu']} | {total['su']} | {sum(app.values()) or ''} |")
    d = f"{day[:4]}-{day[4:6]}-{day[6:]}"
    head = [f"=== 주문 점검표 ({d} 뉴욕 장, 프로그램 주문 기준) ===",
            "| 전략 | 종목 | 나간주문 | 체결매수 | 체결매도 | 미체결매수 | 미체결매도 | 앱 주문 |",
            "|---|---|---|---|---|---|---|---|"]
    tail = ["", "[미체결·거절 상세]"] + (details or ["- 없음 (모두 체결)"])
    bl = [f"- {sid}: {why} ({n}회)" + (" · 지금도 멈춤 ⚠" if sid in (still or set()) else " · 지금은 풀림")
          for sid, d in (blocked or {}).items() for why, n in d.items()]
    tail += ["", f"[멈춘 전략 (러너 최근 {RUNS_WINDOW}회 실행 ≈ 8시간, 안전장치로 그 회차엔 주문을 내지 않음)]"] + (bl or ["- 없음"])
    if any(why == "키움 응답 시간 초과" for d in (blocked or {}).values() for why in d):
        tail.append("※ '키움 응답 시간 초과'는 맥이 바쁘거나 키움 응답이 늦을 때 생기는 1회성입니다. 다음 실행(5분 뒤)에 자동으로 다시 시도하며, "
                    "'지금은 풀림'이면 조치가 필요 없습니다. 같은 날 여러 번 반복되면 알려 주세요.")
    tail.append("※ 나간주문 '없음' = 그날 프로그램이 주문을 하나도 내지 않음 (조건 미충족 또는 멈춤). 슬롯: A=LOC, B=지정가, S=익절, X=청산/전환, "
                "E=NQ60 1차, U=추가, L=손절.")
    tail.append("※ 체결=전량 또는 일부 체결, 미체결=가격 미도달·취소·거절. 익절·B(지정가)는 가격이 안 오면 미체결이 정상입니다.")
    return "\n".join(head + rows + tail)


def render(config_path, now_ny=None, io=None):
    cfg = json.loads(Path(config_path).expanduser().read_text())
    gl = cfg.get("global", {})
    db = gl.get("journal_path", "~/stock_quant/qt_state/journal.sqlite3")
    journal.initialize(db)
    intents = [dict(r) for r in journal.intents(db)]
    now = now_ny or datetime.now(NY)
    day = report_day(intents, now)
    if io is None:
        from .core.broker import KiwoomIO
        io = KiwoomIO(gl.get("profile", "quant_bin"))
    start = (datetime.strptime(day, "%Y%m%d") - timedelta(days=0)).strftime("%Y%m%d")
    hist = fetch_all_orders(io, start, now.strftime("%Y%m%d"))
    blocked, still = blocked_info(gl.get("runner_log", "~/stock_quant/qt_runner_k2.log"))
    return build(cfg, intents, hist, day, blocked, still)
