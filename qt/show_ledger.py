"""전략 장부(저널 기준 수량/평단)를 키움 잔고와 비교해 보여준다 (읽기 전용, 주문·설정 변경 없음).
사용 (~/stock_quant 에서): ~/.local/share/uv/tools/kwcli/bin/python -m qt.show_ledger qld_pro [다른 전략id ...]"""
import json, sys
from decimal import Decimal
from pathlib import Path
from .core import journal
from .core.broker import KiwoomIO
from .core.engine import ledger_position
from .strategies import load_strategy

c = json.loads((Path.home() / "stock_quant" / "qt_config.json").read_text())
gl = c.get("global") or {}
db = str(Path(gl.get("journal_path", "~/stock_quant/qt/state/journal.sqlite3")).expanduser())
io = KiwoomIO(gl.get("profile", "quant_bin"))
for sid in sys.argv[1:]:
    sc = c["strategies"][sid]; st = load_strategy(sid, sc)
    led = ledger_position(st, journal.intents(db, sid), journal.last_rebase(db, sid))
    row = io.balance_row(sc["symbol"], allow_none=True)
    bq = int(row["poss_qty"]) if row else None
    ba = Decimal(row["frgn_stk_book_uv"]).quantize(Decimal("0.01")) if row else None
    ok = (bq == led["shares"]) and (ba is not None and led["avg_cost"] and abs(ba - led["avg_cost"]) / led["avg_cost"] <= Decimal("0.01"))
    print(f"{sid}: 장부 {led['shares']}주 평단 {led['avg_cost']} | 키움 {bq}주 평단 {ba} | {'일치' if ok else '불일치(자동 맞춤 대상일 수 있음)'}")
