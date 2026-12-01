"""키움 주문내역(종목, 시작일~오늘)을 보여준다 (읽기 전용). 사용 (~/stock_quant 에서): ~/.local/share/uv/tools/kwcli/bin/python -m qt.show_broker_orders 종목 시작일(YYYYMMDD) [프로필=설정값]"""
import json, sys
from pathlib import Path
from types import SimpleNamespace
from .core.broker import KiwoomIO
c = json.loads((Path.home() / "stock_quant" / "qt_config.json").read_text())
gl = c.get("global") or {}
io = KiwoomIO(gl.get("profile", "quant_bin"))
sym, start = sys.argv[1].upper(), sys.argv[2]
rows = io.orders(SimpleNamespace(symbol=sym, history_start=start))
print(f"{sym} 주문내역 {start}~ : {len(rows)}건")
for r in sorted(rows, key=lambda x: (x.get("ord_dt", ""), x.get("ord_time", ""))):
    print(r.get("ord_dt"), r.get("ord_time"), r.get("slby_tp_nm"), "주문", int(r.get("ord_qty", 0)), "@", r.get("ord_uv"), "체결", int(r.get("cntr_qty", 0)), "@", r.get("cntr_uv"), "번호", r.get("ord_no"))
