"""bin 에 usd_qld 전략(USD, tqqq_qld 규칙 + 매도1·2·3 켜짐 + 1회 주문 25만원 안 최대 주수)을 추가하고 usd_pro/ssg_pro(롱숏) 를 끈다.
사용 (~/stock_quant 에서): python3 qt/add_usd_qld_config.py [예산원=250000]
tqqq_qld 설정을 복사하고 종목/거래소/한도는 usd_pro 설정 값 사용. 시작 보유 0주 (usd_pro 보유는 그대로 남으므로 앱에서 확인). 이미 있으면 아무것도 바꾸지 않는다. 백업 후 저장, 다시 읽어 검증."""
import json, shutil, sys
from datetime import datetime
from pathlib import Path
p = Path.home() / "stock_quant" / "qt_config.json"
c = json.loads(p.read_text()); S = c["strategies"]
budget = str(int(sys.argv[1])) if len(sys.argv) > 1 else "250000"
if "usd_qld" in S: raise SystemExit("이미 usd_qld 설정이 있어 아무것도 바꾸지 않았습니다.")
src, base = S["usd_pro"], S["tqqq_qld"]
new = json.loads(json.dumps(base))
new.update(enabled=True, sell_enabled=True, module="usd_qld", symbol="USD", exchange=src.get("exchange", "AMEX"),
           history_start=datetime.now().strftime("%Y%m%d"), initial_position={"shares": 0, "avg_cost": "0"})
new.pop("cycle_start_date", None)
if "max_order_notional_usd" in src: new["max_order_notional_usd"] = src["max_order_notional_usd"]
pr = new.setdefault("params", {})
pr.pop("max_buy_usd", None)
pr["order_budget_krw"] = budget; pr["fx_krw_per_usd"] = "1400"; pr["ema_sell_enabled"] = True
off = {}
for k in ("usd_pro", "ssg_pro"):
    off[k] = S[k].get("enabled"); S[k]["enabled"] = False
S["usd_qld"] = new
shutil.copy(p, str(p) + ".bak_20261211_usdqld")
p.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
n = json.loads(p.read_text())["strategies"]
assert n["usd_qld"]["enabled"] is True and n["usd_qld"]["symbol"] == "USD" and n["usd_pro"]["enabled"] is False and n["ssg_pro"]["enabled"] is False
print("저장 확인 완료:", json.dumps(n["usd_qld"], ensure_ascii=False))
print("꺼짐 처리 (이전 enabled):", off)
same = [k for k, v in n.items() if k != "usd_qld" and v.get("symbol") == "USD" and v.get("enabled")]
print("주의: 같은 종목(USD)을 켠 전략이 있어 충돌합니다:" if same else "같은 종목을 켠 전략 없음 (충돌 없음)", same or "")
