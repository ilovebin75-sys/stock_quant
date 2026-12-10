"""전략과 공통 엔진 사이의 계약."""
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal


@dataclass(frozen=True)
class OrderPlan:
    """전략이 내놓는 주문 계획. 전송 여부는 공통 엔진/안전검사가 결정한다."""
    slot: str                 # 하루 1회 고유 슬롯 이름 (예: 'A', 'B')
    side: str                 # 'BUY' | 'SELL'
    qty: int
    order_type: str           # 'LIMIT' | 'LOC'
    price: Decimal
    note: str = ""


@dataclass
class Snapshot:
    """브로커 읽기전용 조회 결과 (한 종목 기준)."""
    broker_qty: int
    broker_poss_qty: int
    broker_avg_cost: Decimal | None
    open_orders: int
    cash_orderable: Decimal
    ask: Decimal
    bid: Decimal
    quote_date: str
    cash_date: str
    last_price: Decimal | None = None
    # 키움 잔고 행의 매입/평가 정보 (없으면 None)
    book_amount_usd: Decimal | None = None      # 매입금액(USD)
    book_amount_krw: Decimal | None = None      # 매입금액(원, 현재 환율 환산)
    eval_usd: Decimal | None = None             # 평가금액(USD)
    eval_krw: Decimal | None = None             # 평가금액(원)
    pl_usd: Decimal | None = None               # 평가손익(USD)
    pl_rt: Decimal | None = None                # 수익률(%)
    fx_krw_per_usd: Decimal | None = None       # 환율
    open_order_nos: tuple | None = None         # [2026-12-02] 키움 미체결 주문번호들 (None = 확인 못 함)


@dataclass
class Ctx:
    """전략이 받는 입력. 전략은 이것만 보고 계획을 만든다 (브로커/DB 접근 없음)."""
    now_ny: datetime
    session_open: datetime
    session_close: datetime
    cycle_no: int
    cycle_day: int
    shares: int
    avg_cost: Decimal
    ask: Decimal
    bid: Decimal
    last_price: Decimal | None
    existing_slots_today: set = field(default_factory=set)
    trend: dict | None = None            # {'previous_close','ema20','ema60','rsi14'} (전략이 wants_trend 로 요청할 때만 채워짐)
    filled_slots_today: set = field(default_factory=set)   # 오늘 체결(부분체결 포함)이 확인된 슬롯
    ever_bought: bool = False                              # 이 전략으로 매수 주문이 브로커에 전송된 적이 있는지
    exit_done_before_today: bool = False                   # 현재 사이클에서 오늘 이전에 전량 청산(X)이 체결된 적이 있는지 (사이클당 청산 1회 규칙용)
    cycle_sold_slots: set = field(default_factory=set)      # [2026-12-10] 현재 사이클에서 체결된 매도 슬롯 이름들(오늘 포함, 예: {"S","P1"})
    filled_sells_this_cycle: int = 0                       # 현재 사이클(40회) 안에서 매도가 체결된 횟수(오늘 포함)
    history_rows: list = field(default_factory=list)       # 이 전략의 저널 행 전체(읽기전용 사본). 과거 체결 여부로 회차를 다시 계산하는 전략(SCHD)용
    vix: list | None = None                                # [(YYYY-MM-DD, 종가)] VIX 일봉 종가 (전략이 wants_vix 로 요청할 때만 채워짐)
    vix_now: dict | None = None                           # {'value','time','source'} 지금 시각의 VIX (전략이 wants_vix 로 요청할 때만)
    prev_session: str | None = None                        # 직전 미국 거래일 YYYY-MM-DD (VIX 최신성 검사용)
    fx_krw_per_usd: Decimal | None = None                  # 키움 잔고 행의 환율 (보유가 없으면 None)
    long_started: bool = True
    last_rebase: dict | None = None                        # [2026-12-01] 이 전략의 마지막 장부 재설정(앱 직접 매매) 기록 (NQ60 차수 장부용)
    group_entries_today: int = 0                           # [k2 2026-11-29] 같은 그룹(sc['group']) 전략들이 오늘 낸 1차 진입(E) 건수 (NQ60 하루 2종목 제한)                              # [k2 2026-11-23] 짝 롱 전략이 한 번이라도 매수했는지 (설정 wait_for_long 이 있을 때만 의미)
