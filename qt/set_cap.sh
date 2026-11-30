#!/bin/bash
# 전략의 주문당 한도($, 가격 x 수량) 변경: bash ~/stock_quant/qt/set_cap.sh 800 [전략id=qqqm]
set -e
CAP="$1"; SID="${2:-qqqm}"
[ -n "$CAP" ] || { echo "사용법: bash set_cap.sh 금액   (예: bash set_cap.sh 800)"; exit 1; }
PY="$HOME/.local/share/uv/tools/kwcli/bin/python"; [ -x "$PY" ] || PY=python3
CAP="$CAP" SID="$SID" HOME="$HOME" "$PY" - <<'PYEOF'
import json, os, pathlib, sys
try:
    cap = float(os.environ["CAP"])
except ValueError:
    sys.exit("금액은 숫자로 입력해 주세요")
if not 1 <= cap <= 50000:
    sys.exit("한도는 1 ~ 50000 달러 사이로 입력해 주세요")
p = pathlib.Path(os.environ["HOME"]) / "stock_quant/qt_config.json"
c = json.loads(p.read_text())
sid = os.environ["SID"]
old = c["strategies"][sid].get("max_order_notional_usd")
c["strategies"][sid]["max_order_notional_usd"] = os.environ["CAP"]
p.write_text(json.dumps(c, indent=2, ensure_ascii=False))
print(f"{sid} 주문당 한도: {old} -> {os.environ['CAP']}")
PYEOF
