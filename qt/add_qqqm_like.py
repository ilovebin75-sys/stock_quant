"""QQQM 과 같은 규칙의 전략을 '꺼진 상태(enabled=false)'로 추가한다. 사용: python3 qt/add_qqqm_like.py 전략id 종목 보유수량 평균단가(USD) [사이클일수=40] [매수한도USD]
예) python3 qt/add_qqqm_like.py spcx_qld SPCX 3 120.5 20 150    (보유 없음이면 0 0)   /   python3 qt/add_qqqm_like.py ant ANT 5 97.25
전략 파일 qt/strategies/<전략id>.py 가 있어야 한다. 이미 있으면 아무것도 바꾸지 않는다. 켜는 것은 따로. 백업 후 저장, 다시 읽어 검증."""
import json, shutil, sys
from datetime import datetime
from decimal import Decimal
from pathlib import Path
if len(sys.argv) not in (5, 6, 7): sys.exit(__doc__)
cycle = int(sys.argv[5]) if len(sys.argv) > 5 else 40
maxbuy = sys.argv[6] if len(sys.argv) > 6 else None
sid, sym = sys.argv[1], sys.argv[2].upper()
shares = int(sys.argv[3]); avg = str(Decimal(sys.argv[4]).quantize(Decimal("0.01")))
assert shares >= 0 and (shares == 0 or Decimal(avg) > 0), "수량/평단 확인"
assert (Path(__file__).parent / "strategies" / f"{sid}.py").exists(), "전략 파일이 없습니다"
p = Path.home() / "stock_quant" / "qt_config.json"
c = json.loads(p.read_text()); S = c["strategies"]
if sid in S: raise SystemExit(f"이미 {sid} 설정이 있어 아무것도 바꾸지 않았습니다.")
q = S["qqqm"]
S[sid] = {"enabled": False, "symbol": sym, "exchange": "NASDAQ", "cycle_len": cycle,
          "avg_cost_field": q.get("avg_cost_field", "frgn_stk_book_uv"),
          "max_order_notional_usd": q.get("max_order_notional_usd", "400"),
          "history_start": datetime.now().strftime("%Y%m%d"),
          "initial_position": {"shares": shares, "avg_cost": avg if shares else "0"},
          "params": {**q.get("params", {}), **({"max_buy_usd": maxbuy} if maxbuy else {})}, "sell_enabled": False,
          "auto_rebase_manual_sell": True, "auto_rebase_manual_buy": True}
shutil.copy(p, str(p) + f".bak_20261128_{sid}")
p.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
n = json.loads(p.read_text())["strategies"][sid]
assert n["enabled"] is False and n["symbol"] == sym and n["initial_position"]["shares"] == shares
print("저장 확인 완료 (꺼짐):", json.dumps(n, ensure_ascii=False))
