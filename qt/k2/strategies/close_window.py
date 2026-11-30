"""[k2 2026-11-26] A 매수·전환 시간창: 장 마감 기준 상대 시각.
params 에 a_before_close_min(기본 없음)이 있으면 [마감 - a_before_close_min, 마감 - a_end_before_close_min) 를 쓴다
(정상일 16:00 마감 -> 15:30~15:50, 조기폐장 13:00 마감 -> 12:30~12:50). 없으면 예전처럼 a_start_ny~a_end_ny 고정 시각."""
from datetime import timedelta

from ...core.common import hhmm


def in_close_window(ctx, params, start="15:30", end="15:50"):
    b = params.get("a_before_close_min")
    close = getattr(ctx, "session_close", None)
    if b not in (None, "") and close is not None:
        s = close - timedelta(minutes=int(b))
        e = close - timedelta(minutes=int(params.get("a_end_before_close_min", 10)))
        return s <= ctx.now_ny < e
    t = ctx.now_ny.time()
    return hhmm(params.get("a_start_ny", start)) <= t < hhmm(params.get("a_end_ny", end))
