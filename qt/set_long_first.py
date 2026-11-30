"""롱 우선 시작 설정. 사용: python3 qt/set_long_first.py on 뉴욕시작일(YYYYMMDD) [id1,id2,...]   /   python3 qt/set_long_first.py off [ids]
on: 시작일(뉴욕 기준, 첫 신호가 나오는 장 마감 직전 날짜) 이후 EMA 강세가 한 번도 없었으면 롱을 매수하고 인버스는 전량 매도 (처음 강세 이후엔 원래 신호).
기본 대상: 롱숏전략 8개(tqqq,sqqq,qld,qid,soxl,soxs,usd,ssg _pro). 롱과 인버스는 반드시 같이 설정. 백업 후 저장, 다시 읽어 검증."""
import json, shutil, sys
from datetime import date
from pathlib import Path
DEF = "tqqq_pro,sqqq_pro,qld_pro,qid_pro,soxl_pro,soxs_pro,usd_pro,ssg_pro"
if len(sys.argv) < 2 or sys.argv[1] not in ("on", "off"): sys.exit(__doc__)
on = sys.argv[1] == "on"
if on:
    assert len(sys.argv) >= 3, "시작일(YYYYMMDD)을 넣어 주세요"
    d = sys.argv[2]; assert len(d) == 8 and d.isdigit(); date(int(d[:4]), int(d[4:6]), int(d[6:]))
    ids = (sys.argv[3] if len(sys.argv) > 3 else DEF).split(",")
else:
    ids = (sys.argv[2] if len(sys.argv) > 2 else DEF).split(",")
p = Path.home() / "stock_quant" / "qt_config.json"
c = json.loads(p.read_text()); S = c["strategies"]
for sid in ids: assert sid in S and sid.endswith("_pro"), ("설정에 없음/롱숏전략 아님", sid)
shutil.copy(p, str(p) + ".bak_20261123_longfirst")
for sid in ids:
    q = S[sid].setdefault("params", {})
    if on: q.update(long_first=True, long_first_from=d)
    else: q.pop("long_first", None); q.pop("long_first_from", None)
p.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
chk = json.loads(p.read_text())["strategies"]
for sid in ids:
    q = chk[sid]["params"]
    assert (q.get("long_first") is True and q.get("long_first_from") == d) if on else ("long_first" not in q), ("저장 실패", sid)
print("저장 확인 완료. 롱 우선 시작:", "ON " + d if on else "OFF")
for k, v in chk.items():
    if k.endswith("_pro"):
        q = v.get("params", {}); print(f"  {k:<9} long_first={q.get('long_first', False)} from={q.get('long_first_from', '-')} enabled={v.get('enabled')}")
