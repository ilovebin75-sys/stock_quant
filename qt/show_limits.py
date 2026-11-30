"""켜진 전략의 매수 한도를 보여준다 (읽기 전용). 사용 (~/stock_quant 에서): python3 -m qt.show_limits"""
import json
from pathlib import Path
c = json.loads((Path.home() / "stock_quant" / "qt_config.json").read_text())
S = c["strategies"]; g = c.get("global") or c.get("safety") or {}
print(f"{'전략id':10} {'종목':5} {'1회 매수한도':24} {'주문1건 안전한도':14} {'비고'}")
for k, v in S.items():
    if not v.get("enabled"): continue
    p = v.get("params") or {}
    if p.get("tier_budget_krw"): lim = f"단계당 {int(p['tier_budget_krw']):,}원"
    elif p.get("order_budget_krw"): lim = f"주문 1건 {int(float(p['order_budget_krw'])):,}원"
    elif p.get("a_budget_krw") or v.get("a_budget_krw"): lim = f"A {int(float(p.get('a_budget_krw') or v.get('a_budget_krw'))):,}원"
    elif p.get("max_buy_usd"): lim = f"${p['max_buy_usd']}"
    else: lim = f"고정수량 A{p.get('a_qty', '기본')} B{p.get('b_qty', '기본')}"
    note = "" if p.get("max_buy_usd") or p.get("order_budget_krw") or p.get("a_budget_krw") or p.get("tier_budget_krw") or v.get("a_budget_krw") else "한도 설정 없음(수량 고정/기본)"
    print(f"{k:10} {v.get('symbol',''):5} {lim:24} ${v.get('max_order_notional_usd','-'):13} {note}")
for key in ("max_total_invested_krw", "max_buy_premium", "max_order_notional_usd"):
    for src in (c, g):
        if isinstance(src, dict) and key in src: print("공통", key, "=", src[key])
