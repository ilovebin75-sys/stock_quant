#!/usr/bin/env python3
"""Kiwoom US equities manual market BUY. Sends a real order ONLY on choice 1 after checks.
No automatic retry on uncertain order outcome. No sell operation.
"""
import csv
import io
import json
import re
import ssl
import subprocess
import sys
import urllib.request
from datetime import datetime, timedelta, time, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo

CLI = str(Path.home() / '.local/bin/kiwoomcli')
PROFILE = 'quant_bin'
NY = ZoneInfo('America/New_York')
KST = ZoneInfo('Asia/Seoul')
BUFFER = Decimal('1.10')
TIMEOUT = 30


def stop(message):
    raise RuntimeError(message)


def cli(args, *, allow_nonzero=False):
    try:
        p = subprocess.run([CLI, *args], capture_output=True, text=True, timeout=TIMEOUT)
    except (OSError, subprocess.TimeoutExpired) as exc:
        stop(f'CLI 실행 실패/시간초과: {exc}')
    if p.returncode and not allow_nonzero:
        stop(f'CLI 실패({p.returncode}): {(p.stderr or p.stdout)[:500]}')
    return p


def cli_json(args):
    p = cli(args)
    try:
        result = json.loads(p.stdout)
    except json.JSONDecodeError:
        stop('CLI JSON 해석 실패')
    if not isinstance(result, dict) or str(result.get('return_code')) != '0':
        stop('API 조회 실패: ' + str(result.get('return_msg', 'unknown')))
    return result


def positive_price(value):
    # Kiwoom market-data signed prices may encode direction. Never use this for order prices.
    try:
        x = abs(Decimal(str(value)))
    except (InvalidOperation, TypeError):
        stop('호가 숫자 해석 실패')
    if not x.is_finite() or x <= 0:
        stop('호가가 유효하지 않습니다')
    return x


def exchange_for(symbol):
    try:
        import certifi
    except ImportError:
        stop('certifi 필요: python3 -m pip install certifi')
    ctx = ssl.create_default_context(cafile=certifi.where())
    matches = []
    for url, column, is_nasdaq in [
        ('https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqlisted.txt', 'Symbol', True),
        ('https://www.nasdaqtrader.com/dynamic/SymDir/otherlisted.txt', 'ACT Symbol', False),
    ]:
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            with urllib.request.urlopen(req, context=ctx, timeout=12) as response:
                raw = response.read(3_000_000).decode('utf-8-sig', errors='replace')
        except Exception as exc:
            stop(f'거래소 목록 조회 실패: {exc}')
        for row in csv.DictReader(io.StringIO(raw), delimiter='|'):
            if row.get(column, '').strip().upper() != symbol or row.get('Test Issue', 'N') == 'Y':
                continue
            if is_nasdaq:
                matches.append('NASDAQ')
            else:
                exchange_code = row.get('Exchange', '').strip().upper()
                mapped = ('NYSE' if symbol == 'SCHD' and exchange_code == 'P'
                          else {'N': 'NYSE', 'A': 'AMEX'}.get(exchange_code))
                if mapped:
                    matches.append(mapped)
                else:
                    stop('키움 주문 거래소 매핑이 검증되지 않은 종목')
    if len(matches) != 1:
        stop('거래소를 유일하게 확인하지 못했습니다')
    return matches[0]


def trading_session():
    try:
        import exchange_calendars as xcals
        import pandas as pd
    except ImportError:
        stop('거래일 검증 패키지 필요: python3 -m pip install exchange-calendars pandas')
    now = datetime.now(timezone.utc)
    calendar = xcals.get_calendar('XNYS')
    session_date = now.astimezone(NY).date().isoformat()
    try:
        if not calendar.is_session(session_date):
            stop('미국 증시 휴장일입니다')
        opened = calendar.session_open(session_date).to_pydatetime()
        closed = calendar.session_close(session_date).to_pydatetime()
    except RuntimeError:
        raise
    except Exception as exc:
        stop(f'거래일/조기폐장 검증 실패: {exc}')
    if not (opened <= now < closed):
        stop('미국 정규장 시간이 아닙니다. 주문 중단')
    # Reject near closing bell to avoid order transition/routing uncertainty.
    if closed - now < timedelta(minutes=3):
        stop('정규장 마감 3분 이내에는 주문하지 않습니다')
    return now


def validate_quote_time(book, now):
    if str(book.get('dt', '')) != now.astimezone(NY).strftime('%Y%m%d'):
        stop('호가 날짜가 미국 현지 거래일과 다릅니다')
    raw = str(book.get('bid_tm', '')).strip()
    if not re.fullmatch(r'\d{2}:\d{2}(:\d{2})?', raw):
        stop('호가 시각 형식이 확인되지 않았습니다')
    # Provider bid_tm timezone has not been verified. Require freshness under a
    # supported candidate interpretation; otherwise fail closed. This is NOT
    # independent confirmation that the feed is truly live.
    parts = list(map(int, raw.split(':')))
    if len(parts) == 2:
        parts.append(0)
    if parts[0] > 23 or parts[1] > 59 or parts[2] > 59:
        stop('호가 시각이 잘못되었습니다')
    candidates = []
    for tz in (NY, KST, timezone.utc):
        local_now = now.astimezone(tz)
        candidate = local_now.replace(hour=parts[0], minute=parts[1], second=parts[2], microsecond=0)
        candidates.append(abs((local_now - candidate).total_seconds()))
    if min(candidates) > 120:
        stop('호가 시각이 현재와 2분 이상 차이납니다. 시간대 확인 전 주문 불가')


def extract_orderable(data):
    """Read verified Kiwoom ust31490 conservative 100%-margin fields."""
    def nonnegative_int(key):
        try:
            n = Decimal(str(data[key]).replace(',', ''))
        except (KeyError, InvalidOperation, TypeError):
            stop(f'주문가능수량 필드 오류: {key}')
        if not n.is_finite() or n < 0 or n != n.to_integral_value():
            stop(f'주문가능수량 필드 값 오류: {key}')
        return int(n)

    def nonnegative_usd(key):
        try:
            n = Decimal(str(data[key]).replace(',', ''))
        except (KeyError, InvalidOperation, TypeError):
            stop(f'주문가능금액 필드 오류: {key}')
        if not n.is_finite() or n < 0:
            stop(f'주문가능금액 필드 값 오류: {key}')
        return n

    if data.get('crnc_code') != 'USD':
        stop('주문가능수량 조회 통화가 USD가 아닙니다')
    applied = str(data.get('aplc_rt', '')).strip()
    account = str(data.get('profa_rt', '')).strip()
    if applied != '100%' or account != '100%':
        stop('계좌 적용 증거금률 확인 필요. 주문 중단')
    if not str(data.get('stk_profa_rt', '')).strip():
        stop('종목 증거금률 조회 누락')
    q100 = nonnegative_int('ord_alowq_100')
    qmin = nonnegative_int('min_ord_alowq')
    a100 = nonnegative_usd('ord_alowa_100')
    amin = nonnegative_usd('min_ord_alowa')
    if qmin > q100 or amin > a100:
        stop('최소 주문가능수량/금액 필드 간 불일치')
    return min(q100, qmin), min(a100, amin)


def main():
    print('\n===== 키움증권 미국주식 간편 시장가 매수 (실전) =====\n')
    ticker = input('어떤 종목을 매수하시겠습니까? (티커): ').strip().upper()
    if not re.fullmatch(r'[A-Z][A-Z0-9.\-]{0,9}', ticker, flags=re.ASCII):
        stop('티커는 영문 대문자/숫자/일부 기호만 허용합니다')
    raw_qty = input('몇 주를 매수하시겠습니까? (정수): ').strip()
    if not re.fullmatch(r'[0-9]+', raw_qty, flags=re.ASCII):
        stop('수량은 양의 정수여야 합니다')
    qty = int(raw_qty)
    if qty < 1:
        stop('수량은 1주 이상이어야 합니다')

    exchange = exchange_for(ticker)
    print(f'거래소 자동확인: {exchange}')
    now = trading_session()
    print('미국 정규장 및 휴장일 확인: 통과')

    cash = cli_json(['overseas','accounts','cash','--profile',PROFILE,'--format','json'])
    usd = [x for x in cash.get('result_list', []) if x.get('crnc_code') == 'USD']
    if len(usd) != 1:
        stop('USD 계좌 잔고 확인 실패')
    try:
        available = Decimal(str(usd[0]['fc_ord_alowa']))
    except (KeyError, InvalidOperation):
        stop('USD 주문가능금액 해석 실패')
    if not available.is_finite() or available <= 0:
        stop('USD 주문가능금액이 없습니다')

    book = cli_json(['overseas','orderbooks','list','--exchange',exchange,'--code',ticker,
                     '--profile',PROFILE,'--format','json'])
    if str(book.get('stk_cd','')).upper() != ticker or book.get('stex_tp') != {'NASDAQ':'ND','NYSE':'NY','AMEX':'NA'}[exchange]:
        stop('호가 종목 또는 거래소 불일치')
    validate_quote_time(book, datetime.now(timezone.utc))
    ask, bid = positive_price(book.get('sel_1bid')), positive_price(book.get('buy_1bid'))
    if ask < bid or ask / bid > Decimal('1.05'):
        stop('매도/매수호가 스프레드가 비정상적입니다')
    estimate = ask * qty
    reserve = estimate * BUFFER
    if reserve > available:
        stop(f'USD 주문가능금액 부족: 필요 여유금액 ${reserve:.2f}, 주문가능 ${available:.2f}')

    quantity_data = cli_json(['overseas','orders','orderable-quantity','--exchange',exchange,
                              '--code',ticker,'--price',str(ask),'--profile',PROFILE,'--format','json'])
    orderable, orderable_usd = extract_orderable(quantity_data)
    if reserve > orderable_usd:
        stop(f'종목별 주문가능금액 부족: 여유금액 ${reserve:.2f}, 종목별 가능 ${orderable_usd:.2f}')
    if qty > orderable:
        stop(f'주문가능수량 부족: {orderable}주')

    # CLI dry-run: no --confirm.
    order_args = ['overseas','orders','buy','--exchange',exchange,'--code',ticker,
                  '--qty',str(qty),'--order-type','market','--profile',PROFILE,'--format','json']
    preview = cli(order_args)
    print('\n미전송 주문 확인:')
    print(preview.stdout[:1200])
    print(f'\n종목 {ticker} / 거래소 {exchange} / 수량 {qty}주 / 시장가')
    print(f'매도1호가(참고): ${ask} / 예상금액: ${estimate:.2f} / 10% 여유금액: ${reserve:.2f}')
    print(f'계좌 주문가능금액: ${available:.2f} / 조회된 주문가능수량: {orderable}주')
    print('※ 시장가는 예상가격보다 높게 체결될 수 있습니다.')
    print('\n1. 실제 매수 실행\n2. 매수 취소')
    choice = input('선택 (1/2): ').strip()
    if choice != '1':
        print('취소했습니다. 실제 주문은 전송되지 않았습니다.')
        return

    # Recheck clock and cash immediately before a potentially irreversible order.
    trading_session()
    cash_now = cli_json(['overseas','accounts','cash','--profile',PROFILE,'--format','json'])
    usd_now = [x for x in cash_now.get('result_list', []) if x.get('crnc_code') == 'USD']
    if len(usd_now) != 1:
        stop('최종 USD 주문가능금액 재확인 실패')
    try:
        available_now = Decimal(str(usd_now[0]['fc_ord_alowa']))
    except (KeyError, InvalidOperation, TypeError):
        stop('최종 주문가능금액 해석 실패')
    if not available_now.is_finite() or available_now < reserve:
        stop('최종 확인 시 주문가능금액 부족')
    # Recheck quote freshness and reserve; no unbounded market orders on stale quotes.
    book_now = cli_json(['overseas','orderbooks','list','--exchange',exchange,'--code',ticker,
                         '--profile',PROFILE,'--format','json'])
    if str(book_now.get('stk_cd','')).upper() != ticker or book_now.get('stex_tp') != {'NASDAQ':'ND','NYSE':'NY','AMEX':'NA'}[exchange]:
        stop('최종 호가 종목/거래소 불일치')
    validate_quote_time(book_now, datetime.now(timezone.utc))
    ask_now = positive_price(book_now.get('sel_1bid'))
    bid_now = positive_price(book_now.get('buy_1bid'))
    if ask_now < bid_now or ask_now / bid_now > Decimal('1.05'):
        stop('최종 호가 스프레드 비정상')
    reserve_now = ask_now * qty * BUFFER
    if reserve_now > available_now:
        stop('최종 호가 기준 주문가능금액 부족')
    quantity_now = cli_json(['overseas','orders','orderable-quantity','--exchange',exchange,
                             '--code',ticker,'--price',str(ask_now),'--profile',PROFILE,'--format','json'])
    q_now, a_now = extract_orderable(quantity_now)
    if qty > q_now or reserve_now > a_now:
        stop('최종 종목별 주문가능수량/금액 부족')
    print('\n실제 주문을 1회 전송합니다. 응답이 불명확하면 재실행하지 말고 주문내역을 먼저 확인하세요.')
    result = cli(order_args + ['--confirm'], allow_nonzero=True)
    print('\n===== 실제 주문 API 응답 =====')
    print((result.stdout or result.stderr)[:4000])
    if result.returncode:
        print('주문 결과 불확실/실패. 자동 재시도 금지. 주문내역과 체결내역을 직접 확인하세요.')
    else:
        print('주문 전송 명령이 종료되었습니다. 접수·체결 여부는 주문내역에서 별도 확인해야 합니다.')


if __name__ == '__main__':
    try:
        main()
    except (RuntimeError, KeyboardInterrupt, EOFError) as exc:
        sys.exit(f'안전 중단: {exc}')
