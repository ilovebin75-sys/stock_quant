# QQQM V173 — 격리된 영구 주문 의도 저널 재시작 리허설

기존 V172를 기반으로 V144 SQLite 저널을 **임시 폴더에서만** 사용하여 A/B 주문 의도 예약, 중복 예약 차단, 재시작 후 미확정 상태 보존, 미인증 ACK 자동 재시도 금지를 검사합니다.

실행:

```bash
cd ~/stock_quant
/Users/dbseo/.local/share/uv/tools/kwcli/bin/python -B qqqm_live_integration/durable_intent_rehearsal_v173.py --rehearse-durable-intent-v173
```

중요: V172의 SHA-256 `intent_key`와 V144의 날짜/슬롯 `intent_key`는 아직 **서로 다릅니다**. V173은 이 차이를 숨기지 않고 `v172_request_key_to_v144_journal_key_mapping_implemented=false`로 보고합니다. 따라서 실저널 통합, 실제 ACK 인증, 주문 전송은 구현하지 않았습니다. 실제 체크포인트, 전략 장부, 실저널은 변경하지 않습니다.

`--confirm`을 사용하지 마세요. V170 초기화도 다시 실행하지 마세요.
