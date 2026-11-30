"""롱숏전략 8개(tqqq,sqqq,qld,qid,soxl,soxs,usd,ssg _pro) 켜기/끄기. 사용: python3 qt/set_longshort_enabled.py off|on
다른 설정(예산, 익절, EMA, 롱 우선 시작 등)은 그대로 두고 enabled 만 바꾼다. 백업 후 저장, 다시 읽어 검증."""
import json, shutil, sys
from pathlib import Path
IDS = "tqqq_pro,sqqq_pro,qld_pro,qid_pro,soxl_pro,soxs_pro,usd_pro,ssg_pro".split(",")
if len(sys.argv) != 2 or sys.argv[1] not in ("on", "off"): sys.exit(__doc__)
on = sys.argv[1] == "on"
p = Path.home() / "stock_quant" / "qt_config.json"
c = json.loads(p.read_text()); S = c["strategies"]
for sid in IDS: assert sid in S, ("설정에 없음", sid)
shutil.copy(p, str(p) + ".bak_20261125_longshort_" + sys.argv[1])
for sid in IDS: S[sid]["enabled"] = on
p.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
chk = json.loads(p.read_text())["strategies"]
for sid in IDS: assert chk[sid]["enabled"] is on, ("저장 실패", sid)
print("저장 확인 완료. 롱숏전략 8개:", "켜짐" if on else "꺼짐")
for k, v in chk.items():
    if v.get("enabled"): print("  켜져 있음:", k)
