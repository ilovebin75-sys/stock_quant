#!/bin/bash
# 서버용: 대시보드를 백그라운드로 띄운다 (이미 떠 있으면 아무것도 안 함). 읽기 전용, 127.0.0.1:8765 에서만 응답.
#   bash ~/stock_quant/qt/dashboard_start.sh          # 시작/확인
#   bash ~/stock_quant/qt/dashboard_start.sh stop     # 끄기
# 맥에서 보기: ssh -N -L 8765:127.0.0.1:8765 quant  → http://127.0.0.1:8765
export PATH="$HOME/.local/bin:$PATH"
cd ~/stock_quant || exit 1
PAT="-m qt.dashboard"
if [ "$1" = "stop" ]; then pkill -f -- "$PAT" && echo "대시보드 끔" || echo "떠 있는 대시보드 없음"; exit 0; fi
if pgrep -f -- "$PAT" >/dev/null; then echo "대시보드 이미 실행 중 (pid $(pgrep -f -- "$PAT" | tr '\n' ' '))"; exit 0; fi
PY=~/.local/share/uv/tools/kwcli/bin/python
[ -x "$PY" ] || PY=python3
nohup "$PY" -m qt.dashboard --host 127.0.0.1 --port 8765 >> ~/stock_quant/dashboard.log 2>&1 &
sleep 2
pgrep -f -- "$PAT" >/dev/null && echo "대시보드 시작 (로그 ~/stock_quant/dashboard.log)" || { echo "시작 실패:"; tail -20 ~/stock_quant/dashboard.log; exit 1; }
