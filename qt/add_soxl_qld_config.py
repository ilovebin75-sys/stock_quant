"""soxl_qld 전략(SOXL, QLD 규칙)을 '꺼진 상태(enabled=false)'로 설정에 추가한다. 이미 있으면 아무것도 바꾸지 않는다. 켜는 것은 따로.
사용 (~/stock_quant 에서): python3 qt/add_soxl_qld_config.py [예산원=tqqq_qld 와 같음] [거래소]   (tqqq_qld 설정을 복사, 종목/거래소만 바꿈.
거래소 기본 = soxl_pro 설정의 거래소, 없으면 NYSE. 시작 보유 0주 — 보유 반영은 set_initial_from_broker 로. 백업 후 저장, 다시 읽어 검증)"""
import json, shutil, sys
from datetime import datetime
from pathlib import Path
p = Path.home() / "stock_quant" / "qt_config.json"
c = json.loads(p.read_text()); S = c["strategies"]
if "soxl_qld" in S: raise SystemExit("이미 soxl_qld 설정이 있어 아무것도 바꾸지 않았습니다.")
base = S["tqqq_qld"]
budget = str(int(sys.argv[1])) if len(sys.argv) > 1 else str(base["params"].get("order_budget_krw", "250000"))
ex = (sys.argv[2].upper() if len(sys.argv) > 2 else None) or (S.get("soxl_pro") or {}).get("exchange") or "NYSE"
b = json.loads(json.dumps(base))
b.update(enabled=False, sell_enabled=False, symbol="SOXL", exchange=ex, history_start=datetime.now().strftime("%Y%m%d"),
         initial_position={"shares": 0, "avg_cost": "0"})
b.pop("cycle_start_date", None)
b["params"].pop("max_buy_usd", None)
b["params"]["order_budget_krw"] = budget
b["params"]["fx_krw_per_usd"] = str(base["params"].get("fx_krw_per_usd", "1400"))
S["soxl_qld"] = b
shutil.copy(p, str(p) + ".bak_20261202_soxl_qld")
p.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
n = json.loads(p.read_text())["strategies"]["soxl_qld"]
assert n["enabled"] is False and n["symbol"] == "SOXL" and n["params"]["order_budget_krw"] == budget and "max_buy_usd" not in n["params"]
print("저장 확인 완료 (꺼짐):", json.dumps(n, ensure_ascii=False))
same = [k for k, v in S.items() if k != "soxl_qld" and v.get("symbol") == "SOXL" and v.get("enabled")]
print("주의: 같은 종목(SOXL)을 켠 전략이 있어 켜면 충돌합니다:" if same else "같은 종목을 켠 전략 없음 (충돌 없음)", same or "")
