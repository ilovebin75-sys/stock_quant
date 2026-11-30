"""전략 켜기 (enabled + sell_enabled). 사용: python3 qt/enable_strategies.py id1,id2,...  백업 후 적용 -> 저장한 파일을 다시 읽어 검증, 켜진 종목 중복 검사."""
import json, shutil, sys
from pathlib import Path
if len(sys.argv) != 2: sys.exit("사용: enable_strategies.py tqqq_pro,sqqq_pro")
ids = sys.argv[1].split(",")
p = Path.home() / "stock_quant" / "qt_config.json"
c = json.loads(p.read_text()); S = c["strategies"]
for sid in ids: assert sid in S, ("설정에 없음", sid)
shutil.copy(p, str(p) + ".bak_20261121_enable_many")
for sid in ids: S[sid].update(enabled=True, sell_enabled=True)
seen = {}
for k, v in S.items():
    if v.get("enabled"):
        assert v["symbol"] not in seen, ("중복 종목", v["symbol"], k, seen[v["symbol"]]); seen[v["symbol"]] = k
p.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
chk = json.loads(p.read_text())["strategies"]
assert all(chk[s]["enabled"] is True and chk[s]["sell_enabled"] is True for s in ids), "저장 실패"
print("저장 확인 완료. 켜진 전략:", {k: (v.get("enabled"), v.get("sell_enabled")) for k, v in chk.items() if v.get("enabled")})
