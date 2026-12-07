"""[2026-12-08] 같은 전략이 연속으로 BLOCKED 이면 바로 알리기 위한 연속 횟수 기록 (주문과 무관한 읽기 전용 보조 기능).
배경: K2 qld 가 12/7 23:32~12/8 00:17 약 40분 멈췄는데 다음 날 아침 리포트에서야 알았다.
- 장 밖 실행(OUTSIDE_REGULAR_SESSION, US_MARKET_CLOSED)은 세지도 지우지도 않는다 (밤새 멈춘 채여도 알림은 한 번).
- 일시 오류(429, 연결 끊김)는 한 번 나고 다음 실행에 풀리는 것이 보통이라 threshold 번 연속일 때만 알린다.
- 알림은 한 번 보낸 뒤 풀릴 때까지 다시 보내지 않는다. 풀리면(OK/NO_ACTION 등) 기록을 지운다.
- 기록 파일은 저널과 같은 폴더의 blocked_streak.json. 실패해도 매매에는 영향 없음(호출자가 예외를 삼킨다)."""
import json
import os
from pathlib import Path

NEUTRAL_REASONS = ("OUTSIDE_REGULAR_SESSION", "US_MARKET_CLOSED")
DEFAULT_THRESHOLD = 3


def streak_path(db):
    return Path(str(db)).expanduser().parent / "blocked_streak.json"


def _load(path):
    p = Path(path)
    if not p.is_file():
        return {}
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


def _save(path, data):
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, p)


def update(path, reports, threshold=DEFAULT_THRESHOLD):
    """이번 실행의 보고서 목록을 반영하고, 지금 알려야 할 전략 목록 [(전략, 연속 횟수, 사유)] 을 돌려준다.
    (알림을 실제로 보낸 뒤 mark_alerted 로 표시해야 다음 실행에서 또 보내지 않는다.)"""
    data = _load(path)
    seen = set()
    for r in reports:
        sid = r.get("strategy") or "_global"
        if sid.startswith("_") and sid != "_global":
            continue                                           # _sweep 같은 보조 보고서는 제외
        seen.add(sid)
        status, reason = r.get("status"), str(r.get("reason") or "")
        if status == "BLOCKED":
            e = data.get(sid) or {"count": 0, "alerted": False}
            e["count"] = int(e.get("count", 0)) + 1
            e["reason"] = reason[:300]
            data[sid] = e
        elif any(reason.startswith(x) for x in NEUTRAL_REASONS):
            continue
        else:
            data.pop(sid, None)                                # 풀림
    for sid in list(data):                                     # 이번 실행에 안 나온 전략(비활성 등)은 기록을 두지 않는다
        if sid not in seen:
            data.pop(sid, None)
    _save(path, data)
    return [(sid, e["count"], e.get("reason", "")) for sid, e in data.items()
            if e["count"] >= threshold and not e.get("alerted")]


def mark_alerted(path, sids):
    data = _load(path)
    for sid in sids:
        if sid in data:
            data[sid]["alerted"] = True
    _save(path, data)


def format_alert(account, alerts, minutes_per_run=5):
    lines = [f"⛔ 전략 멈춤 ({account})"]
    for sid, n, why in alerts:
        lines.append(f"- {sid}: 연속 {n}회(약 {n * minutes_per_run}분) · {why[:160]}")
    lines.append("멈춘 전략은 주문을 내지 않습니다(안전장치). 앱과 로그 확인이 필요합니다.")
    return "\n".join(lines)
