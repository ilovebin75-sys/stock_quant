"""bin 의 qld 설정을 'tqqq_qld 와 같은 규칙(module=qld_new) + 매도1·2·3 켜짐 + 1회 주문 25만원 안 최대 주수' 로 바꾼다 (예전 qld 규칙 대체).
사용 (~/stock_quant 에서): python3 qt/switch_qld_to_new.py [예산원=250000]
종목/거래소/시작 보유(initial_position)/history_start/cycle_start_date/enabled/sell_enabled 는 기존 qld 설정 값을 그대로 둔다 (DB 기록·보유 유지). 나머지는 tqqq_qld 설정을 복사. 백업 후 저장, 다시 읽어 검증."""
import json, shutil, sys
from pathlib import Path
p = Path.home() / "stock_quant" / "qt_config.json"
c = json.loads(p.read_text()); S = c["strategies"]
budget = str(int(sys.argv[1])) if len(sys.argv) > 1 else "250000"
old, base = S["qld"], S["tqqq_qld"]
if old.get("module") == "qld_new": raise SystemExit("이미 qld 가 qld_new 로 바뀌어 있어 아무것도 바꾸지 않았습니다.")
new = json.loads(json.dumps(base))
for k in ("symbol", "exchange", "history_start", "initial_position", "cycle_start_date", "enabled", "sell_enabled"):
    if k in old: new[k] = old[k]
    else: new.pop(k, None)
new["module"] = "qld_new"
if "max_order_notional_usd" in old: new["max_order_notional_usd"] = old["max_order_notional_usd"]
pr = new.setdefault("params", {})
pr.pop("max_buy_usd", None)
pr["order_budget_krw"] = budget
pr["fx_krw_per_usd"] = "1400"
pr["ema_sell_enabled"] = True
S["qld"] = new
shutil.copy(p, str(p) + ".bak_20261211_qldnew")
p.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
n = json.loads(p.read_text())["strategies"]["qld"]
assert n["module"] == "qld_new" and n["symbol"] == "QLD" and n["params"]["order_budget_krw"] == budget and n["params"]["ema_sell_enabled"] is True
print("저장 확인 완료:", json.dumps(n, ensure_ascii=False))
print("옛 qld: enabled=%s symbol=%s 보유=%s 한도(USD)=%s" % (old.get("enabled"), old.get("symbol"), old.get("initial_position"), old.get("max_order_notional_usd")))
same = [k for k, v in S.items() if k != "qld" and v.get("symbol") == "QLD" and v.get("enabled")]
print("주의: 같은 종목(QLD)을 켠 전략이 있어 충돌합니다:" if same else "같은 종목을 켠 전략 없음 (충돌 없음)", same or "")
