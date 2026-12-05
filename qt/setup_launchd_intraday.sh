#!/bin/bash
# 나스닥선물 관찰(주문 없음) 자동 실행 등록: 평일 08:55 시작 -> 한국 정규장 동안 1분 간격 수집·신호 -> 15:35 자동 종료.
# 노트북 전용. 라벨/로그가 기존 러너와 분리돼 있습니다.
set -e
PY="$HOME/.local/share/uv/tools/kwcli/bin/python"
LABEL="com.qt.intraday.watch"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
mkdir -p "$HOME/Library/LaunchAgents"
{
cat <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array>
    <string>$PY</string><string>-m</string><string>qt.intraday_watch</string><string>watch</string>
  </array>
  <key>WorkingDirectory</key><string>$HOME/stock_quant</string>
  <key>EnvironmentVariables</key><dict>
    <key>PATH</key><string>$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin</string>
  </dict>
  <key>StartCalendarInterval</key><array>
PL
for d in 1 2 3 4 5; do
  echo "    <dict><key>Weekday</key><integer>$d</integer><key>Hour</key><integer>8</integer><key>Minute</key><integer>55</integer></dict>"
done
cat <<PL
  </array>
  <key>StandardOutPath</key><string>$HOME/stock_quant/qt_intraday.log</string>
  <key>StandardErrorPath</key><string>$HOME/stock_quant/qt_intraday.err</string>
</dict></plist>
PL
} > "$PLIST"
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "등록 완료: $LABEL (평일 08:55 시작, 15:35 종료). 로그: ~/stock_quant/qt_intraday.log"
