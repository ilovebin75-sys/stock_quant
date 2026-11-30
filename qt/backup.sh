#!/bin/bash
# qt/ 안팎의 QQQM 자동매매 파일을 빠짐없이 zip 으로 묶습니다 (기본: 바탕화면).
#   bash ~/stock_quant/qt/backup.sh [저장폴더] [--with-legacy]
# 포함: qt/(코드), qt_config.json(설정), qt_state/(주문 저널), qqqm_arm.txt(허용 토큰), STOP(있으면),
#       qt_runner.log/.err(로그), ~/Library/LaunchAgents/com.qqqm.runner.plist(자동 실행 등록)
# --with-legacy: 예전 소스 폴더(qqqm_live_integration, quant_common_v55)까지 포함
set -e
DEST="$HOME/Desktop"; LEGACY=0
for a in "$@"; do case "$a" in --with-legacy) LEGACY=1;; *) DEST="$a";; esac; done
OUT="$DEST/qqqm_full_backup_$(date +%Y%m%d_%H%M%S).zip"
cd "$HOME"
CAND=(stock_quant/qt stock_quant/qt_config.json stock_quant/qt_state stock_quant/qqqm_arm.txt stock_quant/STOP
      stock_quant/qt_runner.log stock_quant/qt_runner.err Library/LaunchAgents/com.qqqm.runner.plist)
[ "$LEGACY" = 1 ] && CAND+=(stock_quant/qqqm_live_integration stock_quant/quant_common_v55)
FILES=(); for f in "${CAND[@]}"; do [ -e "$f" ] && FILES+=("$f"); done
mkdir -p "$DEST"
zip -qr "$OUT" "${FILES[@]}" -x "*/__pycache__/*" "*/.venv/*"
echo "백업 완료: $OUT"; echo "포함된 항목:"; printf '  %s\n' "${FILES[@]}"
