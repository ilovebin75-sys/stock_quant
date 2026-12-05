#!/bin/bash
# 전략 대시보드 실행 (읽기 전용, 앞에서 실행). 사용: bash ~/stock_quant/qt/dashboard.sh [--port 9000] [--no-broker]
# 서버에서 계속 띄워 두려면 dashboard_start.sh 를 쓴다.
export PATH="$HOME/.local/bin:$PATH"          # kiwoomcli
cd ~/stock_quant || exit 1
PY=~/.local/share/uv/tools/kwcli/bin/python
[ -x "$PY" ] || PY=python3
PORT=8765
args=("$@"); for ((i=0;i<${#args[@]};i++)); do [ "${args[$i]}" = "--port" ] && PORT="${args[$((i+1))]}"; done
if command -v open >/dev/null; then ( sleep 2; open "http://127.0.0.1:${PORT}" ) & fi   # 맥에서만 브라우저 자동 열기
exec "$PY" -m qt.dashboard "$@"
