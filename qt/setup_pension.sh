#!/bin/bash
# 연금 ETF 신호 리포트: 미리보기(발송 없음) -> 평일 15:10 자동 발송 (15:10 현재가 기준 신호) 등록 (메일 + 텔레그램)
# 메일/텔레그램 설정은 QQQM 리포트와 같은 파일(qt_mail.json, qt_telegram.json)을 그대로 사용합니다.
set -e
ROOT="$HOME/stock_quant"
PY="$HOME/.local/share/uv/tools/kwcli/bin/python"; [ -x "$PY" ] || PY=python3
LABEL="com.pension.etfreport"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
[ -f "$ROOT/qt_mail.json" ] || echo "주의: qt_mail.json 이 없습니다. 메일은 실패하고 텔레그램만 갑니다 (bash qt/setup_mail.sh 로 설정)."
[ -f "$ROOT/qt_telegram.json" ] || echo "주의: qt_telegram.json 이 없습니다. 텔레그램은 건너뜁니다 (bash qt/setup_telegram.sh 로 설정)."
echo "미리보기 (발송·장부 저장 없음)..."
(cd "$ROOT" && "$PY" -m qt.pension_report --dry --force) || { echo "미리보기 실패: 위 오류를 알려 주세요. (자동 발송은 등록하지 않았습니다)"; exit 1; }
read -r -p "지금 메일+텔레그램으로 한 번 보내 볼까요? [y/N] " ans
case "$ans" in y|Y) (cd "$ROOT" && "$PY" -m qt.pension_report --force) || echo "발송 중 일부 실패: 위 오류를 확인해 주세요.";; esac
mkdir -p "$HOME/Library/LaunchAgents"
DAYS=""
for d in 1 2 3 4 5; do
  DAYS="$DAYS<dict><key>Weekday</key><integer>$d</integer><key>Hour</key><integer>15</integer><key>Minute</key><integer>10</integer></dict>"
done
cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array>
    <string>$PY</string><string>-m</string><string>qt.pension_report</string>
  </array>
  <key>WorkingDirectory</key><string>$ROOT</string>
  <key>EnvironmentVariables</key><dict>
    <key>PATH</key><string>$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin</string>
  </dict>
  <key>StartCalendarInterval</key><array>$DAYS</array>
  <key>StandardOutPath</key><string>$ROOT/pension_report.log</string>
  <key>StandardErrorPath</key><string>$ROOT/pension_report.err</string>
</dict></plist>
PL
launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
echo "등록 완료: 평일 오후 3시 10분(Mac 시각)에 연금 ETF 신호를 메일+텔레그램으로 보냅니다."
echo "장부: ~/stock_quant/pension_state/ledger.csv / 해제: bash ~/stock_quant/qt/stop_pension.sh"
