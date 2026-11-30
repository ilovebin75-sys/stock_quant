#!/bin/bash
# 텔레그램 폰 알림 설정: 봇 토큰 입력(화면에 안 보임) -> chat_id 자동 탐지 -> 저장(권한 600) -> 테스트 메시지
# 07:00 메일 자동 발송(com.qqqm.mailreport)이 같은 내용을 텔레그램으로도 보내므로 별도 등록은 필요 없습니다.
set -e
ROOT="$HOME/stock_quant"
PY="$HOME/.local/share/uv/tools/kwcli/bin/python"; [ -x "$PY" ] || PY=python3
CFG="$ROOT/qt_telegram.json"
if [ -f "$CFG" ]; then
  read -r -p "저장된 텔레그램 설정이 있습니다. 그대로 사용할까요? [Y/n] " ans
  case "$ans" in n|N) ;; *) (cd "$ROOT" && "$PY" -m qt.notify_telegram --test); exit $?;; esac
fi
echo "BotFather 에서 받은 봇 토큰을 붙여넣으세요 (입력 중 화면에 보이지 않습니다)."
read -rs -p "봇 토큰: " TOKEN; echo
TOKEN="${TOKEN// /}"
[ -n "$TOKEN" ] || { echo "비어 있습니다. 다시 실행해 주세요."; exit 1; }
echo "이제 텔레그램에서 방금 만든 봇을 열어 아무 말(예: hi)이나 한 번 보내 주세요."
read -r -p "보냈으면 Enter: " _
CID=$(cd "$ROOT" && QT_TG_TOKEN="$TOKEN" "$PY" -m qt.notify_telegram --find-chat-id) || {
  echo "chat_id 를 찾지 못했습니다. 봇에게 메시지를 보냈는지, 토큰이 맞는지 확인 후 다시 실행해 주세요."; exit 1; }
TOKEN="$TOKEN" CID="$CID" CFG="$CFG" "$PY" - <<'PYEOF'
import json, os, pathlib
p = pathlib.Path(os.environ["CFG"])
p.write_text(json.dumps({"token": os.environ["TOKEN"], "chat_id": os.environ["CID"]}))
os.chmod(p, 0o600)
PYEOF
unset TOKEN
echo "설정 저장 완료 (권한 600). 테스트 메시지를 보냅니다..."
(cd "$ROOT" && "$PY" -m qt.notify_telegram --test)
echo "완료: 내일 아침 7시부터 메일과 같은 내용이 텔레그램으로도 옵니다."
