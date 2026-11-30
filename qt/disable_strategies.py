"""전략 끄기. 사용: python3 qt/disable_strategies.py id1,id2,...  백업 후 적용 -> 저장한 파일을 다시 읽어 검증 (실패하면 오류로 중단)."""
import json, shutil, sys
from pathlib import Path
if len(sys.argv) != 2: sys.exit("사용: disable_strategies.py spxl_pro,spxs_pro")
ids = sys.argv[1].split(",")
p = Path.home() / "stock_quant" / "qt_config.json"
c = json.loads(p.read_text()); S = c["strategies"]
for sid in ids: assert sid in S, ("설정에 없음", sid)
shutil.copy(p, str(p) + ".bak_20261121_disable_many")
for sid in ids: S[sid]["enabled"] = False
p.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
chk = json.loads(p.read_text())["strategies"]
assert all(chk[s]["enabled"] is False for s in ids), "저장 실패"
print("저장 확인 완료. 꺼진 대상:", {s: chk[s]["enabled"] for s in ids})
print("켜진 전략:", {k: (v.get("enabled"), v.get("sell_enabled")) for k, v in chk.items() if v.get("enabled")})
