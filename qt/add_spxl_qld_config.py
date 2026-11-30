"""spxl_qld 전략(SPXL, QLD 규칙)을 '꺼진 상태(enabled=false)'로 설정에 추가한다. 이미 있으면 아무것도 바꾸지 않는다. 켜는 것은 따로.
사용 (~/stock_quant 에서): python3 qt/add_spxl_qld_config.py [거래소=NYSE] [보유수량=0] [평단USD]   (spcx_qld 설정을 복사, 종목/거래소/보유만 바꿈. 백업 후 저장, 다시 읽어 검증)"""
import json, shutil, sys
from datetime import datetime
from decimal import Decimal
from pathlib import Path
ex = (sys.argv[1].upper() if len(sys.argv) > 1 else None) or next((v.get("exchange") for k, v in json.loads((Path.home() / "stock_quant" / "qt_config.json").read_text())["strategies"].items() if v.get("symbol") == "SPXL" and v.get("exchange")), None) or "NYSE"
shares = int(sys.argv[2]) if len(sys.argv) > 2 else 0
avg = str(Decimal(sys.argv[3]).quantize(Decimal("0.01"))) if len(sys.argv) > 3 else "0"
assert shares >= 0 and (shares == 0 or Decimal(avg) > 0), "수량/평단 확인"
p = Path.home() / "stock_quant" / "qt_config.json"
c = json.loads(p.read_text()); S = c["strategies"]
if "spxl_qld" in S: raise SystemExit("이미 spxl_qld 설정이 있어 아무것도 바꾸지 않았습니다.")
b = json.loads(json.dumps(S["spcx_qld"]))
b.update(enabled=False, sell_enabled=False, symbol="SPXL", exchange=ex, history_start=datetime.now().strftime("%Y%m%d"),
         initial_position={"shares": shares, "avg_cost": avg if shares else "0"})
S["spxl_qld"] = b
shutil.copy(p, str(p) + ".bak_20261129_spxl_qld")
p.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
n = json.loads(p.read_text())["strategies"]["spxl_qld"]
assert n["enabled"] is False and n["symbol"] == "SPXL" and n["initial_position"]["shares"] == shares
print("저장 확인 완료 (꺼짐):", json.dumps(n, ensure_ascii=False))
same = [k for k, v in S.items() if k != "spxl_qld" and v.get("symbol") == "SPXL" and v.get("enabled")]
if same: print("주의: 같은 종목(SPXL)을 켠 전략이 있어 켜면 충돌합니다:", same)
