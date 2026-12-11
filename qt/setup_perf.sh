#!/bin/bash
# 계좌별 성과 자동 기록 등록: 한국시간(Mac 시각) 화~토 06:20, 08:20(재시도) - 두 계좌(bin, k2) 읽기 전용 조회 후 저장
# 뉴욕 장 마감 16:00 = 한국 06:00(겨울) / 05:00(서머타임). 같은 날 기록이 있으면 08:20 실행은 건너뜁니다.
# 주문을 내지 않고, 주문 저널도 쓰지 않습니다. 저장: ~/stock_quant/qt_state/perf.sqlite3
set -e
ROOT="$HOME/stock_quant"
PY="$HOME/.local/share/uv/tools/kwcli/bin/python"; [ -x "$PY" ] || PY=python3
LABEL="com.qt.perf"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
mkdir -p "$HOME/Library/LaunchAgents"
SLOTS=""
for WD in 2 3 4 5 6; do
  for H in 6 8; do
    SLOTS="$SLOTS<dict><key>Weekday</key><integer>$WD</integer><key>Hour</key><integer>$H</integer><key>Minute</key><integer>20</integer></dict>"
  done
done
cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array>
    <string>$PY</string><string>-m</string><string>qt.perf</string><string>record</string>
  </array>
  <key>WorkingDirectory</key><string>$ROOT</string>
  <key>EnvironmentVariables</key><dict>
    <key>PATH</key><string>$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
  </dict>
  <key>StartCalendarInterval</key><array>$SLOTS</array>
  <key>StandardOutPath</key><string>$ROOT/qt_perf.log</string>
  <key>StandardErrorPath</key><string>$ROOT/qt_perf.err</string>
</dict></plist>
PL
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "등록 완료: $LABEL (화~토 06:20, 08:20). 기록: ~/stock_quant/qt_perf.log"
echo "지금 기록: cd ~/stock_quant && $PY -m qt.perf record"
echo "리포트:    cd ~/stock_quant && $PY -m qt.perf report --period month"
