"""키움 읽기전용 조회 + 미국장 세션 (종목 무관: 종목/거래소는 전략에서 받는다)."""
import json
import re
import shutil
import subprocess
import time
from datetime import datetime
from decimal import Decimal

from .common import Blocked, NY, dec
from .types import Snapshot

ORDERS_API_ID, ORDERS_PATH = "ust21180", "/api/us/acnt"      # 기존 소스에서 실계좌로 검증된 주문내역 조회


def _num(v):
    """부호가 있을 수 있는 숫자 문자열 -> Decimal (파싱 실패는 None). 손익은 음수가 정상이라 dec() 를 쓰지 않는다."""
    try:
        return Decimal(str(v).replace(",", "").strip())
    except Exception:
        return None


def is_confirmed_empty_open_orders(name, combined):
    """키움이 '미체결 없음'을 에러로 주는 관측된 형태만 인정 (에러번호만으로는 인정하지 않음)."""
    if name != "open-orders":
        return False
    n = re.sub(r"\s+", "", combined).replace("\\", "")
    return "571758" in n and "미체결내역이없습니다" in n and "해당계좌의" in n


def is_confirmed_empty_history(text):
    """키움 주문내역 조회가 '조회내역 없음'을 에러로 주는 관측된 형태만 인정 (2026-11-22 실계좌 확인:
    시작일=종료일=주말처럼 주문이 없는 기간 -> APIError '[2000](571758:조회내역이 없습니다.)')."""
    n = re.sub(r"\s+", "", str(text)).replace("\\", "")
    return "571758" in n and "조회내역이없습니다" in n


class XnysSession:
    def __init__(self):
        try:
            import exchange_calendars as xc
        except Exception as exc:
            raise Blocked("XNYS_CALENDAR_UNAVAILABLE") from exc
        self.cal = xc.get_calendar("XNYS")

    def info(self, ny, cycle_start_date):
        """cycle_start_date(1일차) 이후 오늘까지의 거래일 수와 오늘의 개장/폐장 시각."""
        today = ny.date().isoformat()
        if not self.cal.is_session(today):
            return {"is_session": False, "n_sessions": 0}
        if not cycle_start_date or cycle_start_date > today:
            raise Blocked("CYCLE_START_DATE_INVALID")
        if not self.cal.is_session(cycle_start_date):
            raise Blocked("CYCLE_START_DATE_NOT_A_US_TRADING_DAY")
        return {"is_session": True,
                "n_sessions": len(self.cal.sessions_in_range(cycle_start_date, today)),
                "open": self.cal.session_open(today).to_pydatetime().astimezone(NY),
                "close": self.cal.session_close(today).to_pydatetime().astimezone(NY)}   # 조기폐장 자동 반영

    def next_session(self, day):
        """거래일 day(YYYYMMDD 또는 YYYY-MM-DD)의 다음 미국 거래일 'YYYY-MM-DD'."""
        d = day if "-" in day else f"{day[:4]}-{day[4:6]}-{day[6:]}"
        try:
            return self.cal.next_session(d).strftime("%Y-%m-%d")
        except Exception as exc:
            raise Blocked("NEXT_SESSION_UNAVAILABLE_" + d) from exc


    def prev_session(self, day):
        """거래일 day(YYYYMMDD 또는 YYYY-MM-DD)의 직전 미국 거래일 'YYYY-MM-DD'."""
        d = day if "-" in day else f"{day[:4]}-{day[4:6]}-{day[6:]}"
        try:
            return self.cal.previous_session(d).strftime("%Y-%m-%d")
        except Exception as exc:
            raise Blocked("PREV_SESSION_UNAVAILABLE_" + d) from exc

    def last_session_on_or_before(self, d):
        """d(date) 이하에서 가장 가까운 미국장 거래일(date). 최대 10일 전까지 탐색."""
        from datetime import timedelta
        for _ in range(10):
            if self.cal.is_session(d.isoformat()):
                return d
            d -= timedelta(days=1)
        return None


class KiwoomIO:
    def __init__(self, profile):
        self.profile = profile
        self.exe = shutil.which("kiwoomcli")
        if not self.exe:
            raise Blocked("KIWOOMCLI_NOT_ON_PATH")
        from kiwoom.core.runtime import get_client
        self.client = get_client(profile=profile)

    # 조회 전용 호출의 간격 제한 + 일시 오류 재시도. 키움은 초당 5건 초과 시 429, 폭주 시 연결 끊김(104)을 낸다.
    # 주문 전송/취소는 transport.py 로 따로 나가며 여기서 재시도하지 않는다(중복 주문 방지).
    MIN_GAP = 0.22
    RETRY_DELAYS = (0.5, 1.5, 3.0)
    _last_call = 0.0
    _sleep = staticmethod(time.sleep)
    _clock = staticmethod(time.monotonic)

    @staticmethod
    def _transient(text):
        t = (text or "").lower()
        if re.search(r"(?<!\d)(429|104)(?!\d)", t):
            return True
        return any(k in t for k in ("too many", "rate limit", "connection reset", "connection aborted",
                                    "초과", "remote end closed"))

    def _throttle(self):
        wait = KiwoomIO.MIN_GAP - (self._clock() - KiwoomIO._last_call)
        if wait > 0:
            self._sleep(wait)
        KiwoomIO._last_call = self._clock()

    def _cli(self, *args, allow_empty_open_orders=False, require_code=True, timeout=45):
        cmd = [self.exe, "overseas", *args, "--profile", self.profile, "--format", "json"]
        tag = "_".join(args[:2])
        attempt = 0
        while True:
            self._throttle()
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
            combined = (r.stdout or "") + (r.stderr or "")
            if r.returncode != 0:
                if allow_empty_open_orders and is_confirmed_empty_open_orders("open-orders", combined):
                    return {"return_code": "0", "result_list": []}
                if attempt < len(self.RETRY_DELAYS) and self._transient(combined):
                    self._sleep(self.RETRY_DELAYS[attempt]); attempt += 1; continue
                raise Blocked("CLI_FAILED_" + tag)
            try:
                p = json.loads(r.stdout)
            except ValueError:
                raise Blocked("CLI_UNPARSEABLE_" + tag)
            if not isinstance(p, dict):
                raise Blocked("CLI_BAD_RETURN_CODE_" + tag)
            if "return_code" in p or require_code:               # 일봉 조회는 return_code 가 없을 수 있어 있을 때만 검사
                if str(p.get("return_code")) != "0":
                    if attempt < len(self.RETRY_DELAYS) and self._transient(r.stdout):
                        self._sleep(self.RETRY_DELAYS[attempt]); attempt += 1; continue
                    raise Blocked("CLI_BAD_RETURN_CODE_" + tag)
            return p

    def balance_row(self, symbol, allow_none=False):
        rows = [x for x in self._cli("accounts", "balance").get("result_list", [])
                if isinstance(x, dict) and str(x.get("stk_cd", "")).strip().upper() == symbol]
        if not rows and allow_none:
            return None                     # 전량 매도 후에는 잔고 행이 없을 수 있음
        if len(rows) != 1:
            raise Blocked(f"BALANCE_ROW_NOT_UNIQUE_{symbol}_{len(rows)}")
        return rows[0]

    def snapshot(self, strategy, sc):
        row = self.balance_row(strategy.symbol, allow_none=True)
        if row is None:
            qty = poss = 0; avg = last = None
        else:
            # qty = 전일 결제 기준 수량(당일 체결 미반영), poss_qty = 당일 체결 포함 현재 보유수량, sell_alowq = 매도가능수량.
            # (실계좌 잔고 행으로 확인: 매수 체결 당일 qty=1, poss_qty=2, 평가금액 = 2주 x 현재가)
            qty = int(dec(row.get("poss_qty"), "POSS_QTY"))
            poss = int(dec(row.get("sell_alowq"), "SELL_ALOWQ"))
            f = sc.get("avg_cost_field")
            avg = dec(row.get(f), "BROKER_AVG_COST") if f else None
            last = dec(row.get("now_pric"), "NOW_PRICE")
            evlt = row.get("evlt_amt")
            if evlt not in (None, ""):                       # 평가금액이 보유수량 x 현재가와 맞아야 수량을 신뢰
                expect = last * qty
                if abs(dec(evlt, "EVLT_AMT") - expect) > max(Decimal("0.05"), expect * Decimal("0.01")):
                    raise Blocked("BALANCE_ROW_INCONSISTENT_EVLT_AMT")
        op = self._cli("accounts", "open-orders", "--exchange", strategy.exchange, "--code", strategy.symbol,
                       "--pages", "0", allow_empty_open_orders=True)
        mine_open = [x for x in op.get("result_list", []) if str(x.get("stk_cd", "")).strip().upper() == strategy.symbol]
        n_open = len(mine_open)
        nos = tuple(str(x.get("ord_no", "")).strip() for x in mine_open)
        extra_nos = nos if all(re.fullmatch(r"\d{6,20}", n) for n in nos) else None   # 주문번호를 다 읽었을 때만 사용
        usd = [x for x in self._cli("accounts", "cash").get("result_list", [])
               if isinstance(x, dict) and x.get("crnc_code") == "USD"]
        if len(usd) != 1:
            raise Blocked("USD_CASH_ROW_NOT_UNIQUE")
        detail = self._cli("accounts", "cash-detail")
        q = self._cli("orderbooks", "list", "--exchange", strategy.exchange, "--code", strategy.symbol)
        if q.get("stk_cd") != strategy.symbol:
            raise Blocked("QUOTE_IDENTITY_MISMATCH")
        strip = lambda v: str(v).strip().lstrip("+-")
        extra = {} if row is None else {
            "book_amount_usd": _num(row.get("frgn_stk_book_amt")), "book_amount_krw": _num(row.get("frgn_stk_book_amt_krw")),
            "eval_usd": _num(row.get("evlt_amt")), "eval_krw": _num(row.get("evlt_amt_krw")),
            "pl_usd": _num(row.get("pl_amt")), "pl_rt": _num(row.get("pl_rt")), "fx_krw_per_usd": _num(row.get("exch_rate"))}
        return Snapshot(qty, poss, avg, n_open, dec(usd[0].get("fc_ord_alowa"), "ORDERABLE"),
                        dec(strip(q.get("sel_1bid")), "ASK"), dec(strip(q.get("buy_1bid")), "BID"),
                        str(q.get("dt")), str(detail.get("d0_setl_dt")), last, open_order_nos=extra_nos, **extra)

    def vix(self, strategy, cache_path=None, fresh_date=None):
        """VIX 일봉 종가 목록 (공개 CSV, 읽기 전용). 실패하면 캐시, 캐시도 없으면 Blocked."""
        from .vixfeed import load_vix
        return load_vix(cache_path or "~/stock_quant/qt/state/vix_cache.csv", fresh_date=fresh_date)

    def vix_now(self, strategy, now_ny, max_age_min=20):
        """지금 시각 VIX (지연 시세, 읽기 전용). 실패/오래됨이면 Blocked."""
        from .vixfeed import load_vix_now
        return load_vix_now(now_ny, max_age_min)

    def trend(self, strategy):
        """직전 종가와 EMA20/60 (키움 일봉, 미수정 종가). 데이터가 부족/오래됐으면 None -> 매도 보류."""
        from .indicators import compute_trend
        if getattr(strategy, "signal_symbol", None):
            return self._signal_trend(strategy)
        p = self._cli("candles", "stock-daily", "--exchange", strategy.exchange, "--code", strategy.symbol,
                      "--adjusted", "raw", "--fx-applied", "no", "--pages", str(getattr(strategy, "trend_pages", 5)),
                      require_code=False, timeout=90)
        rows = p.get("result_list")
        if not isinstance(rows, list):
            return None
        return compute_trend(rows, datetime.now(NY).date())

    def _signal_trend(self, strategy):
        """다른 종목(예: TQQQ)의 일봉 + 현재 호가 중간값으로 EMA 신호를 계산한다 (tqqq_pro / sqqq_pro)."""
        from .indicators import compute_ema_signal
        sym, ex = strategy.signal_symbol, strategy.signal_exchange
        p = self._cli("candles", "stock-daily", "--exchange", ex, "--code", sym, "--adjusted", "raw",
                      "--fx-applied", "no", "--pages", "3", require_code=False, timeout=90)
        rows = p.get("result_list")
        if not isinstance(rows, list):
            return None
        q = self._cli("orderbooks", "list", "--exchange", ex, "--code", sym)
        if q.get("stk_cd") != sym:
            raise Blocked("SIGNAL_QUOTE_IDENTITY_MISMATCH")
        strip = lambda v: str(v).strip().lstrip("+-")
        ask, bid = dec(strip(q.get("sel_1bid")), "ASK"), dec(strip(q.get("buy_1bid")), "BID")
        if not (bid > 0 and ask >= bid):
            return None
        out = compute_ema_signal(rows, datetime.now(NY).date(), (ask + bid) / 2,
                                 strategy.ema_fast, strategy.ema_slow, bull_since=getattr(strategy, "long_first_from", None))
        if out is not None and getattr(strategy, "wants_signal_hlc", False):     # 신호 종목 일봉 고가/저가 (일목균형표용, 추가 정보만)
            try:
                from .indicators import compute_trend
                t = compute_trend(rows, datetime.now(NY).date(), min_bars=60)
                out["hlc"] = None if t is None else t.get("hlc")
            except Exception:
                out["hlc"] = None
        return out

    def orders(self, strategy):
        end = datetime.now(NY).strftime("%Y%m%d")
        start = min(str(strategy.history_start), end)     # 시작일이 종료일(뉴욕 오늘)보다 뒤면 키움이 오류를 내므로 오늘로 맞춘다
        rows, seen, pages, has_next = [], set(), 0, True
        it = iter(self.client.iterate_pages(api_id=ORDERS_API_ID, path=ORDERS_PATH, method="POST",
                                            body={"strt_dt": start, "end_dt": end}, max_pages=0))
        while True:
            try:
                resp = next(it)
            except StopIteration:
                break
            except Exception as exc:
                if pages == 0 and is_confirmed_empty_history(exc):
                    return []                                  # 기간 안에 주문이 하나도 없음 (첫 페이지에서만 인정)
                raise
            pages += 1
            if pages > 100 or not has_next:
                raise Blocked("ORDER_HISTORY_PAGING_ANOMALY")
            b = resp.body
            if not isinstance(b, dict) or str(b.get("return_code")) != "0" or not isinstance(b.get("result_list"), list):
                raise Blocked("ORDER_HISTORY_BAD_RESPONSE")
            rows.extend(x for x in b["result_list"] if str(x.get("stk_cd", "")).strip().upper() == strategy.symbol)
            has_next = bool(resp.continuation.has_next)
            if has_next:
                k = resp.continuation.next_key
                if not k or k in seen:
                    raise Blocked("ORDER_HISTORY_BAD_CURSOR")
                seen.add(k)
        if pages == 0 or has_next:
            raise Blocked("ORDER_HISTORY_INCOMPLETE")
        return rows
