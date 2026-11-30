# 새 키움 계좌(quant_k2) 운영 안내

안전장치·엔진(qt/core/)과 전략 기반 클래스(qt/strategies/base.py)는 quant_bin 과 공유하고,
k2 전략 파일과 계좌별 파일은 따로 둡니다.

```
qt/
  core/               공통 안전장치·엔진 (두 계좌 공유)
  strategies/         quant_bin 전략 (base.py 는 공유)
  k2/strategies/      quant_k2 전략: qld.py, tqqq.py (2026-11-21 원본 복사본, 서로 독립)
```
설정 `module: "k2.qld"` -> qt/k2/strategies/qld.py 를 불러옵니다(module 에 점이 없으면 기존처럼 qt/strategies/).
quant_bin 의 qld.py/tqqq.py 를 고쳐도 k2 는 바뀌지 않습니다(반대도 같음).

| 항목 | quant_bin (기존) | quant_k2 (새 계좌) |
|---|---|---|
| kiwoomcli 프로필(앱키) | quant_bin | quant_k2 |
| 설정 | qt_config.json | qt_config_k2.json |
| 주문 저널 | qt_state/journal.sqlite3 | qt_state_k2/journal.sqlite3 |
| 허용 토큰 | qqqm_arm.txt | qt_arm_k2.txt |
| 긴급 정지 | STOP | STOP_k2 |
| 자동 실행 | com.qqqm.runner | com.qt.k2.runner |
| 로그 | qt_runner.log/.err | qt_runner_k2.log/.err |

## 1. 앱키 등록 (직접 터미널에서, 키를 채팅에 붙여넣지 마세요)
```
kiwoomcli setup --help            # 프로필 지정 옵션 이름 확인
kiwoomcli setup --profile quant_k2   # 새 계좌 App Key / Secret 입력 (macOS 키체인에 저장)
```
## 2. 계좌가 제대로 갈렸는지 확인 (읽기 전용)
```
kiwoomcli overseas accounts balance --profile quant_k2 --format json
cd ~/stock_quant && PY=~/.local/share/uv/tools/kwcli/bin/python
$PY -m qt.run --config ~/stock_quant/qt_config_k2.json --strategy qqqm --inspect
```
잔고가 quant_bin 계좌와 다르게(새 계좌 잔고로) 나와야 합니다.

## 3. 전략 켜기
qt_config_k2.json 에는 qld, tqqq 두 전략만 있습니다(처음엔 꺼짐, 매도 꺼짐, 보유 0주로 시작). 확인 후 `"enabled": true`, 매도까지 하려면 `"sell_enabled": true`.
새 계좌에 이미 보유 주식이 있으면 그 전략의 `initial_position` 을 실제 보유수량/평균단가로 맞추세요.
```
$PY -m qt.run --config ~/stock_quant/qt_config_k2.json --strategy qld --trend   # 추세/RSI (읽기 전용)
$PY -m qt.run --config ~/stock_quant/qt_config_k2.json --strategy qld            # DRY-RUN
$PY -m qt.run --config ~/stock_quant/qt_config_k2.json --strategy tqqq --at 15:35 # A 시간대 미리보기
$PY -m unittest qt.tests.test_k2                                                  # 분리 검증 테스트
```
## 4. 실주문 / 자동 실행
```
echo I_ACCEPT_REAL_ORDERS_UNTIL_$(TZ=America/New_York date -v+7d +%Y%m%d) > ~/stock_quant/qt_arm_k2.txt
bash ~/stock_quant/qt/setup_launchd_k2.sh      # 해제: bash ~/stock_quant/qt/stop_launchd_k2.sh
```
긴급 정지(새 계좌만): `touch ~/stock_quant/STOP_k2` / 두 계좌 모두: `touch ~/stock_quant/STOP ~/stock_quant/STOP_k2`

## 아직 quant_bin 전용인 것
report.py, weekly_report.py, mail_report.py, schd_morning.py, set_*/enable_* 스크립트는 기본값이 qt_config.json 입니다.
새 계좌용 리포트·메일이 필요하면 따로 추가해야 합니다.
