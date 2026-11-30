#!/bin/bash
# k2계좌 일일 리포트: 매일 07:05(Mac 시각)에 [k2계좌] 제목으로 메일 + 텔레그램 발송. 메일 설정(qt_mail.json)은 bin계좌와 같은 것을 씁니다.
# bin계좌 리포트(com.qqqm.mailreport, 07:00)는 그대로 둡니다.
set -e
ROOT="$HOME/stock_quant"
PY="$HOME/.local/share/uv/tools/kwcli/bin/python"; [ -x "$PY" ] || PY=python3
CFG="$ROOT/qt_config_k2.json"
LABEL="com.qt.k2.mailreport"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
[ -f "$ROOT/qt_mail.json" ] || { echo "메일 설정이 없습니다. 먼저 bash ~/stock_quant/qt/setup_mail.sh 를 실행하세요."; exit 1; }
if [ -z "$QT_SETUP_DRYRUN" ]; then
  echo "테스트 메일을 보냅니다..."
  (cd "$ROOT" && "$PY" -m qt.mail_report --test --config "$CFG") || { echo "테스트 메일 실패 (자동 발송은 등록하지 않았습니다)"; exit 1; }
fi
mkdir -p "$HOME/Library/LaunchAgents"
cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array>
    <string>$PY</string><string>-m</string><string>qt.mail_report</string><string>--config</string><string>$CFG</string>
  </array>
  <key>WorkingDirectory</key><string>$ROOT</string>
  <key>EnvironmentVariables</key><dict>
    <key>PATH</key><string>$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin</string>
  </dict>
  <key>StartCalendarInterval</key><dict>
    <key>Hour</key><integer>7</integer><key>Minute</key><integer>5</integer>
  </dict>
  <key>StandardOutPath</key><string>$ROOT/qt_mail_k2.log</string>
  <key>StandardErrorPath</key><string>$ROOT/qt_mail_k2.err</string>
</dict></plist>
PL
if [ -z "$QT_SETUP_DRYRUN" ]; then
  launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
  launchctl bootstrap "gui/$(id -u)" "$PLIST"
fi
echo "등록 완료: 매일 오전 7시 5분(Mac 시각)에 [k2계좌] 리포트를 보냅니다."
