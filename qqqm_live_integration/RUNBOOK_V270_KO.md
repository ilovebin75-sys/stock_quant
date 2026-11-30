# QQQM V270 실전 실행기 런북

## 이번에 추가된 것
- `runner_v270.py` : 계획 → 저널 예약 → 원자적 claim → 1회 전송 → ACK 분류 → 체결 대사
- `kiwoom_io_v270.py` : 키움 조회(기존에 검증된 kiwoomcli 명령만) + CLI
- `test_runner_v270.py` : 가짜 브로커 19개 테스트 (전부 통과)
- `runner_config_v270.template.json` : 설정 템플릿

기본은 **DRY-RUN**. 실주문은 `--live` + `QQQM_LIVE_ARM=I_ACCEPT_REAL_ORDERS_<오늘 NY 날짜>` + `order_spec.verified=true` 가 모두 있어야만 나갑니다.

## 이 샌드박스에서 검증하지 못한 것 (실전 전 반드시 직접 확인)
1. **키움 주문 API 명세** — `ust20000`, `/api/us/ordr`, `trde_tp` 코드는 v248 테스트 코드의 예시값일 뿐 확인된 값이 아닙니다. LIMIT 코드는 비워 뒀습니다. 이 둘이 채워지고 `verified:true` 가 되기 전엔 전송이 거부됩니다.
2. **주문 응답(ACK) 스키마** — `return_code` + `ord_no` 가정. 다르면 UNKNOWN 으로 멈추고 재전송하지 않습니다.
3. **잔고 평균단가 필드명** — `--inspect` 로 확인 후 `avg_cost_field` 설정(선택, 장부 평균과 1% 초과 차이면 차단).
4. 실계좌·`kiwoom` 패키지·`exchange_calendars` 가 없어 실제 연동 실행은 못 했습니다.

## 순서
1. `pip install exchange_calendars`
2. 템플릿을 `~/stock_quant/runner_config_v270.json` 으로 복사, `first_live_date`(사이클 1일차 거래일) 입력
3. `python3 kiwoom_io_v270.py --config ... --inspect`
4. `--dry-run` (기본)으로 15:30~15:50 NY 사이에 돌려 **출력된 request body 를 키움 명세와 대조**
5. 일치하면 `order_spec.verified=true`, 첫날은 1주만 실주문으로 확인
6. 스케줄: 장중 5분 간격 실행(멱등). 같은 날 A/B 는 각 1회만 예약됩니다.

## 알아두실 점
- 기존 `qqqm.py --live-check` 는 "저널 0건·QQQM 주문 1건" 상태 전용이라 **첫 실주문 이후엔 영구 차단**됩니다. V270 은 그 대신 정상상태 점검(장부↔브로커 수량, 미체결 수, 현금, 호가 날짜)을 씁니다.
- 매도는 **신호만** 안내하고 전송하지 않습니다(주문유형/가격 정책이 소스에 정의돼 있지 않음). 보유 2주 이상일 때 `strategy_rules_v150.decide()` 로 판단 후 수동 집행.
- 앱에서 수동 매매하면 장부와 수량이 어긋나 자동으로 멈춥니다.
- `quant_common_v55/strategies/qqqm.py` 와 `strategy_rules_v150.py` 의 매도 규칙이 서로 다릅니다(1주 보유 시 전자는 1주 매도, 후자는 0주). V270 은 v150 기준입니다.
- 사이클은 40거래일마다 **자동으로 새로 시작**합니다(1~40일 → 다시 1일). 일차는 `first_live_date` 이후 거래일 수로 계산하며, 보유 수량·평균단가는 새 사이클로 그대로 이어집니다(초기화하지 않음).

## 오늘(2026-11-11) 시작 절차
설정 파일 `runner_config_v270.json` 에 `first_live_date: 2026-11-11` 이 이미 들어 있습니다(오늘 = 사이클 1일차).
1. 파일들을 `~/stock_quant/qqqm_live_integration/` 에 덮어쓰기, `runner_config_v270.json` 은 `~/stock_quant/` 에 복사
2. `.venv/bin/python3 qqqm_live_integration/qqqm.py --inspect-balance`  (연결 확인)
3. `.venv/bin/python3 qqqm_live_integration/qqqm.py --trade`  (DRY-RUN, request body 확인·키움 명세 대조)
4. 명세 일치 시 설정의 LIMIT `trde_tp` 를 채우고 `verified: true`
5. 오늘 실주문 허용(하루짜리 토큰): `echo I_ACCEPT_REAL_ORDERS_$(TZ=America/New_York date +%Y%m%d) > ~/stock_quant/qqqm_arm.txt`
6. `.venv/bin/python3 qqqm_live_integration/qqqm.py --trade-live`  (또는 `com.qqqm.runner.plist.template` 을 LaunchAgent 로 등록, 5분 간격)
- 시간은 NY 기준이라 서울에서는 B 가 23:45 KST~, A 가 05:30~05:50 KST(익일) 입니다. A 창(15:30~15:50 NY)을 놓치면 오늘 A 는 나가지 않습니다.
- 토큰이 날짜 종속이라 매 거래일 5번을 다시 해야 합니다(의도된 안전장치).
