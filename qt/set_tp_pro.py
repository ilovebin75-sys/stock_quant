"""전환 전략의 익절 배수 변경. 사용: python3 qt/set_tp_pro.py 전략id[,..] 1.10  (1.10 = +10%). 저장 후 다시 읽어 확인."""
import json, shutil, sys
from pathlib import Path
if len(sys.argv) < 3: sys.exit("사용: set_tp_pro.py tqqq_pro,sqqq_pro,soxl_pro,soxs_pro 1.10")
ids = sys.argv[1].split(","); tp = sys.argv[2]
assert 1.0 < float(tp) < 2.0
p = Path.home() / "stock_quant" / "qt_config.json"
c = json.loads(p.read_text()); S = c["strategies"]
for sid in ids: assert sid in S and sid.endswith("_pro"), ("없거나 전환 전략이 아님", sid)
shutil.copy(p, str(p) + ".bak_20261121_tp")
for sid in ids: S[sid]["params"]["tp_multiplier"] = tp
p.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
chk = json.loads(p.read_text())["strategies"]
for sid in ids:
    assert chk[sid]["params"]["tp_multiplier"] == tp, "저장 실패"
    print(sid, "저장 확인 완료: 익절 배수", tp, "| 켜짐", chk[sid]["enabled"])
