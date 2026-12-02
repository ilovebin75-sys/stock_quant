#!/usr/bin/env python3
"""VIX 신호 보기 (읽기 전용, 주문/설정 변경 없음). 사용 (~/stock_quant 에서): python3 -m qt.show_vix_signal
1) 지금 시각 VIX(Cboe 지연 시세, Yahoo)를 각각 받아 값/시각/나이를 보여 주고 2) 최근 종가와 sso_vix 단계 기준을 비교한다.
소스 형식이 바뀌었거나 막혀 있으면 어디서 실패했는지 그대로 출력한다 (장외 시간엔 시각이 오래돼 'STALE' 로 나올 수 있음)."""
import json
from datetime import datetime
from pathlib import Path
from qt.core import vixfeed
from qt.core.common import NY

now = datetime.now(NY)
for name, url, parse in (("Yahoo 1분봉", vixfeed.YAHOO_QUOTE_URL, vixfeed.parse_yahoo_quote), ("Cboe 지연 시세", vixfeed.CBOE_QUOTE_URL, vixfeed.parse_cboe_quote)):
    try:
        q = parse(vixfeed._curl(url))
        print(f"[{name}] VIX {q['value']:.2f}  시각 {q['time'].strftime('%Y-%m-%d %H:%M')} NY  (지금보다 {(now - q['time']).total_seconds() / 60:.0f}분 전)")
    except Exception as exc:
        print(f"[{name}] 실패: {type(exc).__name__}: {exc}")
cfgp = Path.home() / "stock_quant" / "qt_config.json"
cfg = json.loads(cfgp.read_text()) if cfgp.is_file() else {}
p = (cfg.get("strategies", {}).get("sso_vix") or {}).get("params", {})
tiers, ex = p.get("tiers", [20, 25, 30]), float(p.get("exit_vix", 15))      # 설정값이 문자열("15")이어도 비교되게
rows = vixfeed.load_vix((cfg.get("global") or {}).get("vix_cache") or "~/stock_quant/qt/state/vix_cache.csv")
print("최근 VIX 종가:", ", ".join(f"{d} {v:.2f}" for d, v in rows[-6:]))
d, v = rows[-1]
print(f"기준 {d} 종가 {v:.2f} -> 매수 단계 도달: {[t for t in tiers if v >= t] or '없음'} / 청산 기준 {ex} {'이하' if v <= ex else '초과'}")
