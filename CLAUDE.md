# stock_quant 작업 규칙

키움 REST API(kiwoomcli)로 미국 주식을 **실매매** 중인 개인 퀀트 프로그램입니다.
작은 실수도 실제 주문·손실로 이어질 수 있으니 아래 규칙을 반드시 지킵니다.

## 1. 언어
- 모든 답변, 커밋 메시지, 코드 주석 설명은 **한국어**로 작성합니다.

## 2. 브랜치
- **`main` = 실매매용.** 직접 커밋·푸시·force-push 하지 않습니다.
- 모든 작업은 **`dev` 브랜치**에서 하고 `dev`에 푸시합니다.
- `main`에 합치는 것(merge)은 사용자가 **명시적으로 요청할 때만** 합니다.
- 작업 시작 전 `dev`가 `main`보다 뒤처져 있으면(노트북에서 main에 직접 push한 경우) 먼저 사용자에게 알리고 맞춥니다.

## 3. 건드리지 않는 파일 (읽기·생성·수정·삭제 금지)
- **실주문 허용 스위치:** `*arm*.txt` (`qqqm_arm.txt`, `qt_arm_k2.txt` 등)
- **비밀값:** `qt_mail.json`, `qt_telegram.json`, `.env`, 토큰·키 파일
- **실매매 상태/기록:** `live_state/`, `qt_state/`, `qt_state_k2/`, `qqqm_state/`, `pension_state/`,
  `*.sqlite3`, `*journal*.jsonl`, `qqqm_fills.json`, `fills_*.json`, `*.log`
- 위 파일들은 `.gitignore`로 저장소에서 제외되어 있으며, `.gitignore`의 이 항목들을 지우지 않습니다.
- API 키·계좌번호·비밀번호를 코드에 하드코딩하지 않습니다.

## 4. 실매매에 영향을 주는 변경은 먼저 알리기
다음을 바꿀 때는 수정 전에 무엇이 어떻게 바뀌는지 사용자에게 설명합니다.
- 실매매 설정: `qt_config.json`, `qt_config_k2.json`, `runner_config_v270.json`
- 주문·안전장치 코드: `qt/core/` (특히 `safety.py`, `broker.py`, `transport.py`, `engine.py`)
- 주문 한도(`max_order_notional_usd` 등), 매수/매도 수량·가격 로직

## 5. 실행 금지
- 실제 주문을 내거나 키움 API를 호출하는 명령(`kiwoomcli`, `qt.run` 실매매 모드, `*_live*.py`)은 실행하지 않습니다.
  클라우드 환경은 키움에 IP 등록이 안 되어 있으며, 실주문은 노트북/서버에서만 합니다.
- launchd/cron 등록·해제 스크립트(`setup_*.sh`, `stop_*.sh`, `k2_live_on.sh` 등)를 실행하지 않습니다.

## 6. 수정 후 테스트 (필수)
코드를 수정했으면 커밋 전에 저장소 루트에서 테스트를 실행하고 결과를 보고합니다.

```bash
python -m unittest discover -s qt/tests -t .        # 전체
python -m unittest qt.tests.test_core               # 코어만
python -m unittest qt.tests.test_qld                # 특정 전략
```
- 테스트는 가짜 브로커/세션만 사용하므로 네트워크·실계좌에 접근하지 않습니다.
- 실패한 테스트가 있으면 커밋하지 않고 원인과 함께 보고합니다.
- 새 전략·규칙을 추가하면 `qt/tests/test_<이름>.py`에 테스트도 추가합니다.

## 7. 구조 참고
- `qt/` : 현재 실매매 시스템 (`run.py` 진입점, `core/` 공통 엔진, `strategies/` 전략, `k2/` 두 번째 계좌·NQ60, `bt/` 백테스트)
- `qt/README_KO.md`, `qt/README_K2.md` : 운영 문서
- 루트의 `step*.py`, `QQQM_*_2026*.py`, `qqqm_live_auto_*.py` : 과거 개발 단계 파일 (현재 실매매에 미사용, 수정 불필요)
- 실행 환경: Python 3.15, 의존성 `requirements.txt`
