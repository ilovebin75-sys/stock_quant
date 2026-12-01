"""지난 거래일의 '접수됨' 주문(장부)을 키움 주문내역으로 정리한다. 기본은 보기만, --apply 이면 저널 백업 후 기록.
키움 주문번호로 찾아 체결수량==주문수량 이면 FILLED(체결가 기록), 아니면 CANCELLED(체결분 유지). 주문수량이 다르거나 키움에 없으면 건드리지 않는다.
사용 (~/stock_quant 에서): ~/.local/share/uv/tools/kwcli/bin/python -m qt.fix_stale_intents 전략id [--apply]"""
import json, shutil, sys
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from .core import journal
from .core.broker import KiwoomIO
from .core.common import NY
c = json.loads((Path.home() / "stock_quant" / "qt_config.json").read_text())
gl = c.get("global") or {}
db = str(Path(gl.get("journal_path", "~/stock_quant/qt/state/journal.sqlite3")).expanduser())
sid = sys.argv[1]; apply_ = "--apply" in sys.argv[2:]
sc = c["strategies"][sid]; sym = sc["symbol"]
today = datetime.now(NY).strftime("%Y%m%d")
stale = [it for it in journal.intents(db, sid) if it["state"] in ("ACKED", "PARTIAL") and it["trading_day"] < today]
if not stale: sys.exit(f"{sid}: 정리할 지난 접수 주문 없음")
io = KiwoomIO(gl.get("profile", "quant_bin"))
rows = io.orders(SimpleNamespace(symbol=sym, history_start=min(it["trading_day"] for it in stale)))
by = {(str(r.get("ord_dt", "")).strip(), str(r.get("ord_no", "")).strip()): r for r in rows}
plan = []
for it in stale:
    r = by.get((it["trading_day"], it["broker_order_no"] or ""))
    if r is None: print(f"{it['intent_key']}: 키움 내역에 없음 -> 건드리지 않음"); continue
    q, f = int(Decimal(str(r["ord_qty"]))), int(Decimal(str(r["cntr_qty"])))
    if q != it["qty"] or f > q: print(f"{it['intent_key']}: 수량 불일치(장부 {it['qty']} / 키움 {q}) -> 건드리지 않음"); continue
    new = "FILLED" if f == q else "CANCELLED"
    px = str(Decimal(str(r["cntr_uv"]))) if f else None
    print(f"{it['intent_key']} {it['side']} 주문 {q} 체결 {f} @ {px} : {it['state']} -> {new}")
    plan.append((it, new, f, px))
if not apply_: sys.exit("\n(보기만 했습니다. 기록하려면 --apply)")
shutil.copy(db, db + f".bak_{datetime.now().strftime('%Y%m%d_%H%M%S')}_fix_{sid}")
for it, new, f, px in plan:
    if px: journal.set_meta(db, it["intent_key"], fill_price=px)
    journal.set_state(db, it["intent_key"], new, filled_qty=f, expect=("ACKED", "PARTIAL"))
print("기록 완료:", len(plan), "건 (저널 백업 저장)")
