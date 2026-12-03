"""전송 결과가 불명확(UNKNOWN)해 멈춘 주문을 키움 주문내역과 대조해 정리한다 (bin 계좌, 기본 보기만).
사용: ~/.local/share/uv/tools/kwcli/bin/python -m qt.resolve_unknown [전략id ...]            (확인만, 바꾸지 않음)
      ~/.local/share/uv/tools/kwcli/bin/python -m qt.resolve_unknown [전략id ...] --apply    (저널 백업 후 정리)
- 키움 주문내역에 같은 날(뉴욕 거래일 또는 그 다음 한국 날짜)·같은 종목·같은 방향·같은 수량의 장부 밖 주문이 1건이면 -> 그 주문번호로 연결(ACKED)
- 0건이면 -> 주문이 들어가지 않은 것으로 보고 REJECTED (매수로 치지 않음, 자동매매 재개)
- 2건 이상이면 -> 판단하지 않고 그대로 둠 (키움 앱에서 직접 확인 필요)"""
import json
import shutil
import sys
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from .core import journal
from .core.broker import KiwoomIO

CFG = Path("~/stock_quant/qt_config.json").expanduser()


def next_day(d):
    return (datetime.strptime(d, "%Y%m%d") + timedelta(days=1)).strftime("%Y%m%d")


def main(argv):
    apply_ = "--apply" in argv
    only = [a for a in argv if not a.startswith("--")]
    g = json.loads(CFG.read_text())
    gl = g["global"]
    db = Path(gl.get("journal_path", "~/stock_quant/qt_state/journal.sqlite3")).expanduser()
    io = KiwoomIO(gl.get("profile", "quant_bin"))
    known = {it["broker_order_no"] for it in journal.intents(str(db)) if it["broker_order_no"]}
    todo = [it for it in journal.intents(str(db)) if it["state"] == "UNKNOWN"
            and (not only or it.get("strategy_id") in only or it.get("strategy") in only)]
    if not todo:
        print("불명확(UNKNOWN) 주문 없음")
        return
    if apply_:
        bak = str(db) + ".bak_" + datetime.now().strftime("%Y%m%d_%H%M%S") + "_unknown"
        shutil.copy(db, bak)
        print("저널 백업:", bak)
    for it in todo:
        st = SimpleNamespace(symbol=it["symbol"], history_start=it["trading_day"])
        days = {it["trading_day"], next_day(it["trading_day"])}
        rows = [r for r in io.orders(st) if str(r.get("ord_dt", "")).strip() in days]
        want = "매수" if it["side"] == "BUY" else "매도"
        cands = [r for r in rows if want in str(r.get("slby_tp_nm", "")) and str(r.get("ord_no", "")).strip() not in known
                 and str(r.get("stk_cd", it["symbol"])).strip().upper() == it["symbol"].upper()
                 and int(Decimal(str(r.get("ord_qty", "0")))) == it["qty"]]
        print(f"{it['intent_key']} {it['side']} {it['qty']}주 @{it['limit_price']}: 키움 주문내역 후보 {len(cands)}건")
        for r in cands:
            print("   ", {k: r.get(k) for k in ("ord_no", "slby_tp_nm", "ord_qty", "ord_uv", "cntr_qty", "ord_dt")})
        if not apply_:
            continue
        if len(cands) == 1:
            journal.set_state(str(db), it["intent_key"], "ACKED", broker_order_no=str(cands[0]["ord_no"]).strip(), expect=("UNKNOWN",))
            print("   -> 연결 완료 (ACKED). 다음 실행에서 체결 여부를 반영합니다")
        elif not cands:
            journal.set_state(str(db), it["intent_key"], "REJECTED", expect=("UNKNOWN",))
            print("   -> 주문이 들어가지 않은 것으로 정리 (REJECTED). 자동매매가 다시 돕니다")
        else:
            print("   -> 후보가 여러 건이라 그대로 둡니다. 키움 앱에서 확인해 주세요")
    if not apply_:
        print("\n(보기만 했습니다. 정리하려면 --apply)")


if __name__ == "__main__":
    main(sys.argv[1:])
