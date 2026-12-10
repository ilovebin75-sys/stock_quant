#!/usr/bin/env python3
"""계좌에 이미 있는 주식(다른 전략이 들고 있던 것)을 새 전략 장부로 '입고' 등록한다 (설정 transfer_in).
키움 잔고 수량 - 이 전략의 현재 장부 수량 = 입고 수량. 엔진이 다음 실행 때 장부를 키움 수량/평단으로 맞춘다 (주문 없음, 설정 파일 수정만).
(set_initial_from_broker 는 주문 기록이 있는 전략에는 못 쓰므로, 예전 기록이 있는 qld 같은 전략은 이 방법을 쓴다)
  python -m qt.transfer_broker_hold qld usd_qld            바꿀 내용만 표시
  python -m qt.transfer_broker_hold qld usd_qld --apply    백업 후 qt_config.json 에 기록
"""
import argparse
import json
import shutil
import sys
from datetime import datetime
from decimal import Decimal
from pathlib import Path


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("strategies", nargs="+")
    p.add_argument("--config", default=str(Path.home() / "stock_quant/qt_config.json"))
    p.add_argument("--apply", action="store_true")
    a = p.parse_args(argv)
    from .core import journal
    from .core.broker import KiwoomIO
    from .core.engine import ledger_position
    from .strategies import load_strategy
    path = Path(a.config).expanduser()
    cfg = json.loads(path.read_text())
    gl = cfg.get("global", {})
    db = gl.get("journal_path", "~/stock_quant/qt_state/journal.sqlite3")
    journal.initialize(db)
    io = KiwoomIO(gl.get("profile", "quant_bin"))
    changes, bad = {}, False
    for sid in a.strategies:
        sc = cfg["strategies"].get(sid)
        if sc is None:
            print(f"{sid}: 설정에 없는 전략"); bad = True; continue
        sym = str(sc["symbol"]).upper()
        row = io.balance_row(sym, allow_none=True)
        if row is None:
            print(f"{sid} {sym}: 키움 잔고 없음 (0주) - 입고할 것 없음"); continue
        qty = int(Decimal(str(row.get("poss_qty"))))
        f = sc.get("avg_cost_field", "frgn_stk_book_uv")
        avg = Decimal(str(row.get(f)).replace(",", "").strip())
        st = load_strategy(sid, sc)
        led = ledger_position(st, journal.intents(db, sid), journal.last_rebase(db, sid))
        diff = qty - int(led["shares"])
        print(f"{sid} {sym}: 키움 {qty}주 (평단 {avg}) / 장부 {led['shares']}주 (평단 {led['avg_cost']}) -> 입고 {diff}주")
        if diff <= 0:
            print("  입고할 수량 없음 (키움이 장부보다 많지 않음)"); bad = diff < 0 or bad; continue
        if any(t.get("id", "").startswith(f"{sid}_hold_") and t.get("shares") == diff for t in sc.get("transfer_in") or []):
            print("  같은 입고가 이미 등록돼 있음"); continue
        changes[sid] = {"id": f"{sid}_hold_{datetime.now():%Y%m%d_%H%M}", "shares": diff}
    if not changes:
        sys.exit(1 if bad else 0)
    if not a.apply:
        print("\n(표시만 했습니다. 기록하려면 --apply)"); return
    bak = path.with_name(f"{path.stem}.before_transfer_{datetime.now():%Y%m%d_%H%M%S}.json")
    shutil.copy2(path, bak)
    for sid, t in changes.items():
        cfg["strategies"][sid].setdefault("transfer_in", []).append(t)
    path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")
    print(f"\n기록 완료 ({len(changes)}개): {changes}\n백업: {bak}")


if __name__ == "__main__":
    main()
