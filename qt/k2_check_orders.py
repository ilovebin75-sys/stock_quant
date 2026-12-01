"""k2계좌 주문내역 확인 (읽기 전용, 주문 없음): 지정한 날짜의 키움 주문내역과 프로그램 장부를 나란히 보여 준다.
사용: ~/.local/share/uv/tools/kwcli/bin/python -m qt.k2_check_orders 20261201 qld tqqq_qld"""
import json, sys
from pathlib import Path

from .core import journal
from .core.broker import KiwoomIO
from .strategies import load_strategy


def main(argv=None):
    a = argv if argv is not None else sys.argv[1:]
    day, sids = a[0], a[1:]
    cfg = json.loads((Path.home() / "stock_quant/qt_config_k2.json").read_text())
    db = cfg["global"]["journal_path"]
    io = KiwoomIO(cfg["global"].get("profile", "quant_k2"))
    for sid in sids:
        st = load_strategy(sid, cfg["strategies"][sid])
        print(f"=== {sid} ({st.symbol}) {day} ===")
        print("[장부]")
        for it in journal.intents(db, sid):
            if it["trading_day"] == day:
                print(f"  {it['slot']} {it['side']} {it['qty']}주 {it['order_type']} @{it['limit_price']} 상태={it['state']} 체결={it['filled_qty']} 주문번호={it['broker_order_no']}")
        print("[키움 주문내역]")
        keys = ("ord_dt", "ord_no", "orig_ord_no", "slby_tp_nm", "ord_qty", "cntr_qty", "ord_remnq", "ord_uv", "cntr_uv",
                "ord_stt", "ord_stt_nm", "trde_tp_nm", "io_tp_nm", "mdfy_cncl_tp_nm", "cncl_qty", "rjct_rsn")
        for r in io.orders(st):
            if str(r.get("ord_dt", "")).strip() == day:
                print("  " + " ".join(f"{k}={str(r.get(k)).strip()}" for k in keys if r.get(k) not in (None, "")))
                extra = {k: v for k, v in r.items() if k not in keys and "acnt" not in k.lower()}
                print("     기타:", json.dumps(extra, ensure_ascii=False)[:400])
        try:
            print("[키움 지금 미체결]", io.snapshot(st, cfg["strategies"][sid]).open_orders, "건")
        except Exception as exc:
            print("[키움 지금 미체결] 조회 실패:", exc)


if __name__ == "__main__":
    main()
