"""전략 기반 클래스. 새 종목은 이 클래스를 상속한 티커.py 하나만 만들면 된다.

전략이 하는 일(순수 계산): 입력 Ctx -> 주문 계획(OrderPlan) / 매도 신호.
전략이 하지 않는 일: 브로커 호출, DB, 안전검사, 전송 (모두 qt.core 가 담당).
"""
from decimal import Decimal

from ..core.common import Blocked, dec
from ..core.types import Ctx, OrderPlan


class BaseStrategy:
    def early_close_shift(self, ctx):
        """조기폐장일이면 정규 폐장(16:00 NY)보다 일찍 닫은 분(分)만큼, 아니면 0. 매수 시간대(15:30~15:50)를 폐장 기준으로 같이 당긴다."""
        try:
            c = ctx.session_close
            return max(0, 16 * 60 - (c.hour * 60 + c.minute))
        except Exception:
            return 0

    def in_entry_window(self, ctx):
        """a_start_ny ~ a_end_ny (기본 15:30~15:50 NY). 조기폐장일엔 폐장 시각에 맞춰 같은 만큼 앞당긴다(폐장 30분 전~10분 전)."""
        from ..core.common import hhmm
        t = ctx.now_ny.time(); sh = self.early_close_shift(ctx)
        m = lambda v: hhmm(str(v)).hour * 60 + hhmm(str(v)).minute - sh
        now = t.hour * 60 + t.minute
        return m(self._p("a_start_ny", "15:30")) <= now < m(self._p("a_end_ny", "15:50"))

    cycle_len = 40
    tp_resets_cycle = False          # True: 익절 체결 다음 거래일이 새 1회차 (TQQQ). 실전 엔진은 cycle_start 훅, 백테스트는 이 속성을 사용

    def __init__(self, strategy_id, sc):
        self.strategy_id = strategy_id
        self.symbol = str(sc["symbol"]).upper()
        self.exchange = sc.get("exchange", "NASDAQ")
        self.params = sc.get("params", {})
        ip = sc.get("initial_position", {"shares": 0, "avg_cost": "0"})
        self.initial_shares = int(ip["shares"])
        self.initial_cost = dec(ip["avg_cost"], "INITIAL_COST") if self.initial_shares else Decimal("0")
        self.history_start = str(sc.get("history_start", "20000101"))
        if self.initial_shares < 0:
            raise Blocked("INITIAL_SHARES_INVALID")
        if "cycle_len" in sc:                                   # 설정 우선, 없으면 전략 클래스 기본값
            v = sc["cycle_len"]
            if isinstance(v, bool) or not isinstance(v, int) or not 2 <= v <= 250:
                raise Blocked("CYCLE_LEN_INVALID")              # 2~250 정수만 (설정 오타 방지)
            self.cycle_len = v

    def plan_orders(self, ctx: Ctx) -> list[OrderPlan]:
        raise NotImplementedError

    def wants_trend(self, ctx: Ctx) -> bool:
        """True 면 엔진이 일봉 기반 추세 데이터(ctx.trend)를 가져와 넣어 준다 (불필요한 조회를 피하려는 훅)."""
        return False

    def cycle_start(self, default: str, rows: list, ny, sessions) -> str:
        """사이클 1일차(YYYY-MM-DD). 기본 = 엔진 규칙(첫 자동매수 전송일, 이후 cycle_len 마다 자동 새 사이클).
        익절 후 재시작처럼 전략 고유 규칙이 있으면 재정의한다 (rows = 이 전략의 저널 행)."""
        return default

    def sell_signals(self, ctx: Ctx) -> list[dict]:
        return []

    def sell_status(self, shares, avg_cost, sold_this_cycle, sell_enabled=True):
        """아침 리포트용 익절 상태 한 줄(문자열). 표시할 게 없으면 None."""
        return None
