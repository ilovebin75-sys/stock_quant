#!/bin/bash
# k2계좌 실매매 끄기: STOP_k2(긴급정지) + 전략 enabled=false + 허용 토큰 삭제. bin계좌는 영향 없음.
ROOT="$HOME/stock_quant"
PY="$HOME/.local/share/uv/tools/kwcli/bin/python"; [ -x "$PY" ] || PY=python3
CFG="$ROOT/qt_config_k2.json"
touch "$ROOT/STOP_k2"
QT_CFG="$CFG" "$PY" - <<'PY'
import json, os
p = os.environ["QT_CFG"]; d = json.load(open(p))
for sc in d["strategies"].values():
    sc["enabled"] = False
json.dump(d, open(p, "w"), ensure_ascii=False, indent=2)
print("꺼짐:", {k: v["enabled"] for k, v in d["strategies"].items()})
PY
rm -f "$ROOT/qt_arm_k2.txt"
echo "k2계좌 실매매 중지 (STOP_k2 생성, 허용 토큰 삭제). 이미 접수된 주문은 키움 앱에서 직접 취소하세요."
