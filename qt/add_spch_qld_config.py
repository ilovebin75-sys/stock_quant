"""bin 에 spch_qld 전략(SPCH, qld(qld_new) 규칙 + 매도1·2·3 규칙 켜짐(단 매도 스위치 sell_enabled 는 꺼짐) + 1회 주문 예산 안 최대 주수 + 1회 한도 상한)을 '꺼진 상태(enabled=false)'로 추가한다.
사용 (~/stock_quant 에서): python3 qt/add_spch_qld_config.py [익절배수=1.15] [예산원=2500000] [상한USD=4000]
qld 설정을 복사하고 종목/거래소/익절/예산/상한만 바꾼다 (거래소 기본 = 기존 spch 설정의 거래소, 없으면 AMEX). 시작 보유 0주, 매도(sell_enabled)는 꺼진 채 모으기만.
이미 있으면 아무것도 바꾸지 않는다. 켜는 것(기존 spch 끄기 포함)은 따로. 백업 후 저장, 다시 읽어 검증."""
import json, shutil, sys
from datetime import datetime
from pathlib import Path
p = Path.home() / "stock_quant" / "qt_config.json"
c = json.loads(p.read_text()); S = c["strategies"]
tp = sys.argv[1] if len(sys.argv) > 1 else "1.15"
budget = str(int(sys.argv[2])) if len(sys.argv) > 2 else "2500000"
cap = str(int(sys.argv[3])) if len(sys.argv) > 3 else "4000"
if "spch_qld" in S: raise SystemExit("이미 spch_qld 설정이 있어 아무것도 바꾸지 않았습니다.")
ex = (S.get("spch") or {}).get("exchange") or "AMEX"
b = json.loads(json.dumps(S["qld"]))
b.update(enabled=False, sell_enabled=False, module="spch_qld", symbol="SPCH", exchange=ex, max_order_notional_usd=cap,
         history_start=datetime.now().strftime("%Y%m%d"), initial_position={"shares": 0, "avg_cost": "0"})
b.pop("cycle_start_date", None); b.pop("transfer_in", None)
pr = b.setdefault("params", {})
pr.pop("max_buy_usd", None)
pr.update(tp_multiplier=tp, order_budget_krw=budget, fx_krw_per_usd="1400", ema_sell_enabled=True)
S["spch_qld"] = b
shutil.copy(p, str(p) + ".bak_20261211_spchqld")
p.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
n = json.loads(p.read_text())["strategies"]["spch_qld"]
assert n["enabled"] is False and n["symbol"] == "SPCH" and n["module"] == "spch_qld" and n["params"]["order_budget_krw"] == budget and n["max_order_notional_usd"] == cap
print("저장 확인 완료 (꺼짐):", json.dumps(n, ensure_ascii=False))
same = [(k, v.get("enabled")) for k, v in S.items() if k != "spch_qld" and str(v.get("symbol", "")).upper() == "SPCH"]
print("같은 종목(SPCH) 전략 (켜면 충돌하는 것은 enabled=True):", same or "없음")
