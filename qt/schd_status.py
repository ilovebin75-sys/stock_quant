#!/usr/bin/env python3
"""SCHD 회차 상태 확인 (읽기 전용, 주문 없음, 주말/장외에도 실행 가능).
  python -m qt.schd_status            # 키움 일봉 + 저널로 현재 회차와 다음 거래일 시초가 주문 수량
  python -m qt.schd_status --log 20   # 최근 20개 이벤트(종가 회차 세팅/체결/미체결)도 출력
"""
import argparse
import json
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from .core import journal
from .core.broker import KiwoomIO
from .core.common import Blocked, NY
from .strategies import load_strategy


def main(argv=None):
    p = argparse.ArgumentParser(description="SCHD 회차 상태 (읽기 전용)")
    p.add_argument("--config", default=str(Path.home() / "stock_quant/qt_config.json"))
    p.add_argument("--strategy", default="schd")
    p.add_argument("--log", type=int, default=10)
    p.add_argument("--from", dest="from_day", default=None,
                   help="YYYYMMDD: 이 날부터 시작했다고 가정 (모의 확인용, 설정은 바꾸지 않음)")
    p.add_argument("--assume-filled", action="store_true",
                   help="모든 시초가 주문이 체결됐다고 가정 (--from 과 함께, 저널 대신 사용)")
    a = p.parse_args(argv)
    cfg = json.loads(Path(a.config).expanduser().read_text())
    gl, sc = cfg.get("global", {}), cfg["strategies"][a.strategy]
    st = load_strategy(a.strategy, sc)
    if a.from_day:
        st.history_start = a.from_day
    io = KiwoomIO(gl.get("profile", "quant_bin"))
    trend = io.trend(st)
    if a.assume_filled:
        rows = [{"trading_day": d, "slot": "O", "side": "BUY", "filled_qty": 1} for d, _ in (trend or {}).get("closes", [])]
    else:
        db = gl.get("journal_path", "~/stock_quant/qt_state/journal.sqlite3")
        journal.initialize(db)
        rows = [dict(it) for it in journal.intents(db, a.strategy)]
    now = datetime.now(NY)
    ctx = SimpleNamespace(trend=trend, now_ny=now, history_rows=rows)
    try:
        s = st.state(ctx)
    except Blocked as exc:
        print(json.dumps({"status": "BLOCKED", "reason": str(exc)}, ensure_ascii=False, indent=2)); return
    if s is None:
        print(json.dumps({"status": "NO_DATA", "note": "키움 일봉 조회 실패/부족"}, ensure_ascii=False, indent=2)); return
    name = "대기(첫 골든크로스 전, 회차 0)" if not s["started"] else ("골든크로스" if s["golden"] else "데드크로스")
    out = {
        "기준_종가일": s["last_day"],
        "MACD": f"{s['macd']:.4f}", "시그널": f"{s['signal']:.4f}",
        "현재": "골든크로스(MACD>시그널)" if s["macd"] > s["signal"] else "데드크로스(MACD<=시그널)",
        "상태": name,
        "회차": s["n"],
        "다음_거래일_시초가_주문": f"{s['next_qty']}주",
        "구간_시작일": s["regime_day"], "전략_시작일": s["start_day"],
        "history_start": st.history_start, "enabled": sc.get("enabled"),
        "모드": ("모의(" + ", ".join(x for x in (a.from_day and f"--from {a.from_day}",
                                               a.assume_filled and "전부 체결 가정") if x) + ")")
               if (a.from_day or a.assume_filled) else "실제(설정 + 저널)",
        "최근_이벤트": [f"{d} {e} {n}회차 {q}주" for d, e, n, q in s["log"][-a.log:]],
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
