#!/bin/bash
# k2계좌 실매매 켜기: 전략 enabled=true + 허용 토큰(30일) + STOP_k2 해제. 사용: bash ~/stock_quant/qt/k2_live_on.sh [qld] [tqqq]  (인자 없으면 둘 다)
set -e
ROOT="$HOME/stock_quant"
PY="$HOME/.local/share/uv/tools/kwcli/bin/python"; [ -x "$PY" ] || PY=python3
CFG="$ROOT/qt_config_k2.json"
IDS="${*:-qld tqqq}"
cp -p "$CFG" "$CFG.bak_live_on_$(date +%Y%m%d_%H%M%S)"
QT_IDS="$IDS" QT_CFG="$CFG" "$PY" - <<'PY'
import json, os
p = os.environ["QT_CFG"]; d = json.load(open(p))
for sid in os.environ["QT_IDS"].split():
    if sid not in d["strategies"]:
        raise SystemExit(f"전략 없음: {sid}")
    d["strategies"][sid]["enabled"] = True
    d["strategies"][sid]["sell_enabled"] = True
json.dump(d, open(p, "w"), ensure_ascii=False, indent=2)
print("켜짐:", {k: v["enabled"] for k, v in d["strategies"].items()})
PY
UNTIL=$(export TZ=America/New_York; date -v+30d +%Y%m%d 2>/dev/null || date -d "+30 days" +%Y%m%d)   # 맥(BSD)·리눅스 서버 둘 다
echo "I_ACCEPT_REAL_ORDERS_UNTIL_$UNTIL" > "$ROOT/qt_arm_k2.txt"
rm -f "$ROOT/STOP_k2"
echo "허용 토큰: $UNTIL(뉴욕)까지 실주문 허용 (k2계좌만)"
if launchctl print "gui/$(id -u)/com.qt.k2.runner" >/dev/null 2>&1; then
  echo "자동실행 com.qt.k2.runner: 등록됨 (5분 간격)"
else
  echo "경고: 자동실행이 등록돼 있지 않습니다 -> bash ~/stock_quant/qt/setup_launchd_k2.sh"
fi
echo "--- 지금 시점 점검 (DRY-RUN, 주문 없음) ---"
(cd "$ROOT" && "$PY" -m qt.run --config "$CFG" --strategy all) | head -60 || true
