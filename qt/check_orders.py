"""오늘(뉴욕 기준) 종목별 주문내역 조회 (읽기 전용). 사용: python -m qt.check_orders SQQQ SPXS ...  (종목 심볼. 전략 이름 tqqq_qld 처럼 설정에 있는 이름을 쓰면 그 전략의 종목으로 바꿔 조회한다)"""
import json, sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from .core.broker import KiwoomIO
from .core.common import NY

def to_symbol(name):
    """전략 이름(설정의 strategies 키)이면 그 전략의 종목 심볼을, 아니면 입력을 심볼로 본다."""
    try:
        c = json.loads((Path.home() / "stock_quant" / "qt_config.json").read_text())
        sc = (c.get("strategies") or {}).get(name.lower())
        if sc and sc.get("symbol"):
            return str(sc["symbol"]).upper()
    except Exception:
        pass
    return name.upper()


def main(symbols, day=None):
    io = KiwoomIO("quant_bin")
    day = day or datetime.now(NY).strftime("%Y%m%d")
    for name in symbols:
        sym = to_symbol(name)
        st = SimpleNamespace(symbol=sym, history_start=day)
        rows = io.orders(st)
        print(f"== {sym}" + (f" [{name}]" if name.upper() != sym else "") + f" ({len(rows)}건)")
        for r in rows:
            print({k: r.get(k) for k in ("ord_dt", "ord_no", "slby_tp_nm", "frgn_trde_nm", "ord_qty", "ord_uv", "cntr_qty", "cntr_uv", "ord_stat", "ord_time")})

if __name__ == "__main__":
    a = sys.argv[1:]
    main(a if a else ["SQQQ", "SPXS", "SOXS"], None)
