#!/usr/bin/env python3
"""전략 시작 보유(initial_position)를 현재 키움 잔고(수량 poss_qty, 평균단가 avg_cost_field)로 설정.
아직 주문을 낸 적 없는 전략에서, 계좌에 이미 있는 주식을 전략에 포함시킬 때 사용 (읽기 + 설정 파일 수정만, 주문 없음).
  python -m qt.set_initial_from_broker qid_pro soxs_pro ssg_pro            바꿀 내용만 표시
  python -m qt.set_initial_from_broker qid_pro soxs_pro ssg_pro --apply    백업 후 qt_config.json 에 기록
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
        sent = [it for it in journal.intents(db, sid) if it["state"] not in ("RESERVED", "REJECTED")]
        if sent:
            print(f"{sid}: 이미 주문 기록 {len(sent)}건이 있어 시작 보유를 바꾸지 않습니다 (장부가 달라짐)"); bad = True; continue
        sym = str(sc["symbol"]).upper()
        row = io.balance_row(sym, allow_none=True)
        if row is None:
            print(f"{sid} {sym}: 키움 잔고 없음 (0주) - 바꿀 것 없음"); continue
        qty = int(Decimal(str(row.get("poss_qty"))))
        f = sc.get("avg_cost_field", "frgn_stk_book_uv")
        avg = Decimal(str(row.get(f)).replace(",", "").strip())
        if qty <= 0 or avg <= 0:
            print(f"{sid} {sym}: 수량/평단 이상 (qty={qty}, {f}={row.get(f)})"); bad = True; continue
        old = sc.get("initial_position", {"shares": 0, "avg_cost": "0"})
        new = {"shares": qty, "avg_cost": str(avg.normalize() if avg == avg.to_integral() else avg)}
        print(f"{sid} {sym}: initial_position {old} -> {new}")
        changes[sid] = new
    if not changes:
        sys.exit(1 if bad else 0)
    if not a.apply:
        print("\n(표시만 했습니다. 기록하려면 --apply)"); return
    bak = path.with_name(f"{path.stem}.before_initial_{datetime.now():%Y%m%d_%H%M%S}.json")
    shutil.copy2(path, bak)
    for sid, new in changes.items():
        cfg["strategies"][sid]["initial_position"] = new
    path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")
    print(f"\n기록 완료 ({len(changes)}개). 백업: {bak}")


if __name__ == "__main__":
    main()
