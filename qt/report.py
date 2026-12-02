#!/usr/bin/env python3
"""일일 리포트 (읽기 전용, 주문 없음): 최근 주문, 체결 결과, 현재 보유, 최근 실행 상태.
  cd ~/stock_quant && ~/.local/share/uv/tools/kwcli/bin/python -m qt.report [--days 7] [--strategy qqqm]
저널(프로그램 기록)과 키움 주문내역(실제 체결)을 함께 보여 줍니다. 장 마감 직후에도 키움 쪽 체결이 바로 반영됩니다.
"""
import argparse
import json
import re
from datetime import datetime, time, timedelta
from decimal import Decimal
from pathlib import Path

from .core import journal
from .core.common import NY, cycle_position
from .core.engine import SENT_STATES, _cycle_start, filled_sells_in_cycle


def _int(v):
    try:
        return int(Decimal(str(v)))
    except Exception:
        return 0


def result_text(it, row, now_ny):
    """사람이 읽는 결과: 키움 주문내역이 있으면 그것을 우선한다."""
    over = now_ny.strftime("%Y%m%d") > it["trading_day"] or (
        now_ny.strftime("%Y%m%d") == it["trading_day"] and now_ny.hour >= 17)
    if row is not None:
        q, f = _int(row.get("ord_qty")), _int(row.get("cntr_qty"))
        if f >= q > 0:
            return f"체결 {f}/{q} @ {Decimal(str(row.get('cntr_uv', '0'))).quantize(Decimal('0.01'))}"
        if f > 0:
            return f"부분체결 {f}/{q}"
        return "미체결(장 마감, 소멸)" if over else "접수·대기중"
    if it["state"] == "REJECTED":
        return "거절됨"
    if it["state"] in ("UNKNOWN", "RESERVED"):
        return "확인 필요(접수 여부 불명)"
    return "키움 내역 없음"


def last_run_status(log_path, strategy_id=None):
    """qt_runner.log 의 마지막 실행(JSON 배열 하나)에서 해당 전략의 (status, reason). 같은 실행의 값만 쓴다."""
    p = Path(log_path).expanduser()
    if not p.is_file():
        return None
    text = "\n" + p.read_text(errors="ignore")[-80000:]                 # 기록이 파일 맨 앞에서 시작해도 찾도록 앞에 줄바꿈
    i = text.rfind("\n[\n")
    if i < 0:
        return None
    try:
        arr, _ = json.JSONDecoder().raw_decode(text[i + 1:])
    except ValueError:
        return None
    items = [x for x in arr if isinstance(x, dict)]
    mine = [x for x in items if strategy_id is None or x.get("strategy") in (None, strategy_id)]
    pick = (mine or items or [None])[-1]
    if not pick:
        return None
    return pick.get("status"), pick.get("reason")



def arm_line(status, warn_days=2):
    """허용 토큰 만료 안내 줄. 곧 만료/만료/없음이면 ⚠ 와 갱신 명령을 함께 보여 준다."""
    renew = ("  갱신: echo I_ACCEPT_REAL_ORDERS_UNTIL_$(TZ=America/New_York date -v+7d +%Y%m%d) > ~/stock_quant/qqqm_arm.txt")
    st, n = status["state"], status["days_left"]
    if st == "ok":
        line = f"[허용 토큰] 만료까지 {n}일 남음 ({status['until']} 뉴욕 날짜까지)"
        return line + ("\n  ⚠ 곧 만료됩니다. 만료되면 자동 주문이 나가지 않습니다.\n" + renew if n <= warn_days else "")
    if st == "daily":
        return "[허용 토큰] 오늘(뉴욕 날짜)까지만 유효 ⚠ 만료되면 자동 주문이 나가지 않습니다.\n" + renew
    if st == "expired":
        return f"[허용 토큰] ⚠ 만료됨({status['until']}) - 자동 주문이 나가지 않습니다.\n" + renew
    if st == "invalid":
        return "[허용 토큰] ⚠ 형식/기간이 올바르지 않음 - 자동 주문이 나가지 않습니다.\n" + renew
    return "[허용 토큰] ⚠ 없음 - 자동 주문이 나가지 않습니다.\n" + renew


SKIP_TEXT = {
    "SKIPPED_OVER_NOTIONAL_CAP": "주문당 한도 초과",
    "SKIPPED_INSUFFICIENT_ORDERABLE_CASH": "주문가능 현금 부족",
    "SKIPPED_PRICE_ABOVE_QUOTE_PREMIUM": "주문가격이 현재 호가보다 너무 높음",
    "SKIPPED_SELL_QTY_EXCEEDS_HOLDINGS": "매도 수량이 보유/매도가능 수량 초과",
    "SKIPPED_INVALID_PLAN": "주문 계획 값 이상",
    "SKIPPED_BUDGET_BELOW_ONE_SHARE": "매수 예산으로 1주도 살 수 없어 매수를 건너뜀",
    "SKIPPED_OVER_TOTAL_INVESTED_CAP": "총 매입금액 한도 초과",
    "SKIPPED_TOTAL_INVESTED_UNKNOWN": "총 매입금액을 확인할 수 없음(환율/매입금액 조회 실패)",
}


def skip_lines(skips, rows):
    """주문이 나가지 못한 건 안내. 같은 날 같은 슬롯에 나중에 주문이 나갔으면(현금 확보 등) 제외한다."""
    placed = {(it["trading_day"], it["slot"]) for it in rows}
    out, cap_hit, cash_hit, budget_hit = [], False, False, False
    for k in skips:
        if (k["trading_day"], k["slot"]) in placed:
            continue
        try:
            det = json.loads(k["detail"])
        except Exception:
            det = {}
        why = SKIP_TEXT.get(k["reason"], k["reason"])
        extra = ""
        if k["reason"] == "SKIPPED_OVER_NOTIONAL_CAP":
            cap_hit = True
            extra = f" (주문금액 ${det.get('notional')} > 한도 ${det.get('cap')})"
        elif k["reason"] == "SKIPPED_OVER_TOTAL_INVESTED_CAP":
            try:
                extra = f" (이 주문까지 예상 총 매입 ₩{int(det.get('projected_krw')):,} > 한도 ₩{int(det.get('cap_krw')):,})"
            except Exception:
                extra = ""
        elif k["reason"] == "SKIPPED_BUDGET_BELOW_ONE_SHARE":
            budget_hit = True
            try:
                extra = f" (1주 약 ₩{int(det.get('one_share_krw')):,} > 예산 ₩{int(det.get('budget_krw')):,})"
            except Exception:
                extra = ""
        elif k["reason"] == "SKIPPED_INSUFFICIENT_ORDERABLE_CASH":
            cash_hit = True
            extra = f" (필요 ${det.get('notional')}, 사용 가능 ${det.get('cash_left')})"
        side = "매수" if k["side"] == "BUY" else "매도"
        qty_txt = "" if k["reason"] == "SKIPPED_BUDGET_BELOW_ONE_SHARE" else f" {k['qty']}주"
        mark = "⚠ " if k["reason"] == "SKIPPED_BUDGET_BELOW_ONE_SHARE" else ""
        out.append(f"  {mark}{k['trading_day']} {side} {k['slot']} {k['order_type']}{qty_txt} @ {Decimal(k['price']).quantize(Decimal('0.01'))}"
                   f" - {why}{extra}")
    if not out:
        return []
    lines = ["[⚠ 주문이 나가지 못한 건]"] + out
    if cap_hit:
        lines.append("  → 한도를 늘리려면: bash ~/stock_quant/qt/set_cap.sh 금액   (예: 800)  / 변경은 다음 자동 실행부터 적용")
    if budget_hit:
        lines.append("  ⚠ 주의: 1주 가격이 매수 예산보다 비싸 오늘 매수가 나가지 않았습니다. 예산을 올리려면: python3 qt/set_budget_pro.py 전략id 금액 (예: 300000)")
    if cash_hit:
        lines.append("  → 계좌의 주문가능 달러 잔고를 확인해 주세요(환전/입금 필요할 수 있음)")
    return lines


def cycle_view(strategy, sc, rows, now_ny, sessions):
    """가장 최근 거래일 기준 회차 문구와, 날짜별 회차를 돌려주는 함수. 첫 자동매수 전이면 대기 문구."""
    cache = {}

    def of(day):
        if day not in cache:
            try:
                ny = datetime.strptime(day, "%Y%m%d").replace(hour=12, tzinfo=NY)
                start = _cycle_start(strategy, sc, rows, ny, sessions)
                info = sessions.info(ny, start)
                cache[day] = cycle_position(info["n_sessions"], strategy.cycle_len) if info["is_session"] else None
            except Exception:
                cache[day] = None
        return cache[day]

    if not any(it["state"] in SENT_STATES and it["side"] == "BUY" for it in rows):
        return "[회차] 첫 자동매수 전입니다 (첫 주문이 나가는 날이 1회차).", of
    d = now_ny.date()
    if now_ny.time() < time(9, 30):
        d -= timedelta(days=1)                       # 오늘 장이 열리기 전이면 직전 거래일 기준
    ref = sessions.last_session_on_or_before(d)
    c = of(ref.strftime("%Y%m%d")) if ref else None
    if not c:
        return None, of
    return (f"[회차] 사이클 {c[0]} · {c[1]}회차 ({c[1]}/{strategy.cycle_len}) - {ref.isoformat()} 거래일 기준"), of


def _ref_day(now_ny, sessions):
    d = now_ny.date()
    if now_ny.time() < time(9, 30):
        d -= timedelta(days=1)                       # 오늘 장이 열리기 전이면 직전 거래일 기준
    return sessions.last_session_on_or_before(d)


def sold_in_current_cycle(strategy, sc, rows, now_ny, sessions):
    """현재 사이클 안에서 체결된 매도 횟수 (엔진과 같은 계산)."""
    ref = _ref_day(now_ny, sessions)
    if ref is None:
        return 0
    ny = datetime(ref.year, ref.month, ref.day, 12, tzinfo=NY)
    start = _cycle_start(strategy, sc, rows, ny, sessions)
    try:
        info = sessions.info(ny, start)
    except Exception:
        return 0
    cycle_no = cycle_position(info["n_sessions"], strategy.cycle_len)[0]
    return filled_sells_in_cycle(rows, start, cycle_no, strategy.cycle_len, sessions)


def sell_inputs(snap, ledger):
    """익절 상태 줄에 쓸 (보유 수량, 평균단가). 키움 실제 값을 우선하고(체결 직후 장부는 한 장 늦게 맞춰짐), 없으면 장부."""
    if snap is not None and snap.broker_qty is not None:
        avg = snap.broker_avg_cost if snap.broker_avg_cost is not None else (ledger["avg_cost"] if ledger else Decimal("0"))
        return snap.broker_qty, avg
    if ledger:
        return ledger["shares"], ledger["avg_cost"]
    return None, None


def _usd(x):
    return f"${x:,.2f}"


def _krw(x):
    return f"₩{x:,.0f}"


def value_lines(snap, total_cap_krw=None):
    """[평가] 매입금액/평가금액/평가손익, [매입한도] 사용 현황."""
    if snap is None or snap.book_amount_usd is None:
        return []
    krw = lambda v: f" ({_krw(v)})" if v is not None else ""
    line = f"[평가] 매입금액 {_usd(snap.book_amount_usd)}{krw(snap.book_amount_krw)}"
    if snap.eval_usd is not None:
        line += f" / 평가금액 {_usd(snap.eval_usd)}{krw(snap.eval_krw)}"
    if snap.eval_usd is not None:
        d = snap.eval_usd - snap.book_amount_usd
        line += f" / 평가-매입 {'+' if d >= 0 else '-'}{_usd(abs(d))}"
    if snap.pl_usd is not None:
        rt = f" ({snap.pl_rt:+.2f}%)" if snap.pl_rt is not None else ""
        line += f" / 평가손익(키움 기준, 비용 반영) {'+' if snap.pl_usd >= 0 else '-'}{_usd(abs(snap.pl_usd))}{rt}"
    out = [line]
    if total_cap_krw and snap.book_amount_krw is not None:
        cap = Decimal(str(total_cap_krw))
        out.append(f"[매입한도] {_krw(snap.book_amount_krw)} / {_krw(cap)} ({snap.book_amount_krw / cap * 100:.1f}% 사용, 평가금액은 한도와 무관)")
    return out


def long_first_text(strategy, io, today=None):
    """롱 우선 시작(long_first) 상태 한 줄. 롱 쪽 전략에만 표시. 해당 없음/조회 실패면 None."""
    if getattr(strategy, "long_first_from", None) is None or not getattr(strategy, "long_side", False) or io is None:
        return None
    try:
        t = io.trend(strategy)
    except Exception:
        return None
    if not t or t.get("bull_seen_since") is None:
        return "[롱 우선 시작] 신호 데이터를 가져오지 못했습니다"
    f, s = t["ema_fast"], t["ema_slow"]
    names = f"EMA{strategy.ema_fast} {Decimal(f):.2f} / EMA{strategy.ema_slow} {Decimal(s):.2f}"
    if t["bull_seen_since"]:
        d = t.get("first_bull_date") or "-"
        fresh = ""
        try:
            from datetime import date as _d
            td = today or datetime.now(NY).date()
            if (td - _d.fromisoformat(d)).days <= 3:
                fresh = "🔔 새로 종료! "
        except Exception:
            pass
        return f"[롱 우선 시작] {fresh}종료: {d} 처음 EMA 강세 확인 ({names}). 이제 원래 신호를 따릅니다"
    gap = (Decimal(f) / Decimal(s) - 1) * 100
    return (f"[롱 우선 시작] 진행 중: {strategy.long_first_from.isoformat()} 이후 EMA 강세 없음 ({names}, 격차 {gap:.1f}%). "
            f"롱만 매수 중이며 처음 강세가 되면 이 리포트로 알립니다")


def build_report(strategy, rows, hist, snap, now_ny, days=7, run_status=None, ledger=None, arm=None, skips=None,
                 cycle=None, cycle_of=None, total_cap_krw=None, sell_status=None, budget_status=None, long_first=None):
    by = {(str(r.get("ord_dt", "")).strip(), str(r.get("ord_no", "")).strip()): r for r in hist}
    since = (now_ny - timedelta(days=days)).strftime("%Y%m%d")
    out = [f"=== {strategy.symbol} 일일 리포트 ({now_ny.strftime('%Y-%m-%d %H:%M')} 뉴욕시각) ==="]
    if cycle:
        out.append(cycle)
    if snap is not None:
        avg = f" 평균 {snap.broker_avg_cost}" if snap.broker_avg_cost is not None else ""
        last = f", 현재가 {snap.last_price.quantize(Decimal('0.01'))}" if snap.last_price is not None else ""
        out.append(f"[보유] 키움 {snap.broker_qty}주{avg}{last}" + (f" / 프로그램 장부 {ledger['shares']}주" if ledger else ""))
        if ledger and snap.broker_qty < ledger["shares"]:
            out.append("  ※ 키움 수량이 장부보다 적습니다. 수동 매매나 미반영 체결이 있는지 확인이 필요합니다.")
        out.extend(value_lines(snap, total_cap_krw))
        if sell_status:
            out.append(sell_status)
        if budget_status:                                          # 매수 예산 대비 1주 가격 (예산 부족이면 [예산 부족])
            out.append(budget_status)
        if long_first:                                             # 롱 우선 시작 진행/종료 안내 (롱숏전략 롱 쪽만)
            out.append(long_first)
    else:
        out.append("[보유] 키움 조회 실패 (저널 기록만 표시)")
    out.append(f"[최근 {days}일 주문]")
    shown = [it for it in rows if it["trading_day"] >= since]
    if not shown:
        out.append("  (주문 기록 없음)")
    else:
        out.append("  날짜      회차  구분 슬롯 유형  수량  지정가   결과                          주문번호")
        for it in shown:
            row = by.get((it["trading_day"], it["broker_order_no"] or ""))
            c = cycle_of(it["trading_day"]) if cycle_of else None
            ctext = f"{c[1]}/{strategy.cycle_len}" if c else "-"
            out.append(f"  {it['trading_day']}  {ctext:<5} {'매수' if it['side'] == 'BUY' else '매도'}  {it['slot']:<3}  {it['order_type']:<5} {it['qty']:>3}  "
                       f"{Decimal(it['limit_price']).quantize(Decimal('0.01')):>7}  {result_text(it, row, now_ny):<28}  "
                       f"{it['broker_order_no'] or '-'}")
    if run_status:
        st, rs = run_status
        out.append(f"[최근 자동실행] 상태={st}" + (f" 사유={rs}" if rs else ""))
        if st == "BLOCKED":
            out.append("  ※ BLOCKED 는 안전검사로 주문이 멈춘 상태입니다. 사유를 알려 주세요.")
    if skips:
        out.extend(skip_lines(skips, rows))
    if arm is not None:
        out.append(arm_line(arm))
    return "\n".join(out)


def render(config_path, strategy_id="qqqm", days=7, include_arm=True):
    """리포트 텍스트를 만들어 돌려준다 (읽기 전용). 키움 조회가 실패하면 저널 기록만 표시한다."""
    from .core.broker import KiwoomIO
    from .core.engine import ledger_position
    from .strategies import load_strategy
    cfg = json.loads(Path(config_path).expanduser().read_text())
    gl, sc = cfg.get("global", {}), cfg["strategies"][strategy_id]
    st = load_strategy(strategy_id, sc)
    db = gl.get("journal_path", "~/stock_quant/qt_state/journal.sqlite3")
    journal.initialize(db)
    rows = journal.intents(db, strategy_id)
    hist, snap, ledger, warn, io = [], None, None, "", None
    try:
        io = KiwoomIO(gl.get("profile", "quant_bin"))
        hist, snap = io.orders(st), io.snapshot(st, sc)
        ledger = ledger_position(st, rows, journal.last_rebase(db, strategy_id))
    except Exception as exc:
        warn = f"(키움 조회 실패: {type(exc).__name__} - 저널 기록만 표시합니다)\n"
    from .core.safety import arm_status, read_arm
    now = datetime.now(NY)
    since = (now - timedelta(days=min(days, 3))).strftime("%Y%m%d")           # 최근 3일 내 건너뜀만 안내
    skips = journal.recent_skips(db, strategy_id, since)
    cycle, cycle_of, sell_text = None, None, None
    try:
        from .core.broker import XnysSession
        sess = XnysSession()
        cycle, cycle_of = cycle_view(st, sc, rows, now, sess)
        if hasattr(st, "report_cycle_text"):                                 # 자체 회차 규칙이 있는 전략(SCHD)
            cycle, cycle_of = st.report_cycle_text(io.trend(st) if io else None, [dict(r) for r in rows], now), None
    except Exception:
        sess = None                                                            # 회차 계산 실패는 리포트 전체에 영향 없음
    budget_text = None
    try:
        if snap is not None and hasattr(st, "budget_status"):
            budget_text = st.budget_status(snap)
    except Exception:
        budget_text = None
    try:
        shares, avg = sell_inputs(snap, ledger)
        if shares is not None and sess is not None:
            sell_text = st.sell_status(shares, avg, sold_in_current_cycle(st, sc, rows, now, sess),
                                       bool(sc.get("sell_enabled")))
    except Exception:
        sell_text = None
    return warn + build_report(st, rows, hist, snap, now, days, last_run_status(gl.get("runner_log", "~/stock_quant/qt_runner.log"), strategy_id),
                               ledger, arm_status(read_arm(gl), now) if include_arm else None, skips,
                               cycle=cycle, cycle_of=cycle_of, total_cap_krw=sc.get("max_total_invested_krw"), sell_status=sell_text,
                               budget_status=budget_text, long_first=long_first_text(st, io))


def enabled_ids(cfg):
    return [k for k, v in cfg["strategies"].items() if v.get("enabled") and not v.get("group")]   # 그룹 전략(NQ60)은 리포트에서 따로


def render_all(config_path, strategy="all", days=7):
    """켜진 모든 전략(또는 지정한 전략)의 리포트를 한 번에. 한 전략이 실패해도 나머지는 계속 만든다. 허용 토큰 줄은 한 번만."""
    cfg = json.loads(Path(config_path).expanduser().read_text())
    ids = enabled_ids(cfg) if strategy == "all" else [strategy]
    parts = []
    if strategy == "all" and cfg.get("global", {}).get("report_order_summary") is True:   # [2026-12-02] 맨 앞: 전날 주문 점검표
        try:
            from .order_summary import render as order_summary
            parts.append(order_summary(config_path))
        except Exception as exc:
            parts.append(f"=== 주문 점검표 생성 실패 ({type(exc).__name__}: {str(exc)[:120]}) ⚠ ===")
    for i, sid in enumerate(ids):
        try:
            parts.append(render(config_path, sid, days, include_arm=(i == 0)))
        except Exception as exc:
            parts.append(f"=== {sid} 리포트 생성 실패 ({type(exc).__name__}) ===")
    if strategy == "all":                                     # 맨 앞: 전략별 체결/미체결 요약표 (실패해도 본문은 그대로)
        try:
            from .morning_table import section as _tbl
            parts.insert(0, _tbl(config_path))
        except Exception:
            pass
    if strategy == "all":                                     # 켜진 전체 종목의 일목균형표(구름대) 현황 (실패해도 본문은 그대로)
        try:
            from .ichimoku_view import section
            sec = section(config_path)
            if sec:
                parts.append(sec)
        except Exception:
            pass
    return "\n\n".join(parts)


def main(argv=None):
    p = argparse.ArgumentParser(description="QT 일일 리포트 (읽기 전용)")
    p.add_argument("--config", default=str(Path.home() / "stock_quant/qt_config.json"))
    p.add_argument("--strategy", default="all", help="전략 id 또는 all(켜진 전략 전부)")
    p.add_argument("--days", type=int, default=7)
    a = p.parse_args(argv)
    print(render_all(a.config, a.strategy, a.days))


if __name__ == "__main__":
    main()
