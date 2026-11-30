#!/bin/bash
# 일일 리포트 메일 설정: 앱 비밀번호 입력(화면에 보이지 않음) -> 설정 저장(권한 600) -> 테스트 메일 -> 매일 07:00 자동 발송 등록
set -e
ROOT="$HOME/stock_quant"
PY="$HOME/.local/share/uv/tools/kwcli/bin/python"; [ -x "$PY" ] || PY=python3
MAIL="thatsnow@naver.com"
LABEL="com.qqqm.mailreport"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
NEW=1
if [ -f "$ROOT/qt_mail.json" ]; then
  read -r -p "저장된 메일 설정이 있습니다. 그대로 사용할까요? [Y/n] " ans
  case "$ans" in n|N) NEW=1;; *) NEW=0;; esac
fi
if [ "$NEW" = 1 ]; then
echo "네이버 애플리케이션 비밀번호를 입력하세요. 입력 중에는 화면에 보이지 않습니다."
read -rs -p "앱 비밀번호: " APP_PW; echo
APP_PW="${APP_PW// /}"
[ -n "$APP_PW" ] || { echo "비어 있습니다. 다시 실행해 주세요."; exit 1; }
QT_PW="$APP_PW" QT_USER="$MAIL" HOME="$HOME" "$PY" - <<'PYEOF'
import json, os, pathlib
p = pathlib.Path(os.environ["HOME"]) / "stock_quant/qt_mail.json"
p.write_text(json.dumps({"host": "smtp.naver.com", "port": 587, "user": os.environ["QT_USER"],
                         "password": os.environ["QT_PW"], "to": os.environ["QT_USER"]}))
os.chmod(p, 0o600)
PYEOF
unset APP_PW
echo "설정 저장 완료 (권한 600)."
fi
if [ -z "$QT_SETUP_DRYRUN" ]; then
  echo "테스트 메일을 보냅니다..."
  (cd "$ROOT" && "$PY" -m qt.mail_report --test) || { echo "테스트 메일 실패: 위 오류를 알려 주세요. (자동 발송은 등록하지 않았습니다)"; exit 1; }
fi
mkdir -p "$HOME/Library/LaunchAgents"
cat > "$PLIST" <<PL
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key><array>
    <string>$PY</string><string>-m</string><string>qt.mail_report</string>
  </array>
  <key>WorkingDirectory</key><string>$ROOT</string>
  <key>EnvironmentVariables</key><dict>
    <key>PATH</key><string>$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin</string>
  </dict>
  <key>StartCalendarInterval</key><dict>
    <key>Hour</key><integer>7</integer><key>Minute</key><integer>0</integer>
  </dict>
  <key>StandardOutPath</key><string>$ROOT/qt_mail.log</string>
  <key>StandardErrorPath</key><string>$ROOT/qt_mail.err</string>
</dict></plist>
PL
if [ -z "$QT_SETUP_DRYRUN" ]; then
  launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null || true
  launchctl bootstrap "gui/$(id -u)" "$PLIST"
fi
echo "등록 완료: 매일 오전 7시(Mac 시각)에 $MAIL 로 리포트를 보냅니다."
