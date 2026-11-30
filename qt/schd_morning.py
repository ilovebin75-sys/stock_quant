#!/usr/bin/env python3
"""SCHD 아침 리포트 — 어제(뉴욕) 종가로 확정된 '오늘 밤 시초가 매수 예정'과 필요한 달러를 메일·텔레그램으로 보냄
(NQ30 morning_report.py 와 같은 구조)
  python -m qt.schd_morning            # 화면에만 출력
  python -m qt.schd_morning --send     # 메일 + 텔레그램 발송 — 실주문 모드(enabled + 허용 토큰 유효 + STOP 없음)일 때만
  python -m qt.schd_morning --send --force   # 테스트: 실주문 전이라도 발송
읽기 전용: 주문을 내지 않고 저널도 바꾸지 않음.
메일/텔레그램 설정: ~/stock_quant/qt_mail.json, ~/stock_quant/qt_telegram.json (QQQM·NQ30 과 공유)
"""
import argparse
import json
import sys
from datetime import date, datetime, time, timedelta
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from types import SimpleNamespace

from .core import journal
from .core.common import CENT, NY, dec
from .core.indicators import compute_trend
from .strategies import load_strategy
from .strategies.schd import (DEFAULT_DEAD, DEFAULT_DEAD_TAIL, DEFAULT_GOLDEN, DEFAULT_GOLDEN_TAIL, SLOT,
                              macd_flags, qty_for, weekly_macd_by_day)


def money(v):
    return f"${v:,.0f}"


def rounds_by_order_day(log):
    """replay 로그 -> {주문일: (구간명, 회차, 수량)} (전날 종가에 세팅된 회차)."""
    out, last = {}, None
    for d, ev, n, q in log:
        if ev.startswith("CLOSE"):
            last = ("골든크로스" if ev == "CLOSE_GOLDEN" else "데드크로스", n, q)
        elif ev in ("FILL", "MISS") and last:
            out[d] = last
    return out


def kst_order_time(ny_day):
    """뉴욕 09:31 = 한국 23:31 (서머타임 22:31)."""
    from zoneinfo import ZoneInfo
    t = datetime(ny_day.year, ny_day.month, ny_day.day, 9, 31, tzinfo=NY)
    return t.astimezone(ZoneInfo("Asia/Seoul")).strftime("%H:%M"), t


def mode_line(sc, gl, now_ny):
    """실행 모드 문구와 실주문 여부."""
    from .core.safety import arm_ok, kill_switch_on, read_arm
    if kill_switch_on(gl):
        return "⛔ 긴급정지(STOP) — 오늘 밤 주문 없음", False
    if sc.get("enabled") is not True:
        return "꺼짐 (qt_config.json schd.enabled=false → 주문 안 나감, 미리보기)", False
    tok = read_arm(gl)
    nxt = now_ny + timedelta(hours=12)                           # 오늘 밤(뉴욕 다음 개장일) 기준
    if arm_ok(tok, nxt):
        return f"실주문 ({tok.split('_')[-1]}까지)", True
    return "미리보기 (허용 토큰 없음/만료 → 주문 안 나감)", False


def build_report(config_path, now_ny=None, io=None, sess=None):
    cfg = json.loads(Path(config_path).expanduser().read_text())
    gl, sc = cfg.get("global", {}), cfg["strategies"]["schd"]
    st = load_strategy("schd", sc)
    p = st.params
    now_ny = now_ny or datetime.now(NY)
    lines, warn = [], False

    if sess is None:
        from .core.broker import XnysSession
        sess = XnysSession()
    if io is None:
        from .core.broker import KiwoomIO
        io = KiwoomIO(gl.get("profile", "quant_bin"))
    # 뉴욕 장 마감(16:15) 이후면 오늘 봉까지 확정 → 다음 개장일 시초가 주문에 쓰일 봉
    d = now_ny.date() if now_ny.time() >= time(16, 15) else now_ny.date() - timedelta(days=1)
    closed_day = sess.last_session_on_or_before(d)
    next_day = date.fromisoformat(sess.next_session(closed_day.isoformat()))
    kst, order_ny = kst_order_time(next_day)

    raw = io._cli("candles", "stock-daily", "--exchange", st.exchange, "--code", st.symbol,
                  "--adjusted", "raw", "--fx-applied", "no", "--pages", "5", require_code=False, timeout=90)
    trend = compute_trend(raw.get("result_list"), next_day)     # next_day 이전 완결 봉 전부
    db = gl.get("journal_path", "~/stock_quant/qt_state/journal.sqlite3")
    journal.initialize(db)
    rows = [dict(it) for it in journal.intents(db, "schd")]
    s = st.state(SimpleNamespace(trend=trend, now_ny=order_ny, history_rows=rows))
    if s is None:
        raise RuntimeError("SCHD 일봉 조회 실패/부족")
    last_bar = date(int(s["last_day"][:4]), int(s["last_day"][4:6]), int(s["last_day"][6:]))

    mode, live = mode_line(sc, gl, now_ny)
    if last_bar != closed_day:
        lines.append(f"⚠ {closed_day} 종가 데이터가 아직 없음(휴장일이거나 데이터 지연) — 아래는 {last_bar} 기준")
        warn = True
    lines.append(f"실행 모드: {mode}")

    # ---- 신호 ----
    closes = trend["closes"]
    cl = [c for _, c in closes]
    wk = weekly_macd_by_day([x for x, _ in closes], cl,
                            int(p.get("macd_fast", 12)), int(p.get("macd_slow", 26)))[-1]
    golden_now = s["macd"] > s["signal"]
    lines.append("")
    lines.append("■ 신호 (종가 기준 MACD 12,26,9)")
    lines.append(f"  MACD {s['macd']:.4f} / 시그널 {s['signal']:.4f} → "
                 f"{'골든크로스 (MACD > 시그널)' if golden_now else '데드크로스 (MACD ≤ 시그널)'}"
                 + (f" · {s['regime_day']} 부터" if s["started"] else ""))
    lines.append(f"  0선: 일봉 MACD {s['macd']:+.4f} / 주봉 MACD {wk:+.4f} → "
                 f"{'0선 아래' if s['below_zero'] else '0선 위'}"
                 + (" (데드크로스 구간이라 +1주 적용)" if (not golden_now and s["below_zero"]) else ""))
    if s["started"]:
        lines.append(f"  회차: {'골든크로스' if s['golden'] else '데드크로스'} {s['n']}회차 (전략 시작 {s['start_day']})")
    else:
        lines.append("  회차: 0 — 데드크로스 상태에서 첫 골든크로스가 나는 날을 기다리는 중")

    # ---- 매수 예정 ----
    q = s["next_qty"] if s["started"] else 0
    if q:
        hdr = f"오늘 밤 {kst}(뉴욕 {next_day} 09:31) 시초가 매수 {q}주 주문 예정"
    else:
        hdr = (f"오늘 밤 매수 주문 없음 ("
               + ("첫 골든크로스 대기" if not s["started"] else
                  "골든크로스 9회차 이후 매수 금지" if s["golden"] else "데드크로스 5회차 이후 매수 금지") + ")")
    lines.insert(0, f"기준: 뉴욕 {last_bar} 종가 확정 → {hdr}")
    mult = dec(p.get("o_ref_multiplier", "1.03"), "O_MULT")
    close = cl[-1]
    px = (close * mult).quantize(CENT, rounding=ROUND_HALF_UP)
    need = px * q
    lines.append("")
    lines.append(f"■ 오늘 밤 매수 예정 {1 if q else 0}건")
    if q:
        name = "골든크로스" if s["golden"] else ("데드크로스+0선아래" if s["below_zero"] else "데드크로스")
        lines.append(f"  SCHD  {name} {s['n']}회차 {q}주 × 지정가 약 ${px:,.2f} (종가 ${close:,.2f} × {mult}) = {money(need)}")
        lines.append("  (실제 지정가 = 개장 직후 매도1호가 × 1.03, 체결은 시가 근처)")
        cap = dec(sc.get("max_order_notional_usd", "0"), "CAP")
        if need > cap:
            lines.append(f"  ⚠ 주문당 한도 ${cap} 초과 → 주문이 나가지 않고 회차 -1 처리됨 (set_cap.sh 로 한도 조정)")
            warn = True
    else:
        why = ("첫 골든크로스 대기" if not s["started"] else
               "골든크로스 9회차 이후 매수 금지" if s["golden"] else "데드크로스 5회차 이후 매수 금지 (0선 위)")
        lines.append(f"  없음 ({why})")

    # ---- 필요 금액 / 보유 ----
    snap = None
    try:
        snap = io.snapshot(st, sc)
    except Exception as e:
        lines.append(f"⚠ 키움 잔고 조회 실패: {type(e).__name__}")
        warn = True
    lines.append("")
    lines.append("■ 필요 금액")
    lines.append(f"  매수 합계(지정가 기준): {money(need)}")
    if snap is not None:
        lines.append(f"  현재 주문가능 USD:      {money(snap.cash_orderable)}")
        short = need - snap.cash_orderable
        if short > 0:
            lines.append(f"  ▶ 부족: {money(short)} — 오늘 밤 {kst} 전까지 입금 필요")
            warn = True
        else:
            lines.append("  ▶ 충분 (추가 입금 불필요)")
        lines.append("  (QQQM·NQ30 프로그램도 같은 현금을 씀 — 각 리포트의 오늘 주문 금액도 함께 확인)")

    lines.append("")
    lines.append("■ 오늘 밤 매도 예정 0건")
    lines.append("  없음 (SCHD 는 매도 없이 적립)")

    lines.append("")
    lines.append("■ 보유 현황")
    if snap is not None:
        avg = f" 평균 ${snap.broker_avg_cost}" if snap.broker_avg_cost is not None else ""
        lines.append(f"  키움 {snap.broker_qty}주{avg}" + (f", 현재가 ${snap.last_price:.2f}" if snap.last_price else ""))
        try:
            from .report import value_lines
            lines.extend("  " + x for x in value_lines(snap))
        except Exception:
            pass
    fills = [it for it in rows if it["slot"] == SLOT and it["side"] == "BUY" and (it["filled_qty"] or 0) > 0]
    if fills:
        n_sh = sum(it["filled_qty"] for it in fills)
        amt = sum(Decimal(it["fill_price"] or "0") * it["filled_qty"] for it in fills)
        lines.append(f"  프로그램 누적 매수: {len(fills)}회 {n_sh}주 {money(amt)} (평균 ${amt / n_sh:.2f})")
    else:
        lines.append("  프로그램 누적 매수: 아직 없음")
    if s["started"]:
        g_tab, d_tab = p.get("golden_qty", DEFAULT_GOLDEN), p.get("dead_qty", DEFAULT_DEAD)
        g_t, d_t = int(p.get("golden_tail_qty", DEFAULT_GOLDEN_TAIL)), int(p.get("dead_tail_qty", DEFAULT_DEAD_TAIL))
        nq = qty_for(s["golden"], s["n"] + 1, g_tab, d_tab, g_t, d_t)
        extra = " (0선 아래면 +1주)" if not s["golden"] else ""
        flip = qty_for(not s["golden"], 1, g_tab, d_tab, g_t, d_t)
        lines.append(f"  다음 회차(같은 구간 유지 시): {s['n'] + 1}회차 {nq}주{extra} ≈ {money(nq * px)}"
                     f" / 크로스 전환 시: {'데드' if s['golden'] else '골든'}크로스 1회차 {flip}주")

    # ---- 최근 주문 ----
    by_round = rounds_by_order_day(s["log"])
    recent = [it for it in rows if it["slot"] == SLOT][-5:]
    hist = {}
    try:
        hist = {(str(r.get("ord_dt", "")).strip(), str(r.get("ord_no", "")).strip()): r for r in io.orders(st)}
    except Exception:
        pass
    lines.append("")
    lines.append(f"■ 최근 주문 {len(recent)}건")
    if recent:
        from .report import result_text
        for it in recent:
            r = by_round.get(it["trading_day"])
            rtxt = f"{r[0]} {r[1]}회차" if r else "-"
            res = result_text(it, hist.get((it["trading_day"], it["broker_order_no"] or "")), now_ny)
            lines.append(f"  {it['trading_day']} {rtxt:<12} {it['qty']:>2}주 @ ${Decimal(it['limit_price']):.2f}  {res}")
    else:
        lines.append("  없음")
    try:
        since = (now_ny - timedelta(days=3)).strftime("%Y%m%d")
        from .report import skip_lines
        sk = skip_lines(journal.recent_skips(db, "schd", since), rows)
        if sk:
            lines.append("")
            lines.extend(sk)
            warn = True
    except Exception:
        pass

    # ---- 허용 토큰 ----
    from .core.safety import arm_status, read_arm
    from .report import arm_line
    a = arm_status(read_arm(gl), now_ny)
    lines.append("")
    lines.append(arm_line(a))
    if a["state"] != "ok" or (a["days_left"] is not None and a["days_left"] <= 2):
        warn = warn or live
    head = (f"{'골든' if s['golden'] else '데드'}크로스 {s['n']}회차 매수 {q}주 {money(need)}" if q
            else ("첫 골든크로스 대기" if not s["started"] else "매수 없음"))
    subject = (f"[SCHD] 오늘 밤 매매 예정 {closed_day} · {head}" if q
               else f"[SCHD] 오늘 밤 매수 없음 {closed_day} · {head}") + (" ⚠ 확인 필요" if warn else "")
    return subject, "\n".join(lines), live


def send_all(subject, body):
    ok = True
    try:
        from .mail_report import load_mail_cfg, send
        send(load_mail_cfg(), subject, body)
        print("메일 발송 완료")
    except Exception as e:
        print(f"메일 발송 실패: {type(e).__name__}: {e}", file=sys.stderr)
        ok = False
    try:
        from . import notify_telegram as tg
        c = tg.load_tg_cfg()
        if c is not None:
            tg.send(c, subject + "\n\n" + body)
            print("텔레그램 발송 완료")
    except Exception as e:
        print(f"텔레그램 발송 실패: {type(e).__name__}: {e}", file=sys.stderr)
        ok = False
    return ok


def main(argv=None):
    ap = argparse.ArgumentParser(description="SCHD 아침 리포트 (읽기 전용)")
    ap.add_argument("--config", default=str(Path.home() / "stock_quant/qt_config.json"))
    ap.add_argument("--send", action="store_true", help="메일 + 텔레그램 발송")
    ap.add_argument("--force", action="store_true", help="실주문 전이라도 발송 (테스트용)")
    a = ap.parse_args(argv)
    print(f"\n===== SCHD 아침 리포트 {datetime.now():%Y-%m-%d %H:%M} =====")
    live = False
    try:
        subject, body, live = build_report(a.config)
    except Exception as e:
        subject, body = "[SCHD] 아침 리포트 생성 실패 ⚠", f"리포트를 만들지 못했습니다: {type(e).__name__}: {e}"
        try:                                                     # 실패 안내도 실주문 중이면 보낸다
            cfg = json.loads(Path(a.config).expanduser().read_text())
            live = mode_line(cfg["strategies"]["schd"], cfg.get("global", {}), datetime.now(NY))[1]
        except Exception:
            live = False
    print(subject + "\n\n" + body)
    if a.send:
        if not a.force and not live:
            print("\n[발송 안 함] 아직 실주문 전(enabled=false 또는 허용 토큰 없음/만료)이라 보내지 않음. 테스트는 --force")
            return
        if a.force and not live:
            subject = "[테스트] " + subject
        sys.exit(0 if send_all(subject, body) else 1)


if __name__ == "__main__":
    main()
