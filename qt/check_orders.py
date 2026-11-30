"""오늘(뉴욕 기준) 종목별 주문내역 조회 (읽기 전용). 사용: python -m qt.check_orders SQQQ SPXS ..."""
import json, sys
from datetime import datetime
from types import SimpleNamespace
from .core.broker import KiwoomIO
from .core.common import NY

def main(symbols, day=None):
    io = KiwoomIO("quant_bin")
    day = day or datetime.now(NY).strftime("%Y%m%d")
    for sym in symbols:
        st = SimpleNamespace(symbol=sym.upper(), history_start=day)
        rows = io.orders(st)
        print(f"== {sym.upper()} ({len(rows)}건)")
        for r in rows:
            print({k: r.get(k) for k in ("ord_dt", "ord_no", "slby_tp_nm", "frgn_trde_nm", "ord_qty", "ord_uv", "cntr_qty", "cntr_uv", "ord_stat", "ord_time")})

if __name__ == "__main__":
    a = sys.argv[1:]
    main(a if a else ["SQQQ", "SPXS", "SOXS"], None)
