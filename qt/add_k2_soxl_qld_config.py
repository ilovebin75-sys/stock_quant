"""K2 계좌(qt_config_k2.json)에 soxl_qld 전략(bin soxl_qld 와 같은 규칙: QLD 규칙 + 청산 X + 매도1·2·3 + 손절 L + 1회차 MACD 진입)을 추가한다.
사용 (~/stock_quant 에서): python3 qt/add_k2_soxl_qld_config.py [예산원=300000] [상한USD=450]
bin 설정(qt_config.json) 의 soxl_qld 를 복사해 모듈(k2.soxl_qld)·예산·상한만 바꾸고 시작 보유 0주로 켠다. 같은 종목(SOXL)의 다른 K2 전략이 켜져 있으면 겹치므로 꺼진 채로 추가한다.
이미 있으면 아무것도 바꾸지 않는다. 백업 후 저장, 다시 읽어 검증. K2 가 이미 SOXL 을 들고 있으면 켜기 전에 transfer_broker_hold 로 입고해야 한다."""
import json, shutil, sys
from datetime import datetime
from pathlib import Path
home = Path.home() / "stock_quant"
bp, kp = home / "qt_config.json", home / "qt_config_k2.json"
budget = str(int(sys.argv[1])) if len(sys.argv) > 1 else "300000"
cap = str(int(sys.argv[2])) if len(sys.argv) > 2 else "450"
b = json.loads(bp.read_text())["strategies"].get("soxl_qld")
if b is None: raise SystemExit("bin 설정에 soxl_qld 가 없습니다.")
c = json.loads(kp.read_text()); S = c["strategies"]
if "soxl_qld" in S: raise SystemExit("이미 K2 에 soxl_qld 설정이 있어 아무것도 바꾸지 않았습니다.")
same = [k for k, v in S.items() if str(v.get("symbol", "")).upper() == "SOXL" and v.get("enabled")]
n = json.loads(json.dumps(b))
n.update(module="k2.soxl_qld", symbol="SOXL", enabled=not same, max_order_notional_usd=cap,
         history_start=datetime.now().strftime("%Y%m%d"), initial_position={"shares": 0, "avg_cost": "0"})
n.pop("cycle_start_date", None); n.pop("transfer_in", None)
pr = n.setdefault("params", {})
pr.pop("max_buy_usd", None)
pr.update(order_budget_krw=budget, fx_krw_per_usd=pr.get("fx_krw_per_usd", "1400"))
S["soxl_qld"] = n
shutil.copy(kp, str(kp) + ".bak_20261212_soxlqld")
kp.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
r = json.loads(kp.read_text())["strategies"]["soxl_qld"]
assert r["module"] == "k2.soxl_qld" and r["symbol"] == "SOXL" and r["max_order_notional_usd"] == cap and r["params"]["order_budget_krw"] == budget
print("저장 확인 완료:", json.dumps(r, ensure_ascii=False))
print("같은 종목(SOXL) 켜진 K2 전략:", same or "없음", "→ 켜짐" if not same else "→ 겹쳐서 꺼진 채로 추가함")
