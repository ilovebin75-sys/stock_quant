"""NVDA 전략(nvda, QQQM 과 같은 규칙) 설정을 '꺼진 상태(enabled=false)'로 추가한다. 사용: python3 qt/add_nvda.py 보유수량 평균단가(USD)   예) python3 qt/add_nvda.py 13 128.45
켜는 것은 따로 말씀하실 때만. 이미 있으면 아무것도 바꾸지 않는다. 백업 후 저장, 다시 읽어 검증."""
import json, shutil, sys
from decimal import Decimal
from pathlib import Path
if len(sys.argv) != 3: sys.exit(__doc__)
shares = int(sys.argv[1]); avg = str(Decimal(sys.argv[2]).quantize(Decimal("0.01")))
assert shares >= 0 and (shares == 0 or Decimal(avg) > 0), "수량/평단 확인"
p = Path.home() / "stock_quant" / "qt_config.json"
c = json.loads(p.read_text()); S = c["strategies"]
if "nvda" in S: raise SystemExit("이미 nvda 설정이 있어 아무것도 바꾸지 않았습니다.")
q = S["qqqm"]                                           # 같은 규칙: qqqm 의 시간/배수/비율을 그대로 복사
S["nvda"] = {
    "enabled": False, "symbol": "NVDA", "exchange": "NASDAQ", "cycle_len": 40,
    "avg_cost_field": q.get("avg_cost_field", "frgn_stk_book_uv"),
    "max_order_notional_usd": q.get("max_order_notional_usd", "400"),
    "history_start": __import__("datetime").datetime.now().strftime("%Y%m%d"),
    "initial_position": {"shares": shares, "avg_cost": avg if shares else "0"},
    "params": dict(q.get("params", {})),
    "sell_enabled": False,
    "auto_rebase_manual_sell": True, "auto_rebase_manual_buy": True,
}
shutil.copy(p, str(p) + ".bak_20261127_nvda")
p.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
n = json.loads(p.read_text())["strategies"]["nvda"]
assert n["enabled"] is False and n["symbol"] == "NVDA" and n["initial_position"]["shares"] == shares
print("저장 확인 완료 (꺼짐):", json.dumps(n, ensure_ascii=False))
