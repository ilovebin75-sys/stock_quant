#!/bin/bash
# 대시보드 백테스트 자동 갱신 (서버 cron 용, 읽기 전용 — 주문 없음, 설정·장부 안 건드림)
#   auto  : 설정이나 전략 코드가 바뀐 전략만 다시 계산 (바뀐 게 없으면 1~2초 만에 끝, 로그도 안 남김)
#   daily : 일봉을 새로 받아 전체를 다시 계산 (2026 기간이 하루씩 늘어나는 것 반영)
# 두 작업은 같은 잠금 파일을 써서 겹쳐 돌지 않는다.
MODE="${1:-auto}"
cd "$HOME/stock_quant" || exit 1
export PATH="$HOME/.local/bin:$PATH"
PY="$HOME/.local/share/uv/tools/kwcli/bin/python"
ulimit -v 1000000
if [ "$MODE" = "daily" ]; then
  echo "===== 전체 다시 계산 $(date '+%m-%d %H:%M') ====="
  exec flock -w 1800 /tmp/bt_dashboard.lock nice -n 10 "$PY" -m qt.bt.bt_dashboard < /dev/null
else
  exec flock -n /tmp/bt_dashboard.lock nice -n 10 "$PY" -m qt.bt.bt_dashboard --auto < /dev/null
fi
