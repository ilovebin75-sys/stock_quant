"""키움 주문내역 조회의 '종료일' 가설 확인 (읽기 전용, 주문 없음).
가설: 키움 ord_dt 는 한국 날짜(자정 KST 넘으면 다음 날)인데, io.orders 는 종료일을 뉴욕 오늘로 고정해서 자정(KST) 이후~뉴욕 자정(14:00 KST) 사이 주문이 조회에서 빠진다.
사용: ~/.local/share/uv/tools/kwcli/bin/python -m qt.orders_date_probe TQQQ 20261204   (종목, 시작일) — 종료일을 뉴욕 오늘 / 한국 오늘로 각각 조회해 건수와 주문일을 비교한다."""
import json, sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from .core.broker import KiwoomIO, ORDERS_API_ID, ORDERS_PATH
from .core.common import NY

def fetch(io, sym, start, end):
    rows, seen = [], set()
    for resp in io.client.iterate_pages(api_id=ORDERS_API_ID, path=ORDERS_PATH, method="POST", body={"strt_dt": start, "end_dt": end}, max_pages=0):
        b = resp.body
        rows.extend(x for x in (b.get("result_list") or []) if str(x.get("stk_cd", "")).strip().upper() == sym)
        if not resp.continuation.has_next:
            break
        k = resp.continuation.next_key
        if not k or k in seen:
            break
        seen.add(k)
    return rows

c = json.loads((Path.home() / "stock_quant" / "qt_config.json").read_text())
io = KiwoomIO((c.get("global") or {}).get("profile", "quant_bin"))
sym, start = sys.argv[1].upper(), sys.argv[2]
ny = datetime.now(NY).strftime("%Y%m%d")
kst = datetime.now(timezone(timedelta(hours=9))).strftime("%Y%m%d")
print(f"뉴욕 오늘 {ny} / 한국 오늘 {kst}")
for label, end in (("종료일=뉴욕 오늘", ny), ("종료일=한국 오늘", kst)):
    try:
        rows = fetch(io, sym, start, end)
        print(f"[{label} {end}] {sym} {len(rows)}건:", sorted({(str(r.get('ord_dt', '')).strip(), str(r.get('ord_time', '')).strip(), str(r.get('slby_tp_nm', '')).strip(), int(r.get('ord_qty', 0))) for r in rows}))
    except Exception as exc:
        print(f"[{label} {end}] 오류: {exc}")
