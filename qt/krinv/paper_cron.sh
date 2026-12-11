#!/bin/bash
# KR 인버스(QQQ 15분) 모의 테스트 — 서버 cron 용 (주문 없음, 조회만). 평일 15:45 KST 에 한 번.
#   crontab 예: 45 15 * * 1-5 bash $HOME/stock_quant/qt/krinv/paper_cron.sh >> $HOME/stock_quant/kr_inverse_paper.log 2>&1
#   (서버 시간대가 KST 가 아니면 그에 맞게 시각을 바꿀 것)
cd "$HOME/stock_quant" || exit 1
export PATH="$HOME/.local/bin:$PATH"
PY="$HOME/.local/share/uv/tools/kwcli/bin/python"
echo "===== $(date '+%m-%d %H:%M') ====="
exec flock -n /tmp/kr_inverse_paper.lock "$PY" -m qt.krinv.paper < /dev/null
