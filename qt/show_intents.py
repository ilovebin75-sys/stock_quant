"""전략의 최근 주문 기록(저널)을 보여준다 (읽기 전용). 사용 (~/stock_quant 에서): python3 -m qt.show_intents qld_pro [개수=10]"""
import json, sys
from pathlib import Path
from .core import journal
c = json.loads((Path.home() / "stock_quant" / "qt_config.json").read_text())
gl = c.get("global") or {}
db = str(Path(gl.get("journal_path", "~/stock_quant/qt/state/journal.sqlite3")).expanduser())
sid = sys.argv[1]; n = int(sys.argv[2]) if len(sys.argv) > 2 else 10
rows = journal.intents(db, sid)
print(f"{sid} 주문 기록 {len(rows)}건 (최근 {n}건)")
for it in rows[-n:]:
    print(it["trading_day"], it["slot"], it["side"], "주문", it.get("qty"), "체결", it.get("filled_qty"), "체결가", it.get("fill_price"), "상태", it["state"], "주문번호", it.get("broker_order_no"))
