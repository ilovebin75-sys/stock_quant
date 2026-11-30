"""전략 하나를 켜거나 끈다(enabled 만 변경). 사용: python3 qt/set_enabled.py 전략id on|off   예) python3 qt/set_enabled.py nvda on
백업 후 저장, 다시 읽어 검증."""
import json, shutil, sys
from pathlib import Path
if len(sys.argv) != 3 or sys.argv[2] not in ("on", "off"): sys.exit(__doc__)
sid, on = sys.argv[1], sys.argv[2] == "on"
p = Path.home() / "stock_quant" / "qt_config.json"
c = json.loads(p.read_text()); S = c["strategies"]
assert sid in S, ("설정에 없는 전략", sid)
shutil.copy(p, str(p) + ".bak_20261127_enabled_" + sid)
S[sid]["enabled"] = on
p.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
n = json.loads(p.read_text())["strategies"][sid]
assert n["enabled"] is on, "저장 실패"
print(f"저장 확인 완료. {sid}: {'켜짐' if on else '꺼짐'} | 종목 {n.get('symbol')} | 매도 {'켜짐' if n.get('sell_enabled') else '꺼짐'}")
print("켜진 전략:", ", ".join(k for k, v in json.loads(p.read_text())["strategies"].items() if v.get("enabled")))
