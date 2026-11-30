#!/usr/bin/env python3
"""sso_vix(VIX 분할매수) 설정을 bin 설정(~/stock_quant/qt_config.json)에 추가한다. 꺼짐 + 매도 꺼짐 상태로만 추가하며, 켜기는 따로 한다.
사용: python3 qt/add_sso_vix_config.py [SSO거래소 NASDAQ|NYSE|AMEX] [환율 기본 1450]
SSO 거래소는 설정에 sso/sso_pro 가 있으면 그 값을 쓴다. SSO 를 이미 쓰는 켜진 전략이 있으면 알려 준다(겹치면 켤 수 없음)."""
import json, shutil, sys
from datetime import datetime
from pathlib import Path

cfgp = Path.home() / "stock_quant" / "qt_config.json"
c = json.loads(cfgp.read_text()); S = c["strategies"]
if "sso_vix" in S:
    sys.exit("sso_vix 는 이미 설정에 있습니다 (변경 없음).")
ex = (sys.argv[1].upper() if len(sys.argv) > 1 else None) or next((v.get("exchange") for k, v in S.items() if v.get("symbol") == "SSO" and v.get("exchange")), None)
if ex not in ("NASDAQ", "NYSE", "AMEX"):
    sys.exit("SSO 거래소를 알 수 없습니다. 사용: add_sso_vix_config.py NASDAQ|NYSE|AMEX [환율]")
fx = sys.argv[2] if len(sys.argv) > 2 else "1450"
shutil.copy(cfgp, str(cfgp) + ".bak_" + datetime.now().strftime("%Y%m%d") + "_ssovix")
S["sso_vix"] = {
    "enabled": False, "sell_enabled": False, "symbol": "SSO", "exchange": ex,
    "max_order_notional_usd": "800", "max_total_invested_krw": "3300000",
    "history_start": datetime.now().strftime("%Y%m%d"),
    "initial_position": {"shares": 0, "avg_cost": "0"},
    "params": {"tiers": [20, 25, 30], "tier_budget_krw": 1000000, "exit_vix": 15, "fx_krw_per_usd": fx,
               "buy_multiplier": "1.03", "exit_sell_multiplier": "0.97", "a_start_ny": "15:30", "a_end_ny": "15:50"}}
cfgp.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
back = json.loads(cfgp.read_text())["strategies"]["sso_vix"]            # 저장본을 다시 읽어 확인
assert back["symbol"] == "SSO" and back["enabled"] is False and back["sell_enabled"] is False
print(f"저장 확인 완료. sso_vix 추가됨 (꺼짐 / 매도 꺼짐 / 거래소 {ex} / 단계 20·25·30 각 100만원 / 청산 VIX 15 / 환율 가정 {fx})")
clash = [k for k, v in S.items() if k != "sso_vix" and v.get("enabled") and v.get("symbol") == "SSO"]
if clash:
    print("주의: SSO 를 이미 쓰는 켜진 전략이 있어 sso_vix 를 켜면 겹쳐서 거부됩니다 ->", clash)
