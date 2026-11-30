"""롱숏전략별 EMA(빠름/느림) 변경. 사용: python3 qt/set_ema_pro.py 롱id,인버스id:빠름:느림 [...]
예) python3 qt/set_ema_pro.py tqqq_pro,sqqq_pro:3:25 qld_pro,qid_pro:8:12
백업(.bak_20261123_ema) 후 저장하고 다시 읽어 검증. 롱/인버스가 같은 값인지 확인. 켜짐/꺼짐 상태는 바꾸지 않음."""
import json, shutil, sys
from pathlib import Path
if len(sys.argv) < 2: sys.exit(__doc__)
jobs = []
for a in sys.argv[1:]:
    ids, f, s = a.split(":"); ids = ids.split(","); f, s = int(f), int(s)
    assert len(ids) == 2 and 2 <= f < s <= 200, ("형식 오류", a)
    jobs.append((ids, f, s))
p = Path.home() / "stock_quant" / "qt_config.json"
c = json.loads(p.read_text()); S = c["strategies"]
for ids, f, s in jobs:
    for sid in ids: assert sid in S and sid.endswith("_pro"), ("설정에 없음/롱숏전략 아님", sid)
shutil.copy(p, str(p) + ".bak_20261123_ema")
for ids, f, s in jobs:
    for sid in ids: S[sid].setdefault("params", {}).update(ema_fast=f, ema_slow=s)
p.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
chk = json.loads(p.read_text())["strategies"]
for ids, f, s in jobs:
    for sid in ids:
        q = chk[sid]["params"]
        assert q["ema_fast"] == f and q["ema_slow"] == s, ("저장 실패", sid)
print("저장 확인 완료.")
for k, v in chk.items():
    if k.endswith("_pro"):
        q = v.get("params", {})
        print(f"  {k:<9} EMA {q.get('ema_fast')}/{q.get('ema_slow')}  enabled={v.get('enabled')}")
