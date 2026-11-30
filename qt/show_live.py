#!/usr/bin/env python3
"""실매매가 켜진 전략 보기 (읽기 전용, 설정 변경/주문 없음). 사용: python3 qt/show_live.py"""
import json
from pathlib import Path
c = json.loads((Path.home() / "stock_quant" / "qt_config.json").read_text())
g, S = c.get("global", {}), c["strategies"]
print("계좌 프로필:", g.get("profile", "quant_bin"))
on = {k: v for k, v in S.items() if v.get("enabled")}
print(f"켜진 전략 {len(on)}개 / 전체 {len(S)}개 (실주문은 LaunchAgent의 --live 실행 시 나감)\n")
print(f"{'전략id':<10}{'종목':<7}{'매수':<6}{'매도':<6}{'예산(원)':>10}{'익절':>7}  비고")
for k, v in on.items():
    p = v.get("params", {}) or {}
    bud = v.get("a_budget_krw") or p.get("a_budget_krw") or ""
    tp = p.get("tp_multiplier") or v.get("tp_multiplier") or ""
    tpt = f"+{round((float(tp)-1)*100)}%" if tp not in ("", None) else ""
    note = " ".join(t for t, key in (("수동매도반영", "auto_rebase_manual_sell"), ("수동매수반영", "auto_rebase_manual_buy")) if (v.get(key) or p.get(key)))
    print(f"{k:<10}{v.get('symbol',''):<7}{str(v.get('enabled')):<6}{str(v.get('sell_enabled')):<6}{str(bud):>10}{tpt:>7}  {note}")
off = [k for k, v in S.items() if not v.get("enabled")]
print("\n꺼진 전략:", ", ".join(off))
