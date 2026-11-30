"""ant_qld 전략(ANT, QLD 규칙)을 '꺼진 상태(enabled=false)'로 설정에 추가한다. 이미 있으면 아무것도 바꾸지 않는다. 켜는 것은 따로.
사용 (~/stock_quant 에서): python3 qt/add_ant_qld_config.py [예산원=250000] [거래소]   (spcx_qld 설정을 복사, 종목/거래소만 바꿈. 거래소 기본 = 기존 ant 설정의 거래소, 없으면 NASDAQ.
시작 보유 0주 — 보유 반영은 set_initial_from_broker 로. 백업 후 저장, 다시 읽어 검증)"""
import json, shutil, sys
from datetime import datetime
from pathlib import Path
p = Path.home() / "stock_quant" / "qt_config.json"
c = json.loads(p.read_text()); S = c["strategies"]
budget = str(int(sys.argv[1])) if len(sys.argv) > 1 else "250000"
ex = (sys.argv[2].upper() if len(sys.argv) > 2 else None) or (S.get("ant") or {}).get("exchange") or "NASDAQ"
if "ant_qld" in S: raise SystemExit("이미 ant_qld 설정이 있어 아무것도 바꾸지 않았습니다.")
b = json.loads(json.dumps(S["spcx_qld"]))
b.update(enabled=False, sell_enabled=False, symbol="ANT", exchange=ex, history_start=datetime.now().strftime("%Y%m%d"),
         initial_position={"shares": 0, "avg_cost": "0"})
b.pop("cycle_start_date", None)
b["params"].pop("max_buy_usd", None)
b["params"]["order_budget_krw"] = budget
b["params"]["fx_krw_per_usd"] = "1400"
S["ant_qld"] = b
shutil.copy(p, str(p) + ".bak_20261130_ant_qld")
p.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
n = json.loads(p.read_text())["strategies"]["ant_qld"]
assert n["enabled"] is False and n["symbol"] == "ANT" and n["params"]["order_budget_krw"] == budget and "max_buy_usd" not in n["params"]
print("저장 확인 완료 (꺼짐):", json.dumps(n, ensure_ascii=False))
same = [k for k, v in S.items() if k != "ant_qld" and v.get("symbol") == "ANT" and v.get("enabled")]
print("주의: 같은 종목(ANT)을 켠 전략이 있어 켜면 충돌합니다:" if same else "같은 종목을 켠 전략 없음 (충돌 없음)", same or "")
