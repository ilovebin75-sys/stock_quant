#!/usr/bin/env python3
"""Kiwoom US stock buy safety preview. Never submits real orders."""
import json
import unicodedata
import os
import re
import subprocess
import sys
import urllib.request
import ssl
import io
import csv
from datetime import datetime, time
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo

CLI = str(Path.home() / '.local/bin/kiwoomcli')
PROFILE = 'quant_bin'
BUFFER = Decimal('1.05')
TIMEOUT = 35


def run_cli(args):
    try:
        p = subprocess.run([CLI, *args], text=True, capture_output=True, timeout=TIMEOUT)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f'CLI 실행 실패: {exc}') from exc
    if p.returncode != 0:
        raise RuntimeError(f'명령 실패(exit={p.returncode}): {(p.stderr or p.stdout)[:500]}')
    return p.stdout.strip()


def find_values(obj, keys):
    results = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k.lower() in keys and isinstance(v, (str, int, float)):
                try:
                    results.append(Decimal(str(v).replace(',', '')))
                except InvalidOperation:
                    pass
            results.extend(find_values(v, keys))
    elif isinstance(obj, list):
        for item in obj:
            results.extend(find_values(item, keys))
    return results


def verified_ssl_context():
    """Use certifi CA bundle when installed; never disable TLS verification."""
    try:
        import certifi
    except ImportError as exc:
        raise RuntimeError(
            "SSL 인증서 패키지 certifi가 없습니다. 터미널에서 "
            "python3 -m pip install --upgrade certifi 실행 후 재시도하세요."
        ) from exc
    return ssl.create_default_context(cafile=certifi.where())


def detect_exchange(ticker):
    """Nasdaq Trader symbol directories; fail closed if unavailable or ambiguous."""
    sources = [
        ('https://www.nasdaqtrader.com/dynamic/SymDir/nasdaqlisted.txt', 'Symbol', 'nasdaq'),
        ('https://www.nasdaqtrader.com/dynamic/SymDir/otherlisted.txt', 'ACT Symbol', 'other'),
    ]
    found = []
    ssl_context = verified_ssl_context()
    for url, symbol_col, kind in sources:
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
            with urllib.request.urlopen(req, timeout=12, context=ssl_context) as response:
                data = response.read(3_000_000).decode('utf-8-sig', errors='replace')
            rows = csv.DictReader(io.StringIO(data), delimiter='|')
            for row in rows:
                if row.get(symbol_col, '').strip().upper() != ticker:
                    continue
                if row.get('Test Issue', 'N').strip() == 'Y':
                    continue
                if kind == 'nasdaq':
                    found.append('NASDAQ')
                else:
                    code = row.get('Exchange', '').strip().upper()
                    # N=NYSE, A=NYSE American; P=NYSE Arca is not assumed NYSE.
                    exchange = {'N': 'NYSE', 'A': 'AMEX'}.get(code)
                    if exchange:
                        found.append(exchange)
                    else:
                        raise RuntimeError(f'{ticker}: 거래소 코드 {code}는 자동 주문 매핑 미검증')
        except RuntimeError:
            raise
        except Exception as exc:
            raise RuntimeError(
                f'거래소 공식 목록 조회 실패. 주문 중단: {exc}. '
                'SSL 오류라면 python3 -m pip install --upgrade certifi 실행 후 재시도하세요.'
            ) from exc
    if len(found) != 1:
        raise RuntimeError(f'{ticker}: 거래소를 유일하게 확인할 수 없습니다. 주문 중단.')
    return found[0]


def main():
    print('===== 키움증권 미국주식 간편 시장가 매수 =====')
    ticker = input('어떤 종목을 매수하려고 합니까? (티커): ').strip().upper()
    if any(ord(ch) > 127 for ch in ticker) or unicodedata.normalize('NFKC', ticker) != ticker:
        sys.exit('티커는 영문 ASCII 문자와 숫자만 입력하세요. 한글 또는 특수 유니코드 입력을 허용하지 않습니다.')
    if not re.fullmatch(r'[A-Z][A-Z0-9.\-]{0,9}', ticker):
        sys.exit('잘못된 티커 형식입니다.')
    raw = input('몇 주를 매수하려고 합니까? (정수): ').strip()
    if not raw.isdigit() or int(raw) <= 0:
        sys.exit('수량은 1 이상의 정수여야 합니다.')
    qty = int(raw)
    if qty > 10000:
        sys.exit('수량이 너무 큽니다. 중단합니다.')
    print('거래소 자동 조회 중...')
    exchange = detect_exchange(ticker)
    print(f'확인된 거래소: {exchange}')
    now = datetime.now(ZoneInfo('America/New_York'))
    if now.weekday() >= 5 or not (time(9, 30) <= now.time() < time(16, 0)):
        sys.exit('미국 정규장 시간이 아닙니다. 주문 중단.')
    # The clock alone cannot verify holidays, early closes, or broker order availability.
    # Until a verified trading-session calendar is connected, do not enable live orders.
    print('시간 기준 정규장 범위입니다. 휴장일/조기폐장 여부는 검증되지 않았습니다.')

    print('\n계좌 현금 잔고 조회 중...')
    cash_data = json.loads(run_cli(['overseas', 'accounts', 'cash', '--profile', PROFILE, '--format', 'json']))
    if cash_data.get('return_code') != 0:
        sys.exit('계좌 조회 실패: 주문 중단')
    usd_rows = [r for r in cash_data.get('result_list', []) if r.get('crnc_code') == 'USD']
    if len(usd_rows) != 1:
        sys.exit('USD 주문가능금액을 유일하게 확인하지 못했습니다.')
    available = Decimal(str(usd_rows[0]['fc_ord_alowa']))
    if available <= 0:
        sys.exit('USD 주문가능금액이 없습니다.')
    print(f'USD 주문가능금액: ${available:,.2f}')

    print('\n호가 조회 중...')
    book = json.loads(run_cli(['overseas', 'orderbooks', 'list', '--exchange', exchange,
                               '--code', ticker, '--profile', PROFILE, '--format', 'json']))
    if book.get('return_code') != 0 or book.get('stk_cd', '').upper() != ticker:
        sys.exit('호가 조회 실패 또는 종목 불일치: 주문 중단')
    # Kiwoom prices can have a sign encoding price movement. Treat as provisional only.
    ask = abs(Decimal(str(book['sel_1bid'])))
    bid = abs(Decimal(str(book['buy_1bid'])))
    if ask <= 0 or bid <= 0 or ask < bid:
        sys.exit('호가 비정상: 주문 중단')
    quote_date = str(book.get('dt', ''))
    ny_date = now.strftime('%Y%m%d')
    if quote_date != ny_date:
        sys.exit(f'호가 날짜가 오늘이 아닙니다 ({quote_date} != {ny_date}). 주문 중단')
    # bid_tm timezone is undocumented; cannot treat the quote as verified live.
    reserve = (ask * qty * BUFFER).quantize(Decimal('0.01'))
    print(f'매도1호가(잠정): ${ask} / 매수1호가(잠정): ${bid}')
    print(f'수량: {qty}주 / 5% 여유를 둔 참고금액: ${reserve}')
    if reserve > available:
        sys.exit('참고금액이 주문가능금액보다 큽니다. 주문 중단')

    print('\n종목별 주문가능수량 조회 중...')
    quantity_data = json.loads(run_cli(['overseas', 'orders', 'orderable-quantity',
                                        '--exchange', exchange, '--code', ticker,
                                        '--price', str(ask), '--profile', PROFILE,
                                        '--format', 'json']))
    # Field mapping is intentionally not guessed. Display redacted metadata for review.
    if isinstance(quantity_data, dict):
        print('주문가능수량 조회 응답 (계좌번호 등은 공유 전에 삭제하세요):')
        print(json.dumps(quantity_data, ensure_ascii=False, indent=2))
    else:
        sys.exit('주문가능수량 응답 형식이 예상과 다릅니다.')
    print('\n※ 주문가능수량 필드 및 휴장일/호가 시각 검증이 완료되지 않았습니다.')
    print('※ 실주문은 비활성화 상태입니다. --confirm 옵션은 절대 사용하지 않습니다.')
    print('1. 미전송 주문 미리보기 / 2. 취소')
    choice = input('선택 (1/2): ').strip()
    if choice != '1':
        print('취소했습니다. 주문하지 않았습니다.')
        return
    preview = ['overseas', 'orders', 'buy', '--exchange', exchange, '--code', ticker,
               '--qty', str(qty), '--order-type', 'market', '--profile', PROFILE,
               '--format', 'json']
    print('미전송 주문 미리보기 결과:')
    print(run_cli(preview))
    print('실제 매수 주문은 전송되지 않았습니다.')


if __name__ == '__main__':
    try:
        main()
    except (RuntimeError, KeyboardInterrupt) as exc:
        sys.exit(f'안전 중단: {exc}')
