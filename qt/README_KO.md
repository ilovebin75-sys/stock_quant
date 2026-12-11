# QT: 전략(티커.py) + 공통 모듈 구조

```
qt/
  core/        종목과 무관한 공통 모듈 (전략 개발 시 건드리지 않음)
    safety.py    안전검사: 허용 토큰, 킬스위치, 장부↔브로커 대조, 금액 한도, 현금, 시세 날짜
    journal.py   주문 의도 저널 (하루·슬롯당 1회 예약, 원자적 claim, 재전송 금지)
    transport.py 주문 전송 (kiwoomcli 호출, ACK 분류, 불명확 시 UNKNOWN)
    broker.py    키움 읽기전용 조회 + 미국장 달력
    engine.py    사전점검 → 전략 계획 → 안전검사 → 예약 → 1회 전송 → 대사
  strategies/
    base.py      전략 기반 클래스
    qqqm.py      QQQM 전략 (순수 규칙만)
  run.py         실행기
```

## 새 종목 추가 (전략만 결정하면 됩니다)
1. `qt/strategies/qqqm.py` 를 `qt/strategies/<티커소문자>.py` 로 복사
2. `plan_orders(ctx)` 에서 주문 계획(`OrderPlan(슬롯, 'BUY', 수량, 'LIMIT'|'LOC', 가격)`)을 반환,
   `sell_signals(ctx)` 에서 매도 신호를 반환. `ctx` 에는 시각, 사이클 일차, 보유 수량, 평균단가, 호가가 들어 있음
3. `qt_config.json` 의 `strategies` 에 항목 추가 (symbol, exchange, first_live_date, max_order_notional_usd, initial_position, params)
4. `python -m qt.run --strategy <id>` 로 DRY-RUN 확인 후 `--live`

## 공통 모듈이 보장하는 것
- 전략이 아무리 이상한 계획을 내도 금액 한도/현금/호가 대비 가격/중복/미해결 주문 검사를 통과해야 전송됨
- 같은 종목을 두 전략이 동시에 쓰는 설정은 거부됨
- 계좌 현금은 모든 전략의 열린 매수 주문을 합산해서 계산
- 매도는 현재 신호만 출력 (전송은 매도 주문 정책이 정해진 뒤 공통 모듈에 추가)

## 실행
```
cd ~/stock_quant
PY=~/.local/share/uv/tools/kwcli/bin/python
$PY -m qt.run --strategy qqqm --inspect     # 잔고 행 확인
$PY -m qt.run --strategy qqqm               # DRY-RUN (기본)
$PY -m qt.run --strategy all --live         # 실주문 (허용 토큰 필요)
```
허용 토큰: `echo I_ACCEPT_REAL_ORDERS_UNTIL_$(TZ=America/New_York date -v+7d +%Y%m%d) > ~/stock_quant/qqqm_arm.txt` (오늘~최대 31일)
긴급 정지: `touch ~/stock_quant/STOP` / 해제: `rm ~/stock_quant/STOP`
테스트: `$PY -m unittest qt.tests.test_core`

## 사이클 1일차
- 1일차 = **처음 자동매수(매수 주문)가 브로커로 전송된 거래일**. 설정에 날짜를 적지 않습니다.
- 전송 이력이 없으면 오늘이 1일차로 계산되고, 첫 주문이 나가는 순간 그날로 고정됩니다. 거절(REJECTED)된 주문은 매수로 치지 않습니다.
- 40거래일 후 자동으로 새 사이클이 시작됩니다. 날짜를 고정하고 싶으면 설정에 `"cycle_start_date": "YYYY-MM-DD"` 를 넣으세요(기존 `first_live_date` 는 무시됨).

## 계좌에 QQQM 이 0주일 때
- 장부와 브로커 수량이 같은 0주면 A(LOC 1주)만 계획됩니다 (B 는 평균단가가 없어 보유 1주 이상일 때만).
- 키움 앱 등에서 수동으로 팔아 브로커 0주 / 장부 1주 이상이 되면: 키움 주문내역에 장부 밖 매도 체결이 장부 수량 이상 확인되고 열린 주문이 없을 때만 장부를 0주로 재설정하고(저널 rebases 기록, 실행 결과 notes 에 표시) A 를 진행합니다. 근거가 없으면 BLOCKED.
- 수동 매도 시 접수돼 있던 주문(B/A)은 프로그램이 취소하지 않으므로 앱에서 직접 취소해야 합니다.

## 일일 확인
`cd ~/stock_quant && ~/.local/share/uv/tools/kwcli/bin/python -m qt.report` (읽기 전용, 주문 없음)
- 현재 보유(키움/장부), 최근 7일 주문의 결과(체결/미체결/거절), 최근 자동실행 상태를 보여 줍니다. `--days 14` 로 기간 변경.

## 일일 리포트 메일 (매일 07:00)
1. 네이버: 메일 환경설정 > POP3/IMAP 설정에서 IMAP/SMTP 사용 켜기, 2단계 인증 켜기 후 애플리케이션 비밀번호(16자리) 만들기
2. `bash ~/stock_quant/qt/setup_mail.sh` (비밀번호는 화면에 보이지 않게 입력, 테스트 메일 발송 후 07:00 자동 발송 등록)
3. 해제: `bash ~/stock_quant/qt/stop_mail.sh` / 즉시 발송: `cd ~/stock_quant && python -m qt.mail_report`
- 비밀번호는 `~/stock_quant/qt_mail.json`(권한 600)에만 저장됩니다. 메일 발송은 주문과 무관한 별도 프로세스입니다.

## 키움 잔고 수량 기준
- 키움 잔고 행의 `qty` 는 전일 결제 기준 수량(당일 체결 미반영)이고, `poss_qty` 가 당일 체결을 포함한 현재 보유수량입니다. 프로그램은 `poss_qty` 를 보유수량으로 쓰고 `sell_alowq`(매도가능)와 같아야 하며, 평가금액이 `보유수량 x 현재가` 와 맞는지도 확인합니다(어긋나면 멈춤).
- 장부 수량과 다르면 BROKER_LEDGER_QTY_MISMATCH 로 멈춥니다.

## 매도 (S 슬롯, QQQM)
- 매일 장 시작(09:30 NY) 직후 첫 실행에서 **평균단가 x 1.25 지정가 매도 1건**을 냅니다(하루 1건, 한 사이클(40회)에 익절 1회만, 장 마감 5분 전부터 신규 제출 없음).
- 수량 = min(보유, 내림(보유 x 20%)). 비율은 설정 `tp_sell_fraction`(기본 0.20). **내림한 수량이 1주 미만이면(보유 5주 미만) 익절 주문을 내지 않습니다**(예: 5~9주 보유 -> 1주, 10주 -> 2주). 추세(EMA) 계산은 쓰지 않습니다.
- 사이클 40일차 매도는 없습니다(홀딩). 40회 다음 거래일이 새 사이클 1회차이고 그때 익절 기회가 다시 생깁니다.
- **기본은 꺼짐**: 설정의 `sell_enabled`(전략)와 `sell_cli_verified`(global)가 둘 다 true 여야 실주문이 나갑니다. dry-run(`python -m qt.run --strategy qqqm`)은 설정과 무관하게 S 주문의 요청 내용과 키움 미리보기(cli_preview)를 보여 줍니다.

## QLD 전략 (`qt/strategies/qld.py`, 설정 `strategies.qld`) — 현재 규칙
- 사이클 **20회차**(설정 `cycle_len`으로 변경 가능). 1회차 = 첫 자동매수가 전송된 거래일, 20회차 다음 거래일 = 새 1회차(RSI 조건 없음).
- **맨 처음 1회차만** 전일 완결 종가 기준 MACD(12,26,9)가 시그널보다 위(골든크로스 이후)이고 RSI(14)가 50~55일 때 A(LOC) 매수로 시작. 신호: QLD_FIRST_ENTRY_OK / WAIT_RSI / WAIT_MACD / DATA_UNAVAILABLE. 조건 불충족 날은 주문 없음·회차 미증가
- 수량 고정: 1회차 A 만 = 15:30~15:50 NY LOC @ 매도1호가×1.10, **5주** / 2회차~: A(5주) + B(09:45 이후 지정가 @ 평균단가−$1, **5주**) → 하루 최대 2건 (예전 예산/환율 기반 수량 계산은 쓰지 않음)
- 익절 S: 09:30 이후 지정가 @ 평균단가×1.30, **보유의 20%(내림), 보유 5주 미만이면 매도 없음**. 한 사이클(20회) 안에 **1회만**. 체결돼도 회차는 초기화하지 않고 사이클 끝까지 계속(체결된 날은 이후 매수 없음, 다음 거래일부터 계속 매수). 20회차 매도는 없음(홀딩)
- 보유분/평균단가는 사이클이 바뀌어도 계속 유지
- 기본 `enabled: false`, `sell_enabled: false`. 확인 순서:
  `$PY -m qt.run --strategy qld --inspect` → `$PY -m qt.run --strategy qld --trend`(rsi14 확인) → `$PY -m qt.run --strategy qld`(DRY-RUN) → `enabled: true`
- 테스트: `$PY -m unittest qt.tests.test_core qt.tests.test_qld`

## 백테스트 (일봉 근사)
- 데이터: `kiwoomcli overseas candles stock-daily --exchange NASDAQ --code QQQM --adjusted raw --fx-applied no --pages 0 --format json > qqqm_daily.json`
- 실행: `python -m qt.backtest --data qqqm_daily.json [--strategy qqqm|qld|tqqq --config ~/stock_quant/qt_config.json --a-qty N --b-qty N --cap 달러 --total-cap-krw 100000000 --haircut 0.01 --fee 0.0025 --start YYYYMMDD]` (qld/tqqq 는 시드 0주에서 시작해 첫 진입 조건(QLD MACD+RSI 50~55, TQQQ MACD+RSI 50~60)부터 모사, 40회 만료 후 조건은 이 백테스트에 반영되어 있지 않음, 사이클 길이·익절 후 회차 초기화(TQQQ)·총 매입금액 한도 반영)
- 실제 전략 클래스의 주문 계획을 그대로 사용. 가정: 지정가는 고가/저가 도달 시 체결(낙관적, haircut 으로 보수화), A 는 종가 체결, 현금 충분, 수수료/세금/배당 미반영.
- 전략 파라미터 `a_qty`, `b_qty` (기본 1, 1~10 정수)로 A/B 주문 수량을 바꿀 수 있습니다. 주문당 한도(`max_order_notional_usd`)는 가격 x 수량 기준이라 수량을 늘리면 함께 늘려야 합니다.

## 주문이 나가지 못했을 때 (아침 메일 안내)
- 안전검사(주문당 한도, 주문가능 현금, 호가 대비 가격 등)로 주문이 건너뛰어지면 저널에 기록되고, 아침 7시 메일/`qt.report` 에 "[⚠ 주문이 나가지 못한 건]" 으로 사유와 함께 나옵니다(최근 3일, 같은 날 나중에 주문이 나갔으면 제외). 메일 제목에도 ⚠ 가 붙습니다.
- 한도 부족이면 `bash ~/stock_quant/qt/set_cap.sh 800` 처럼 한도를 바꿉니다(전략 id 기본 qqqm, 1~50000달러). 다음 자동 실행부터 적용됩니다.

## TQQQ 전략 (`qt/strategies/tqqq.py`, 기본 꺼짐 — 실주문 불가, dry-run 만)
- 사이클 40회차, 1회차 = 첫 자동매수가 전송된 거래일. **맨 처음 1회차**는 직전 종가 기준 **MACD(12,26,9)가 시그널 선 위(골든크로스 이후) 이고 RSI(14)가 50~60**일 때 시작(조건 불충족 날은 주문 없음, 회차도 세지 않음).
- **40회 만료 후 새 사이클**(2026-11-19 추가, 설정 `params.rollover_gate`, 기본 켜짐): 상승추세(EMA20 > EMA60)면 조건 없이 시작, 하락추세면 MACD 골든크로스 이후 + RSI 50~60 이 될 때까지 신규 매수(A)를 보류(보유분의 익절 주문은 그대로 걸림). 조건이 충족돼 A가 전송된 날이 새 1회차입니다. 아침 리포트 신호: `TQQQ_NEW_CYCLE_UPTREND_OK / _OK / _WAIT_RSI / _WAIT_MACD / _DATA_UNAVAILABLE`. 설정 `rsi_max` 는 "60"으로 바꿔야 첫 진입 범위가 50~60이 됩니다(코드 기본값 60, 이전 설정값 55가 남아 있으면 55).
- 1회차: A(LOC)만, 15:30 NY 이후 현재가(매도1호가) x 1.15, 8주. 2회차~: A(LOC 8주, 현재가 x 1.15) + B(지정가 8주, 평균단가 - $1, 09:45 NY 이후). 하루 매수 최대 2건. 40회차도 같은 주문(A, B, 매도)을 내고 다음 거래일이 새 1회차.
- 익절(S): 매일 장 시작(09:30 NY) 직후 평균단가 x 1.12 지정가 전량 매도 1건. 익절이 체결된 날은 이후 매수 없음, 다음 거래일이 새 1회차(조건 없음). 40회차 매도는 없음.
- 총 매입금액 한도: 설정 `max_total_invested_krw`(기본 1억 원). 키움 잔고의 매입금액(원, 현재 환율 환산) + 접수된 매수 + 이 주문이 한도를 넘으면 그 주문을 내지 않고 아침 메일에 알립니다. 평가금액은 한도와 무관합니다.
- 실주문은 `enabled: true` 로 바꿔야만 가능합니다(요청 시 안내). 확인: `python -m qt.run --strategy tqqq` (dry-run, 주문 안 나감). A 시간대(15:30~15:50 NY) 밖에서 계획을 미리 보려면 `--at 15:35` (뉴욕 오늘 그 시각인 것처럼 계산, dry-run 전용, `--live` 와 함께 쓰면 거부). 뉴욕 오늘이 거래일이고 키움 시세 날짜가 오늘이어야 합니다(장이 열린 뒤).

## 메일/리포트 표시
- `[회차] 사이클 N · M회차 (M/40) - 날짜 거래일 기준`, 주문 표의 `회차` 열, `[평가]`(매입금액/평가금액/평가손익, 달러와 원화), `[매입한도]`(총 매입금액 한도 사용률)가 종목별로 나옵니다.
- `[평가]` 줄에는 `평가-매입`(평가금액에서 매입금액을 뺀 값)과 `평가손익(키움 기준, 비용 반영)`이 함께 나옵니다. `[익절]` 줄은 현재 익절 상태를 알려 줍니다(예: `보유 3주 - 5주 미만이라 익절 주문 없음`, `이번 사이클 익절 완료`, `평균단가 x 1.25 = $350.00 지정가 2주(보유의 20%) 주문`, `설정에서 매도가 꺼져 있어 …`).

## 전략 규칙 변경 (2026-11-14)
- **QQQM**: 사이클 40거래일(첫 자동매수일 = 1회차), 40회차 다음 거래일이 새 1회차(보유/평균단가 유지). **익절이 체결돼도 회차는 초기화하지 않고 40회차까지 계속**. **익절은 한 사이클(40회) 안에 1회만**(부분체결도 1회로 침, 체결되면 그 사이클의 남은 날은 매도를 걸지 않음, 새 사이클에는 기회가 다시 생김). **1회차는 A만**, B(지정가 1주, 평균단가 − $1)는 2회차부터. **익절이 체결된 날은 이후 매수(A/B)를 내지 않음**(다음 거래일부터 같은 사이클에서 계속 매수, QLD/TQQQ 와 동일).
- **익절 매도 수량 (QQQM, QLD)**: 보유수량의 **20%**(내림). **보유 5주 미만이면 익절 매도를 내지 않음**(최소 1주 규칙 없음). 설정 키는 `tp_sell_fraction`(기본 0.20)이며 예전 `tp_fraction` 설정은 무시됩니다. QQQM 은 EMA 추세 계산을 더 이상 쓰지 않습니다.
- **QLD**: A(LOC, 현재가 x 1.10)와 B(지정가, 평균단가 − $1)를 **각각 5주 고정**(`a_qty`, `b_qty` 기본 5, 예전 예산/환율 기반 수량 계산은 쓰지 않음). QQQM 과 같은 사이클 규칙(익절해도 회차 유지, 사이클당 익절 1회). 익절이 체결된 날은 이후 매수를 내지 않음(다음 거래일부터 같은 사이클에서 계속 매수).
- **QLD 사이클 20회**: 사이클 길이를 40회에서 20회로 변경. 사이클 길이는 설정 `cycle_len`(2~250 정수)으로 바꿀 수 있고, 설정에 없으면 전략 기본값(QQQM/TQQQ 40, QLD 20)을 씁니다.
- **TQQQ**: 변경 없음(익절 전량 매도 후 다음 거래일 새 1회차, 사이클 40회).

## 주문당 한도 (`max_order_notional_usd`)
- **주문 1건**의 `가격 x 수량`을 비교합니다. A(예: 8주)와 B(예: 8주)는 각각 따로 검사하고 합산하지 않습니다. A 는 LOC 한도가격(현재가 x 배율) x 수량, B 는 지정가 x 수량이에요.
- 하루 합계, 총 보유 한도는 별개 장치입니다: 계좌 현금(전략 공통), TQQQ 의 총 매입금액 한도(`max_total_invested_krw`).

## TSLL 전략 (`qt/strategies/tsll.py`, 설정 `strategies.tsll`)
- QLD 규칙에서 출발한 **TSLL 전용 독립 파일**입니다(QLD 코드를 빌려 쓰지 않아, 이후 TSLL 만의 변경이 QLD 에 영향을 주지 않음).
- **회차는 A 또는 B 가 체결된 거래일만 셉니다**(둘 다 체결 못 한 날은 회차 증가 없음, 엔진의 거래일 수 대신 저널로 직접 계산). 사이클 20회차를 채운 다음 날이 새 1회차이고 익절 기회도 새로 생깁니다.
- **첫 진입**(이번 구간에 프로그램으로 체결된 매수가 없을 때, 앱에서 산 편입 보유분은 무관)과 손절 후 재시작은 전일 MACD(12,26,9) > 시그널 이고 RSI(14) 50~55 일 때만 A 를 냅니다. 그 밖의 **모든 매수(A, B)는 전일 MACD > 시그널 일 때만** 냅니다(단 20회 만료 후 새 사이클 1회차 A 는 QLD 처럼 MACD 조건 없음)(RSI 조건 없음, MACD 데이터가 없으면 보류, 익절·손절 매도는 조건 없음). 신호: TSLL_BUY_WAIT_MACD / TSLL_FIRST_ENTRY_OK / WAIT_RSI / WAIT_MACD / DATA_UNAVAILABLE.
- **B 매수 200일선 필터**(2026-11-19): B 는 전일 종가가 200일 단순이동평균 **위**일 때만 냅니다. 200일선 아래이거나 200일 데이터가 없으면 A 만 냅니다(신호 TSLL_B_BELOW_MA200 / TSLL_B_MA200_DATA_UNAVAILABLE). 설정 `params.b_ma_filter`(기본 true, false 면 끔). TSLL 은 일봉을 10페이지 받아 200개 이상 확보합니다(`trend_pages`).
- **손절(슬롯 L)**: 15:30~15:50 NY 에 현재가가 평균단가 x 0.75 이하(-25%)이면 보유 전량을 즉시체결용 지정가(매수호가 x 0.97)로 매도합니다. 손절 주문이 나가는 날은 A/B/익절 없음. 체결되면 그 날로 회차를 0 으로 되돌리고, 다음 거래일부터 첫 진입 조건(MACD > 시그널 이고 RSI 50~55)을 다시 본 뒤 A 또는 B 가 체결돼야 1회차가 시작됩니다(익절 횟수도 새로 셈). 설정: `params.stop_loss_enabled`(기본 false = 손절 없음, 2026-11-19 변경; true 로 켜면 -25% 손절), `stop_loss_multiplier`(0.75), `stop_limit_multiplier`(0.97). 손절 주문도 `sell_enabled` 가 켜져 있어야 나갑니다.
- 한계: 09:45 B 지정가는 손절 판단(15:30 이후)보다 먼저 나가므로 급락일에 B 가 체결될 수 있고, 그 수량도 같은 날 손절 전량에 포함됩니다.
- 사이클 20회차, 맨 처음 진입은 전일 MACD > 시그널 + RSI(14) 50~55(손절 후 재시작도 동일), 그 밖의 매수는 MACD > 시그널, 1회차 A 만(LOC, 현재가 x 1.10, **5주**), 2회차부터 A + B(지정가 **5주**, 평균단가 − $1), 익절 평균단가 x 1.30 에 보유의 20%(5주 이상), 사이클당 1회, 익절 체결일 이후 매수 없음.
- **총 매입금액 한도 1억 원**(`max_total_invested_krw`): TSLL 종목의 키움 매입금액(원) + 접수된 매수 + 이번 주문이 1억 원을 넘으면 그 매수는 나가지 않고 아침 메일에 알립니다. 평가금액·매도는 무관. 보유 0주일 때의 계산용 환율 기본값은 `params.fx_krw_per_usd`(1400).
- A/B 수량은 각각 5주(설정 `a_qty`, `b_qty`), 주문당 한도 $850.
- 기본 `enabled: false`, `sell_enabled: false`. 확인: `python -m qt.run --strategy tsll --at 15:35`(dry-run, 장이 열린 날).

## 폰 알림 (텔레그램)
- `bash ~/stock_quant/qt/setup_telegram.sh` : 봇 토큰 입력 → chat_id 자동 탐지 → 테스트. 설정은 `~/stock_quant/qt_telegram.json`(권한 600).
- 설정 후 매일 07:00 메일 발송 때 같은 본문이 텔레그램으로도 갑니다(메일과 텔레그램은 서로 독립, 한쪽이 실패해도 다른 쪽은 발송, 매매와 무관).
- 해제: `rm ~/stock_quant/qt_telegram.json`

## SCHD 전략 (qt/strategies/schd.py) — MACD 골든/데드크로스 회차 매수, 매도 없음
- 골든크로스 = 종가 기준 MACD(12,26) > 시그널(9), 데드크로스 = MACD <= 시그널. 하루 1회, 전날 종가 신호 -> 다음날 시초가 매수 (슬롯 `O`)
- 시작 회차 0. history_start 이후 데드크로스 상태에서 처음 골든크로스가 난 날 종가에 1회차 (`start_on: "golden_cross"`)
- 크로스가 바뀐 날 종가 = 새 1회차(이전 회차는 이어지지 않음), 같은 구간 유지 = +1회차 -> 다음날 그 회차 수량 매수
- 체결되면 회차 확정, 체결 안 되면(미전송/스킵/미체결) 회차 -1. 0주 회차는 주문이 없어 차감 없음
- 수량: 골든크로스 `golden_qty` [8,4,2,1,1,1,1,1] 이후 9회차~ 0주(`golden_tail_qty` 0) / 데드크로스 `dead_qty` [1,2,4,8] 이후 5회차~ 0주(`dead_tail_qty`)
- 0선 필터(데드크로스 구간만): 종가일에 일봉 MACD < 0 또는 주봉 MACD < 0 이면 다음날 회차 수량 + 1주 (`dead_zero_filter`: daily_or_weekly|daily|weekly|off, `dead_zero_mode`: add=회차 수량+1주(기본) / floor=최소 1주 보장 / replace=무조건 1주)
- 시초가 = 09:30~09:45 NY 첫 실행에서 지정가 @ 매도1호가 x 1.03 (즉시 체결되는 지정가). 5분 실행기와 그대로 동작
- 회차는 저장하지 않고 매번 일봉 + 저널(실제 체결)로 다시 계산 -> 재시작/누락에도 같은 결과
- 공통 모듈 변경(하위 호환): `compute_trend` 결과에 `closes`(완결 봉 시계열) 추가, `Ctx.history_rows`(전략 저널 행) 추가
- 확인: `$PY -m qt.run --strategy schd --at 09:31` (dry-run), `$PY -m qt.run --strategy schd --trend`
- 백테스트: `$PY -m qt.backtest_schd --data schd_daily.json` (SCHD 2024-10 3:1 분할 -> raw 일봉이 그 이전까지 가면 CSV 수정주가 사용)
- 테스트: `$PY -m unittest qt.tests.test_schd`
- 회차 상태(읽기 전용, 주말에도 가능): `$PY -m qt.schd_status` / 모의: `$PY -m qt.schd_status --from 20260101 --assume-filled --log 30`
- 아침 리포트(NQ30 morning_report 와 같은 구조): `$PY -m qt.schd_morning` (화면만) / `--send --force` (테스트 발송)
  - 내용: 기준 종가일 → 실행 모드 → 신호(MACD/시그널/0선/회차) → 오늘 밤 매수 예정 → 필요 금액(주문가능 USD 비교) → 매도 예정(없음) → 보유 현황(다음 회차 수량) → 최근 주문 → 허용 토큰
  - 자동 발송 등록: `bash ~/stock_quant/qt/setup_schd_morning.sh` (한국시간 화~토 07:15, 실주문 상태일 때만 발송) / 해제: `bash ~/stock_quant/qt/stop_schd_morning.sh`
  - 07:00 공통 일일 리포트(qt.mail_report)에도 schd 가 켜지면 포함되며, [회차] 줄은 MACD 회차로 표시
- 수동 매도 자동 반영(`auto_rebase_manual_sell: true`, SCHD 만 켜짐): 키움 앱에서 직접 팔면 다음 자동 실행 때 주문내역에서
  '프로그램이 내지 않은 매도 체결'을 확인하고 장부를 키움 수량/평단으로 맞춘 뒤 자동매수를 계속한다 (NQ30 과 같은 동작).
  매도 주문이 아직 체결 대기 중이면 체결/취소될 때까지 SCHD 만 잠시 멈춤. 직접 '매수'한 경우는 여전히 차단(확인 필요).
  회차(MACD)는 매도와 무관하게 그대로 이어진다.

## 일목균형표 + MACD 전략 (`qt/strategies/ichimacd.py`)
- 일목균형표 = 추세 필터, MACD = 타이밍. 완결 일봉 종가로 판단 → 다음 거래일 09:30~09:45 NY 지정가(즉시 체결가) 주문.
- 매수(슬롯 O, 보유 0주): `entry_require` 전부 충족 (기본: MACD>시그널, 종가>구름 상단, 전환선>=기준선, 후행스팬>26봉 전 종가). 수량 = floor(budget_usd / (매도1호가 x 1.03)), max_qty 상한.
- 전량 매도(슬롯 X): `exit_any` 중 하나 (기본: 종가<구름 하단). 매도가 = 매수1호가 x 0.97.
- 절반 매도(슬롯 H, 선택): `half_on` (예: macd_dead) 첫 발생 시 보유의 절반, 진입 1회당 1번.
- 설정 예시: `~/stock_quant/ichimacd_config_snippet.json` (enabled=false, sell_enabled=false 로 시작)
- 백테스트: `$PY -m qt.backtest_ichimacd --data data/QQQ.csv [--cash-yield 0.04]`
- 테스트: `$PY -m unittest qt.tests.test_ichimacd`
- 공통 변경: `core/indicators.compute_trend` 결과에 `hlc`(날짜, 고가, 저가, 종가) 추가 (기존 키는 그대로).
- 다른 증권사에서 주식을 옮겨 온 경우(입고): `qt_config.json` 해당 전략에
  `"transfer_in": [{"id": "날짜_설명", "shares": 입고수량}]` 추가 → 다음 자동 실행 때 (전날 주문 정리 후)
  키움 수량 = 장부 + 입고 수량이면 장부를 키움 수량/평단으로 맞추고 계속 진행 (id 별로 한 번만 반영).
  수량이 다르면 TRANSFER_IN_QTY_MISMATCH 로 그 전략만 멈춤. 입고가 아직 안 들어왔으면 그대로 대기.

## 참고용 백테스트: 나스닥100 레버리지 비교 (`qt/backtest_trend.py`, 주문 없음, 실매매 미적용)
- 비교: QQQ/QLD/TQQQ 보유, 200일선 추세필터(QLD/TQQQ), 변동성 타기팅(QQQM<->QLD, 최대 2배)
- 실행: `cd ~/stock_quant && python3 -m qt.backtest_trend [--lag 1] [--fee 0.0025]` → 결과 `trend_results/` (summary.csv, annual.csv, grid.csv, report.json, equity.png)
- 데이터: `qld_daily.csv`(2010~)로 QQQ/TQQQ 합성, `data/QQQ.csv`로 검증. 세금·환율 미반영, 2000/2008 하락장 미포함
- 2026-11-18 결과(다음날 종가 체결, 비용 0.25%): QQQ 보유 18.5%/MDD -35.0%, TQQQ 보유 37.9%/-81.6%,
  200일선±3% TQQQ 25.8%/-62.4%, 변동성 타기팅 25% 최대2배 21.4%/-34.6% (샤프 0.81 vs QQQ 0.85)
- 결론: 기존 qqqm/qld 전략은 그대로 유지, 이 결과는 참고용. 장중 단타 전략은 수수료(키움 0.25%) 문제로 쓰지 않기로 함

## NVDL 전략 (strategies/nvdl.py, 2026-11-19)
- **QLD 와 완전히 같은 규칙**: 사이클 20회차, A·B 각 5주, 맨 처음 첫 매수만 전일 MACD>시그널 + RSI 50~55(그 뒤 매수는 조건 없음, 새 사이클 1회차도 조건 없음), 익절 평단x1.30 에 보유의 20%(5주 이상, 사이클당 1회), 손절·200일선 필터·총 매입금액 한도 없음(설정에 `max_total_invested_krw` 를 넣으면 적용).
- 파일은 QLD 와 독립(qld.py 복사). 기본 `enabled: false`, `sell_enabled: false`. 확인: `python -m qt.run --strategy nvdl --at 15:35`(dry-run).
- 이전 시도(TSLL 규칙 + 손절)는 `strategies/nvdl.py.bak_20261119_tsllrules` 에 백업.
- 참고: 키움 원본 일봉은 액면분할이 반영되지 않아(NVDL 은 2026-06-26 3:1) 분할 직후에는 MACD/RSI 가 왜곡될 수 있습니다.

## GGLL 전략 (strategies/ggll.py, 2026-11-19)
- NVDL(=QLD 규칙)과 같고 **A·B 주문만 각 1주**: 사이클 20회차, 맨 처음 첫 매수만 전일 MACD>시그널 + RSI 50~55(그 뒤·새 사이클 1회차는 조건 없음), 익절 평단x1.30 에 보유의 20%(내림 5주 이상 보유여야 1주 이상, 사이클당 1회), 손절·200일선 필터 없음, 총 매입금액 한도 1억 원.
- 파일은 NVDL·QLD 와 독립. 기본 `enabled: false`, `sell_enabled: false`. 확인: `python -m qt.run --strategy ggll --at 15:35`(dry-run). 거래소는 NASDAQ 로 설정(다르면 설정 `exchange` 수정).
- 보유 1주는 설정 `transfer_in` 으로 편입하고 `auto_rebase_manual_sell: true` 로 앱 매도가 자동 반영됩니다.


## MSFU 전략 (strategies/msfu.py, 2026-11-19)
- GGLL(=QLD 규칙)과 같고 **A·B 주문만 각 2주**: 사이클 20회차, 맨 처음 첫 매수만 전일 MACD>시그널 + RSI 50~55(그 뒤·새 사이클 1회차는 조건 없음), 익절 평단x1.30 에 보유의 20%(내림 5주 이상 보유여야 1주 이상, 사이클당 1회), 손절·200일선 필터 없음, 총 매입금액 한도 1억 원.
- 파일은 GGLL·NVDL·QLD 와 독립. 기본 `enabled: false`, `sell_enabled: false`. 확인: `python -m qt.run --strategy msfu --at 15:35`(dry-run). 거래소는 NASDAQ 로 설정(다르면 설정 `exchange` 수정).
- 보유 1주는 설정 `transfer_in` 으로 편입하고 `auto_rebase_manual_sell: true` 로 앱 매도가 자동 반영됩니다.

## METU 전략 (strategies/metu.py, 2026-11-19)
- TSLL 규칙과 동일(복제본, 파일은 독립): 사이클 20회차, 첫 매수·손절 후 재시작은 MACD>시그널 + RSI 50~55, 새 사이클 1회차 A는 조건 없음, 그 외 A는 MACD>시그널, B는 200일선 위에서만, 손절 기본 꺼짐(`stop_loss_enabled`), 익절 평단x1.30 에 보유의 20%, A·B 각 5주, 총 매입 한도 1억 원.
- 기본 `enabled: false`, `sell_enabled: false`. 확인: `python -m qt.run --strategy metu --at 15:35`(dry-run). 거래소는 NASDAQ 로 설정(다르면 `exchange` 수정).
- 보유 1주는 설정 `transfer_in` 으로 편입하고 `auto_rebase_manual_sell: true` 로 앱 매도가 자동 반영됩니다.

## SPCH 전략 (strategies/spch.py, 2026-11-19)
- NVDL(=QLD 규칙)과 같고 **A·B 주문만 각 8주**: 사이클 20회차, 맨 처음 첫 매수만 전일 MACD>시그널 + RSI 50~55(그 뒤·새 사이클 1회차는 조건 없음), 익절 평단x1.30 에 보유의 20%(내림 5주 이상 보유여야 1주 이상, 사이클당 1회), 손절·200일선 필터 없음, 총 매입금액 한도 1억 원.
- 파일은 다른 종목과 독립. 기본 `enabled: false`, `sell_enabled: false`. 확인: `python -m qt.run --strategy spch --at 15:35`(dry-run). 거래소는 AMEX(키움 조회로 확인).
- `auto_rebase_manual_sell: true` 로 앱 매도가 자동 반영됩니다. 이미 보유한 주식이 있으면 `transfer_in` 으로 편입.

## AMZU 전략 (strategies/amzu.py, 2026-11-19)
- NVDL(=QLD 규칙)과 같고 **A·B 주문만 각 2주**: 사이클 20회차, 맨 처음 첫 매수만 전일 MACD>시그널 + RSI 50~55(그 뒤·새 사이클 1회차는 조건 없음), 익절 평단x1.30 에 보유의 20%(내림 5주 이상 보유여야 1주 이상, 사이클당 1회), 손절·200일선 필터 없음, 총 매입금액 한도 1억 원.
- 파일은 다른 종목과 독립. 기본 `enabled: false`, `sell_enabled: false`. 확인: `python -m qt.run --strategy amzu --at 15:35`(dry-run). 거래소는 **임시로 NASDAQ**(SPCH 는 AMEX 였음 - 키움 조회로 확인 후 `exchange` 수정).
- `auto_rebase_manual_sell: true` 로 앱 매도가 자동 반영됩니다. 이미 보유한 주식이 있으면 `transfer_in` 으로 편입.

## SSO 전략 (strategies/sso.py, 2026-11-19)
- QLD 규칙과 동일(NVDL 복제본, 파일은 독립), **A·B 각 5주**: 사이클 20회차, 맨 처음 첫 매수만 전일 MACD>시그널 + RSI 50~55(그 뒤·새 사이클 1회차는 조건 없음), 익절 평단x1.30 에 보유의 20%(5주 이상 보유 시, 사이클당 1회), 손절·200일선 필터 없음, 총 매입금액 한도 1억 원.
- 기본 `enabled: false`, `sell_enabled: false`. 확인: `python -m qt.run --strategy sso --at 15:35`(dry-run). 거래소는 NYSE(키움 조회로 확인).
- `auto_rebase_manual_sell: true` 로 앱 매도가 자동 반영됩니다. 이미 보유한 주식이 있으면 `transfer_in` 으로 편입.

## PLTU 전략 (strategies/pltu.py, 2026-11-19)
- QLD 규칙과 동일(NVDL 복제본, 파일은 독립), **A·B 각 1주**: 사이클 20회차, 맨 처음 첫 매수만 전일 MACD>시그널 + RSI 50~55(그 뒤·새 사이클 1회차는 조건 없음), 익절 평단x1.30 에 보유의 20%(5주 이상 보유 시, 사이클당 1회), 손절·200일선 필터 없음, 총 매입금액 한도 1억 원.
- 기본 `enabled: false`, `sell_enabled: false`. 확인: `python -m qt.run --strategy pltu --at 15:35`(dry-run). 거래소는 NASDAQ 으로 설정(키움 조회로 확인 후 다르면 `exchange` 수정).
- `auto_rebase_manual_sell: true` 로 앱 매도가 자동 반영됩니다. 이미 보유한 주식이 있으면 `transfer_in` 으로 편입.

## SPXL 전략 (strategies/spxl.py, 2026-11-20)
- TQQQ 규칙과 동일(복제본, 파일은 독립), **첫 매수·A·B 각 2주**: 사이클 40회차, 맨 처음 첫 진입만 전일 MACD>시그널 + RSI 50~60, A = 15:30~15:50 NY LOC 매도1호가x1.15, B = 평단-$1 지정가(2회차~), 익절 = 평단x1.12 에 보유 전량(체결 다음 거래일이 새 1회차), 40회차 만료 후엔 상승추세(EMA20>60)면 조건 없이, 아니면 MACD+RSI 조건 대기. 손절 없음, 총 매입금액 한도 1억 원, 1건 주문 한도 $1,500.
- 기본 `enabled: false`, `sell_enabled: false`. 확인: `python -m qt.run --strategy spxl --at 15:35`(dry-run). 거래소는 **임시로 NYSE**(키움 조회로 확인 후 `exchange` 수정).
- `auto_rebase_manual_sell: true` 로 앱 매도가 자동 반영됩니다. 이미 보유한 주식이 있으면 `transfer_in` 으로 편입.

## TQQQ_PRO / SQQQ_PRO 전환 전략 (strategies/tqqq_pro.py, sqqq_pro.py, 2026-11-20)
- 신호: **항상 TQQQ** 기준. 종가 30분 전(15:30~15:50 NY) TQQQ 일봉 완결 봉 + 그 시각 현재가(호가 중간값)로 EMA10/EMA20 계산.
- EMA10 > EMA20 → `tqqq_pro` 가 TQQQ LOC 2주 매수, `sqqq_pro` 는 보유 SQQQ 전량 매도(X).
- EMA10 <= EMA20 → `sqqq_pro` 가 SQQQ LOC 2주 매수, `tqqq_pro` 는 보유 TQQQ 전량 매도(X).
- 신호가 유지되면 매일 2주씩 추가 매수. 신호 데이터가 없으면 주문 없음.
- 익절(S): 장중 5분마다 매도호가 >= 내 평균단가 x 1.12 이면 보유 전량 지정가 매도 (예약 매도를 걸지 않음 - 걸면 15:30 전환 매도가 막힘). 익절 체결일엔 이후 매수/전환 없음.
- "시장가" 매도는 전송 계층에 없어 bid x 0.97 지정가(즉시 체결)로 대체. `sell_enabled: true` 일 때만 매도 전송.
- 주의: 같은 종목을 쓰는 기존 `tqqq` 전략과 동시에 켤 수 없음 (엔진이 중복 종목을 막음). SQQQ 는 3배 인버스 ETF라 EMA 가 자주 뒤집히면 매매 손실/수수료 위험이 큼.
- 설정 키: signal_symbol/signal_exchange/ema_fast/ema_slow/a_qty/a_ref_multiplier/tp_multiplier/flip_sell_multiplier/a_start_ny/a_end_ny/s_start_ny.
- 기본 EMA 는 10/20 (백테스트 2025~26: 5/10 -7.4%, 10/20 +31.0%, MDD $816). 바꾸려면 params.ema_fast/ema_slow.

## QLD_PRO / QID_PRO 전환 전략 (strategies/qld_pro.py, qid_pro.py, 2026-11-21)
- tqqq_pro/sqqq_pro 와 같은 규칙. 신호 종목 = **QLD**(NYSE) 일봉 + 15:30 NY 현재가, EMA10/EMA20 (기본).
- 상승(EMA10 > EMA20): `qld_pro` QLD LOC 2주 매수, `qid_pro` 보유 QID 전량 매도. 하락/중립: 반대.
- 익절 평단 x 1.10 (+10%, 5분 확인), 전환 매도 bid x 0.97 지정가. 같은 종목을 쓰는 기존 `qld` 전략과 동시에 켤 수 없음.
- QID 거래소는 상장 시장에 따라 AMEX/NYSE 일 수 있어 설정 전에 조회해 맞출 것 (템플릿은 AMEX).

## SOXL_PRO / SOXS_PRO 전환 전략 (strategies/soxl_pro.py, soxs_pro.py, 2026-11-21)
- tqqq_pro/sqqq_pro 와 같은 규칙. 신호 종목 = **SOXL** 일봉 + 15:30 NY 현재가, EMA10/EMA20. 익절 평단 x 1.12, **매수 4주씩**, 전환 매도 bid x 0.97.
- 상승: `soxl_pro` SOXL LOC 2주 매수 / `soxs_pro` 보유 SOXS 전량 매도. 하락/중립: 반대.
- 거래소는 조회해서 설정(템플릿은 임시로 AMEX). 같은 종목의 기존 전략과 동시에 켤 수 없음.

## USD_PRO / SSG_PRO 전환 전략 (strategies/usd_pro.py, ssg_pro.py, 2026-11-21)
- qld_pro/qid_pro 와 동일 규칙(익절 평단 x 1.10), **매수 3주씩**. 신호 종목 = **USD**(ProShares Ultra Semiconductors 2x) 일봉 + 15:30 NY 현재가, EMA10/EMA20.
- 상승: `usd_pro` USD LOC 3주 매수 / `ssg_pro` 보유 SSG 전량 매도. 하락/중립: 반대. 전환 매도 bid x 0.97.
- 거래소는 조회해서 설정(템플릿 임시 NYSE). 종목명이 USD 라서 통화 USD 와 혼동 주의 (설정 symbol 값은 "USD").

## SSO_PRO / SDS_PRO 전환 전략 (strategies/sso_pro.py, sds_pro.py, 2026-11-21)
- qld_pro/qid_pro 와 동일 규칙·기본값(매수 2주, 익절 평단 x 1.10). 신호 종목 = **SSO**(ProShares Ultra S&P500 2x) 일봉 + 15:30 NY 현재가, EMA10/EMA20.
- 상승: `sso_pro` SSO LOC 매수 / `sds_pro` 보유 SDS 전량 매도. 하락/중립: 반대. 전환 매도 bid x 0.97.
- 기존 `sso` 전략(SSO 단독)과 같은 종목이라 동시에 켤 수 없음. 거래소는 조회해서 설정(템플릿 임시 NYSE).

## SPXL_PRO / SPXS_PRO 전환 전략 (strategies/spxl_pro.py, spxs_pro.py, 2026-11-21)
- soxl_pro/soxs_pro 와 동일 규칙: 신호 종목 = **SPXL** 일봉 + 15:30 NY 현재가, EMA10/EMA20. **매수 1주씩**, 익절 평단 x 1.12, 전환 매도 bid x 0.97.
- 상승: `spxl_pro` SPXL LOC 매수 / `spxs_pro` 보유 SPXS 전량 매도. 하락/중립: 반대.
- 기존 `spxl` 전략(SPXL 단독)과 같은 종목이라 동시에 켤 수 없음. 거래소는 조회해서 설정(템플릿 임시 NYSE).

### QLD_PRO / QID_PRO 매수 수량 = 예산(원) 기반 (2026-11-21)
- `params.a_budget_krw`(기본 "200000") 안에서 살 수 있는 **최대 주수** = floor(예산 / (매도1호가 x `fx_krw_per_usd`)). 고정 `a_qty` 는 쓰지 않음(예산 키가 없을 때만 a_qty 사용).
- 1주도 못 사면(1주 가격 > 예산) 그날 매수는 건너뛰고, 아침 리포트 "주문이 나가지 못한 건"에 `1주 약 ₩… > 예산 ₩…` 로 안내.
- 환율은 설정값(`fx_krw_per_usd`, 기본 1400). 실제 환율이 크게 다르면 이 값을 바꿀 것. 체결가는 종가라 호가보다 조금 높으면 예산을 약간 넘을 수 있음.

### USD_PRO / SSG_PRO / SSO_PRO / SDS_PRO 도 매수 수량 = 예산(원) 기반 (2026-11-21)
- 위 QLD/QID 와 같은 방식: `a_budget_krw` "200000" 안에서 살 수 있는 최대 주수, 1주도 못 사면 건너뛰고 아침 리포트에 안내.

### TQQQ/SQQQ, SOXL/SOXS, SPXL/SPXS _PRO 6개도 매수 수량 = 예산(원) 기반 (2026-11-21)
- 같은 방식(`a_budget_krw` "200000", 1주도 못 사면 건너뛰고 아침 리포트 안내). 현재 이 6개 전략은 꺼져 있음.
- SCHD 멈춤 방지(2026-11-24): `allow_manual_open_orders: true` = 앱에서 낸 미체결 주문(매수·매도)이 있어도 계속 진행,
  `auto_rebase_allow_open_orders: true` = 프로그램 주문이 열려 있어도 앱 매매 반영, 같은 수량 매수+매도로 평단만 바뀐 경우
  주문내역 확인 후 평단 자동 맞춤(avg_rebase). 주문내역에 근거 없는 변화만 BLOCKED.

## 계좌별 성과 기록 / 리포트 (`qt/perf.py`, 읽기 전용 · 주문 없음)
- 매일 장 마감 후 두 계좌(bin = `qt_config.json`, k2 = `qt_config_k2.json`)의 **평가금액, 매입금액, 평가이익, 그날 실현손익, 주문가능 USD**를 `~/stock_quant/qt_state/perf.sqlite3` 에 저장합니다(주문 저널과 별도 파일, 원본 잔고 JSON 도 함께 보관).
- 키움 조회는 잔고(`accounts balance`), 현금(`accounts cash`), 주문내역(읽기)만 씁니다. 주문 전송·취소 코드와 주문 저널은 건드리지 않습니다(저널은 자동/수동 구분용으로 읽기 전용 연결로만 엽니다).
- 기록: `$PY -m qt.perf record` (두 계좌) / `--account k2` (한 계좌) / `--day 20261210 --overwrite` (날짜 지정·덮어쓰기). 뉴욕 장 마감(16:00, 조기폐장 반영) 전에는 기록하지 않습니다(장중 값 방지). 주말에는 직전 거래일로 기록.
- 자동 기록: `bash ~/stock_quant/qt/setup_perf.sh` (한국시간 화~토 06:20, 08:20 재시도, 이미 기록된 날은 건너뜀) / 해제: `bash ~/stock_quant/qt/stop_perf.sh` / 로그 `~/stock_quant/qt_perf.log`
- 리포트: `$PY -m qt.perf report --period day|week|month|year [--account bin|k2] [--from 2026-01-01 --to 2026-12-31] [--last 20] [--csv ~/perf.csv]`
  - 열: 손익, 수익률, 실현손익, 평가이익(기간 말), 평가이익증감, 평가이익률, 평가금액(USD/원)
  - 저장된 원자료 보기: `$PY -m qt.perf show --last 10`
- 계산 기준 (USD):
  - 평가금액/매입금액/평가이익 = 키움 잔고 행 `evlt_amt` / `frgn_stk_book_amt` / `pl_amt` 합 (USD 종목만)
  - 실현손익 = (매도 체결단가 − 그 시점 이동평균 단가) × 매도수량 (수수료/세금 미반영). **매 기록마다 직전 기록의 키움 잔고(수량·평균단가)에서 출발**하고, 기록 때마다 함께 저장한 주문별 누적 체결수량과 비교해 **직전 기록 이후 새로 체결된 수량만** 셉니다(부분체결은 늘어난 수량만). 주문 날짜·시각을 해석하지 않으므로 한국/뉴욕 날짜 경계나 기록 전에 내고 뒤에 체결된 주문에 영향받지 않습니다. 첫 기록일은 실현손익을 계산하지 않습니다. 직전 잔고 + 새 체결로 계산한 수량이 키움 잔고와 다르면(전량 매도해 잔고 행이 없으면 0주) 기록 경고가 나옵니다. 키움 주문내역 원본 확인: `$PY -m qt.perf orders --account bin --from 20261210 --symbol TQQQ`
  - 기간 손익 = 기간 실현손익 + (기간 말 평가이익 − 직전 기록일 평가이익). 입금·신규 매수 원금은 손익이 아닙니다.
  - 일 수익률 = 그날 손익 ÷ (직전 기록일 평가금액 + 그날까지의 매수금액), 주/월/년 수익률 = 일 수익률을 이어 곱한 시간가중수익률
  - 평가이익률 = 기간 말 평가이익 ÷ 기간 말 매입금액
  - 첫 기록일은 비교 대상이 없어 손익을 계산하지 않습니다(기준일). 기록이 빠진 날의 실현손익·평가 변화는 다음 기록일에 합쳐집니다.
- 테스트: `$PY -m unittest qt.tests.test_perf`
