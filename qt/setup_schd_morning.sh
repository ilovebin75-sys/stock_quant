#!/bin/bash
# SCHD 아침 리포트 자동 발송 등록: 한국시간 화~토 07:15 (미국 월~금 장 마감 후) 메일 + 텔레그램
# 실주문(enabled + 허용 토큰 유효 + STOP 없음)일 때만 실제로 발송, 그 전에는 schd_morning.log 에만 기록
set -e
ROOT="$HOME/stock_quant"
PY="$HOME/.local/share/uv/tools/kwcli/bin/python"; [ -x "$PY" ] || PY=python3
LABEL="com.qt.schd.morning"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
mkdir -p "$HOME/Library/LaunchAgents"
cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array>
    <string>$PY</string><string>-m</string><string>qt.schd_morning</string><string>--send</string>
  </array>
  <key>WorkingDirectory</key><string>$ROOT</string>
  <key>EnvironmentVariables</key><dict>
    <key>PATH</key><string>$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
  </dict>
  <key>StartCalendarInterval</key><array>
$(for d in 2 3 4 5 6; do echo "    <dict><key>Weekday</key><integer>$d</integer><key>Hour</key><integer>7</integer><key>Minute</key><integer>15</integer></dict>"; done)
  </array>
  <key>StandardOutPath</key><string>$ROOT/schd_morning.log</string>
  <key>StandardErrorPath</key><string>$ROOT/schd_morning.err</string>
</dict></plist>
PL
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "등록 완료: $LABEL (한국시간 화~토 07:15). 기록: ~/stock_quant/schd_morning.log"
echo "테스트 발송: cd ~/stock_quant && $PY -m qt.schd_morning --send --force"
