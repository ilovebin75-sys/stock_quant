"""전략 하나의 매도(익절) 켜기/끄기 (sell_enabled 만 변경). 사용: python3 qt/set_sell.py 전략id on|off   예) python3 qt/set_sell.py nvda on
백업 후 저장, 다시 읽어 검증."""
import json, shutil, sys
from pathlib import Path
if len(sys.argv) != 3 or sys.argv[2] not in ("on", "off"): sys.exit(__doc__)
sid, on = sys.argv[1], sys.argv[2] == "on"
p = Path.home() / "stock_quant" / "qt_config.json"
c = json.loads(p.read_text()); S = c["strategies"]
assert sid in S, ("설정에 없는 전략", sid)
shutil.copy(p, str(p) + ".bak_20261127_sell_" + sid)
S[sid]["sell_enabled"] = on
p.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
n = json.loads(p.read_text())["strategies"][sid]
assert n["sell_enabled"] is on, "저장 실패"
q = n.get("params", {})
tp = q.get("tp_multiplier")
print(f"저장 확인 완료. {sid}: 매도 {'켜짐' if on else '꺼짐'} | 전략 {'켜짐' if n.get('enabled') else '꺼짐'}")
print("  익절 배수:", f"평단x{tp} (설정값)" if tp else "설정값 없음 -> 전략 기본값 적용 (qqqm/nvda/ant 계열 x1.25, spcx_qld(QLD 규칙) x1.30)", "| 매도 비율", q.get("tp_sell_fraction", "기본 0.20"))
