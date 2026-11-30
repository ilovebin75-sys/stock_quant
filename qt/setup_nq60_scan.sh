#!/bin/bash
# NQ60 후보 찾기 자동 실행 등록 (k2계좌, 읽기 전용). 평일(월~금) 한국 시간 21:40 에 하루 한 번 돈다.
# 미국 장 시작(한국 22:30 또는 23:30) 전에 '전날 EMA20 돌파 마감' 종목을 찾아 qt_state_k2/nq60/scan_<날짜>.json 에 적는다.
set -e
PY="$HOME/.local/share/uv/tools/kwcli/bin/python"
LABEL="com.qt.k2.nq60scan"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
mkdir -p "$HOME/Library/LaunchAgents" "$HOME/stock_quant/qt_state_k2/nq60"
{
cat <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array>
    <string>$PY</string><string>-m</string><string>qt.k2.nq60_scan</string>
    <string>--config</string><string>$HOME/stock_quant/qt_config_k2.json</string>
  </array>
  <key>WorkingDirectory</key><string>$HOME/stock_quant</string>
  <key>EnvironmentVariables</key><dict>
    <key>PATH</key><string>$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin</string>
  </dict>
  <key>StartCalendarInterval</key><array>
PL
for wd in 1 2 3 4 5; do
  echo "    <dict><key>Weekday</key><integer>$wd</integer><key>Hour</key><integer>21</integer><key>Minute</key><integer>40</integer></dict>"
done
cat <<PL
  </array>
  <key>StandardOutPath</key><string>$HOME/stock_quant/qt_nq60_scan.log</string>
  <key>StandardErrorPath</key><string>$HOME/stock_quant/qt_nq60_scan.err</string>
</dict></plist>
PL
} > "$PLIST"
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "등록 완료: $LABEL (평일 21:40). 로그: ~/stock_quant/qt_nq60_scan.log"
