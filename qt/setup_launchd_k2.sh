#!/bin/bash
# 새 계좌(quant_k2) 5분 간격 자동 실행 등록. 기존 com.qqqm.runner(quant_bin)와 라벨·설정·로그가 모두 분리돼 있습니다.
set -e
PY="$HOME/.local/share/uv/tools/kwcli/bin/python"
LABEL="com.qt.k2.runner"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
mkdir -p "$HOME/Library/LaunchAgents"
cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array>
    <string>$PY</string><string>-m</string><string>qt.run</string>
    <string>--config</string><string>$HOME/stock_quant/qt_config_k2.json</string>
    <string>--strategy</string><string>all</string><string>--live</string>
  </array>
  <key>WorkingDirectory</key><string>$HOME/stock_quant</string>
  <key>EnvironmentVariables</key><dict>
    <key>PATH</key><string>$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin</string>
  </dict>
  <key>StartInterval</key><integer>300</integer>
  <key>StandardOutPath</key><string>$HOME/stock_quant/qt_runner_k2.log</string>
  <key>StandardErrorPath</key><string>$HOME/stock_quant/qt_runner_k2.err</string>
</dict></plist>
PL
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "등록 완료: $LABEL (5분 간격). 로그: ~/stock_quant/qt_runner_k2.log"
