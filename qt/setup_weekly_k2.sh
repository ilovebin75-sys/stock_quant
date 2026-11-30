#!/bin/bash
# k2계좌 주간 매매실적: 매주 토·일요일 08:15(Mac 시각) [k2계좌] 제목으로 텔레그램만 발송. quant_k2 키움 계좌 주문내역 기준.
# bin계좌 주간 리포트(com.qt.weekly)는 그대로 둡니다.
set -e
ROOT="$HOME/stock_quant"
PY="$HOME/.local/share/uv/tools/kwcli/bin/python"; [ -x "$PY" ] || PY=python3
CFG="$ROOT/qt_config_k2.json"
LABEL="com.qt.k2.weekly"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
mkdir -p "$HOME/Library/LaunchAgents"
cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array>
    <string>$PY</string><string>-m</string><string>qt.weekly_report</string><string>--config</string><string>$CFG</string>
    <string>--send</string><string>--only</string><string>telegram</string>
  </array>
  <key>WorkingDirectory</key><string>$ROOT</string>
  <key>EnvironmentVariables</key><dict>
    <key>PATH</key><string>$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
  </dict>
  <key>StartCalendarInterval</key><array>
    <dict><key>Weekday</key><integer>6</integer><key>Hour</key><integer>8</integer><key>Minute</key><integer>15</integer></dict>
    <dict><key>Weekday</key><integer>0</integer><key>Hour</key><integer>8</integer><key>Minute</key><integer>15</integer></dict>
  </array>
  <key>StandardOutPath</key><string>$ROOT/qt_weekly_k2.log</string>
  <key>StandardErrorPath</key><string>$ROOT/qt_weekly_k2.err</string>
</dict></plist>
PL
if [ -z "$QT_SETUP_DRYRUN" ]; then
  launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
  launchctl bootstrap "gui/$(id -u)" "$PLIST"
fi
echo "등록 완료: $LABEL (매주 토·일요일 08:15, 텔레그램). 기록: ~/stock_quant/qt_weekly_k2.log"
echo "미리보기: cd ~/stock_quant && $PY -m qt.weekly_report --config $CFG"
echo "즉시 발송: cd ~/stock_quant && $PY -m qt.weekly_report --config $CFG --send --only telegram"
