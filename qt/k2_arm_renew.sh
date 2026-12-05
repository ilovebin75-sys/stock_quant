#!/bin/bash
# k2계좌 실주문 허용 토큰만 30일 연장 (전략 켜기/끄기는 건드리지 않음). 사용: bash ~/stock_quant/qt/k2_arm_renew.sh
set -e
UNTIL=$(export TZ=America/New_York; date -v+30d +%Y%m%d 2>/dev/null || date -d "+30 days" +%Y%m%d)   # 맥(BSD)·리눅스 서버 둘 다
echo "I_ACCEPT_REAL_ORDERS_UNTIL_$UNTIL" > "$HOME/stock_quant/qt_arm_k2.txt"
echo "허용 토큰: $UNTIL(뉴욕)까지 실주문 허용 (k2계좌만)"
