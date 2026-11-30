#!/usr/bin/env python3
"""upro_vix(UPRO VIX 분할매수) 설정을 bin 설정(~/stock_quant/qt_config.json)에 추가한다. 꺼짐 + 매도 꺼짐 상태로만 추가하며 켜기는 따로 한다.
사용: python3 qt/add_upro_vix_config.py [UPRO거래소 NASDAQ|NYSE|AMEX 기본 NYSE] [환율 기본 1450]
설정은 sso_vix 가 있으면 그 params 를 그대로 복사한다(같은 로직). UPRO 를 이미 쓰는 켜진 전략이 있으면 알려 준다(종목이 겹치면 켤 수 없음)."""
import json, shutil, sys
from datetime import datetime
from pathlib import Path

cfgp = Path.home() / "stock_quant" / "qt_config.json"
c = json.loads(cfgp.read_text()); S = c["strategies"]
if "upro_vix" in S:
    sys.exit("upro_vix 는 이미 설정에 있습니다 (변경 없음).")
ex = (sys.argv[1].upper() if len(sys.argv) > 1 else None) or next((v.get("exchange") for k, v in S.items() if v.get("symbol") == "UPRO" and v.get("exchange")), None) or "NYSE"
if ex not in ("NASDAQ", "NYSE", "AMEX"):
    sys.exit("UPRO 거래소는 NASDAQ|NYSE|AMEX 중 하나여야 합니다.")
fx = sys.argv[2] if len(sys.argv) > 2 else None
base = S.get("sso_vix") or {}
params = json.loads(json.dumps(base.get("params") or {"tiers": [20, 25, 30], "tier_budget_krw": 1000000, "exit_vix": 15, "fx_krw_per_usd": "1450",
                      "buy_multiplier": "1.03", "exit_sell_multiplier": "0.97", "a_start_ny": "15:30", "a_end_ny": "15:50"}))
if fx:
    params["fx_krw_per_usd"] = fx
shutil.copy(cfgp, str(cfgp) + ".bak_" + datetime.now().strftime("%Y%m%d") + "_uprovix")
S["upro_vix"] = {"enabled": False, "sell_enabled": False, "symbol": "UPRO", "exchange": ex,
                 "max_order_notional_usd": base.get("max_order_notional_usd", "800"), "max_total_invested_krw": base.get("max_total_invested_krw", "3300000"),
                 "history_start": datetime.now().strftime("%Y%m%d"), "initial_position": {"shares": 0, "avg_cost": "0"}, "params": params}
cfgp.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
back = json.loads(cfgp.read_text())["strategies"]["upro_vix"]            # 저장본을 다시 읽어 확인
assert back["symbol"] == "UPRO" and back["enabled"] is False and back["sell_enabled"] is False
print(f"저장 확인 완료. upro_vix 추가됨 (꺼짐 / 매도 꺼짐 / 거래소 {ex} / 단계 {params['tiers']} 각 {params['tier_budget_krw']:,}원 / 청산 VIX {params['exit_vix']} / 환율 가정 {params['fx_krw_per_usd']})")
clash = [k for k, v in S.items() if k != "upro_vix" and v.get("enabled") and v.get("symbol") == "UPRO"]
if clash:
    print("주의: UPRO 를 이미 쓰는 켜진 전략이 있어 upro_vix 를 켜면 겹쳐서 거부됩니다 ->", clash)
