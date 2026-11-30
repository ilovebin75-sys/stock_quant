"""공통 유틸 (종목 무관)."""
from datetime import datetime, time, timezone
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
CENT = Decimal("0.01")


class Blocked(Exception):
    """안전검사 실패. 주문은 나가지 않는다."""


def dec(value, name):
    if isinstance(value, bool):
        raise Blocked(name + "_INVALID")
    try:
        d = Decimal(str(value).replace(",", "").strip())
    except (InvalidOperation, ValueError):
        raise Blocked(name + "_INVALID")
    if not d.is_finite() or d < 0:
        raise Blocked(name + "_INVALID")
    return d


def hhmm(s):
    h, m = s.split(":")
    return time(int(h), int(m))


def now_utc():
    return datetime.now(timezone.utc).isoformat()


def cycle_position(n_sessions, cycle_len=40):
    """거래일 수 n -> (사이클 번호, 사이클 내 일차). cycle_len 일 후 자동으로 새 사이클."""
    if type(n_sessions) is not int or n_sessions < 1:
        raise Blocked("SESSION_COUNT_INVALID")
    return (n_sessions - 1) // cycle_len + 1, (n_sessions - 1) % cycle_len + 1
