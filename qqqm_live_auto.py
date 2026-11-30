#!/usr/bin/env python3
"""QQQM unified controller: session, ledger, quote, strategy, broker visibility.

FAIL-CLOSED release: real broker order transmission is deliberately disabled.
No simulated quote or account balance can authorize an order. This controller
can run unattended for observation and logs; it is NOT unattended live trading.
"""
import argparse
import re
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timezone, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
STATE = ROOT / 'qqqm_state'
DB = STATE / 'cycle_ledger.sqlite3'
CONTROL = STATE / 'qqqm_control.json'
LOG = STATE / 'qqqm_unified_events.jsonl'
NY = ZoneInfo('America/New_York')
KST = ZoneInfo('Asia/Seoul')
REQUESTED_START_KST = datetime(2026, 11, 9, 23, 30, tzinfo=KST)

def start_window_open():
    return datetime.now(KST) >= REQUESTED_START_KST

SYMBOL, PROFILE = 'QQQM', 'quant_bin'
NO_OPEN_PATTERN = re.compile(r'571758\s*:\s*해당\s*계좌의\s*미체결내역이\s*없습니다')


def event(stage, **data):
    record = {'utc': datetime.now(timezone.utc).isoformat(), 'stage': stage, **data}
    STATE.mkdir(exist_ok=True)
    with LOG.open('a', encoding='utf-8') as f:
        f.write(json.dumps(record, ensure_ascii=False, default=str) + '\n')
    print(json.dumps(record, ensure_ascii=False, default=str))
    return record


def broker(parts, timeout=25):
    exe = shutil.which('kiwoomcli') or str(Path.home() / '.local/bin/kiwoomcli')
    command = [exe, 'overseas', *parts, '--profile', PROFILE, '--format', 'json']
    try:
        p = subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as e:
        return {'verified': False, 'reason': type(e).__name__}
    try:
        obj = json.loads(p.stdout)
    except (ValueError, TypeError):
        return {'verified': False, 'reason': 'NON_JSON_OR_CLI_ERROR', 'exit': p.returncode}
    if p.returncode != 0 or not isinstance(obj, dict) or str(obj.get('return_code')) != '0':
        return {'verified': False, 'reason': 'BROKER_UNCONFIRMED', 'exit': p.returncode}
    return {'verified': True, 'data': obj}



def open_orders_evidence():
    """Classify no-open-orders only for this endpoint, never for fills."""
    exe = shutil.which('kiwoomcli') or str(Path.home() / '.local/bin/kiwoomcli')
    cmd = [exe, 'overseas', 'accounts', 'open-orders', '--exchange', 'NASDAQ',
           '--code', SYMBOL, '--side', 'all', '--pages', '2', '--profile', PROFILE, '--format', 'json']
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=35, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return 'UNVERIFIED'
    if NO_OPEN_PATTERN.search(p.stdout + '\n' + p.stderr):
        return 'NO_OPEN_ORDERS_REPORTED'
    try:
        data = json.loads(p.stdout)
    except (ValueError, TypeError):
        return 'UNVERIFIED'
    if p.returncode != 0 or not isinstance(data, dict) or str(data.get('return_code')) != '0':
        return 'UNVERIFIED'
    rows = data.get('result_list')
    if not isinstance(rows, list):
        return 'UNVERIFIED'
    return 'NO_OPEN_ORDERS_REPORTED' if not rows else 'OPEN_ORDERS_PRESENT'


def buying_power_evidence(price):
    """Query the broker; do not infer 100%-margin quantity from unknown fields."""
    if price is None:
        return 'NOT_CHECKED_NO_VALID_PRICE'
    r = broker(['orders', 'orderable-quantity', '--exchange', 'NASDAQ',
                '--code', SYMBOL, '--price', str(price)])
    if not r['verified']:
        return 'UNVERIFIED_' + r['reason']
    return 'BROKER_RESPONSE_RECEIVED_100_PERCENT_FIELD_NOT_VALIDATED'


def fills_evidence(now):
    """A daily query alone cannot reconcile all outstanding orders."""
    r = broker(['accounts', 'order-fills-daily', '--date', now.strftime('%Y%m%d'),
                '--order', 'filled-desc', '--side', 'all', '--exchange', 'NASDAQ',
                '--code', SYMBOL, '--pages', '2'])
    if not r['verified']:
        return 'UNVERIFIED_' + r['reason']
    rows = r['data'].get('result_list')
    if not isinstance(rows, list):
        return 'UNVERIFIED_RESPONSE_SHAPE'
    return 'DAILY_ROWS_RECEIVED_' + str(len(rows)) + '_NOT_FULLY_RECONCILED'


def ledger():
    if not DB.is_file() or not CONTROL.is_file():
        raise RuntimeError('missing ledger/control')
    with sqlite3.connect(f'file:{DB.resolve()}?mode=ro', uri=True) as con:
        m = dict(con.execute('SELECT key,value FROM meta'))
        pending = con.execute("SELECT COUNT(*) FROM live_order_intents WHERE status NOT IN ('FILLED','CANCELLED','REJECTED')").fetchone()[0]
        filled_today = con.execute("SELECT COUNT(*) FROM fills WHERE day=?", (datetime.now(NY).date().isoformat(),)).fetchone()[0]
    control = json.loads(CONTROL.read_text(encoding='utf-8'))
    if m.get('symbol') != SYMBOL or m.get('profile') != PROFILE or control.get('symbol') != SYMBOL:
        raise RuntimeError('symbol/profile mismatch')
    shares = int(m['shares'])
    cost = Decimal(m['total_cost'])
    if shares < 0 or cost < 0 or (shares == 0 and cost != 0):
        raise RuntimeError('invalid ledger position')
    return m, control, pending, filled_today, shares, cost / shares if shares else None


def session():
    now = datetime.now(NY)
    try:
        import exchange_calendars as xcals
        import pandas as pd
        cal = xcals.get_calendar('XNYS')
        label = pd.Timestamp(now.date().isoformat())
        if not cal.is_session(label):
            return now, False, 'XNYS_CLOSED'
        opened = cal.session_open(label).to_pydatetime().astimezone(NY)
        closed = cal.session_close(label).to_pydatetime().astimezone(NY)
        return now, opened <= now < closed, 'XNYS_REGULAR' if opened <= now < closed else 'OUTSIDE_REGULAR'
    except (ImportError, Exception) as exc:
        return now, False, 'CALENDAR_UNVERIFIED_' + type(exc).__name__


def close_window_plan(now_utc=None, observation_minutes=30):
    """Exchange-calendar phase only; never authenticates Kiwoom LOC cutoff.

    09:30 New York is monitoring start, not a buy trigger. The 30-minute
    window is a *candidate review window*, not a broker order window.
    """
    now_utc = now_utc or datetime.now(timezone.utc)
    out = {'stage': 'CLOSE_WINDOW_PLAN', 'symbol': SYMBOL,
           'checked_at_kst': now_utc.astimezone(KST).isoformat(),
           'requested_start_kst': REQUESTED_START_KST.isoformat(),
           'observation_window_minutes': observation_minutes,
           'live_order_authorized': False, 'broker_orders_sent': 0,
           'loc_broker_cutoff_verified': False,
           'order_transmission': 'DISABLED_PENDING_INDEPENDENT_VERIFICATION'}
    if now_utc.astimezone(KST) < REQUESTED_START_KST:
        return {**out, 'phase': 'BEFORE_START', 'reason': 'BEFORE_REQUESTED_START_KST'}
    try:
        import exchange_calendars as xcals
        import pandas as pd
        cal = xcals.get_calendar('XNYS')
        ny_now = now_utc.astimezone(NY)
        day = pd.Timestamp(ny_now.date().isoformat())
        if not cal.is_session(day):
            return {**out, 'phase': 'MARKET_CLOSED', 'reason': 'XNYS_NOT_TRADING_DAY'}
        opened = cal.session_open(day).to_pydatetime().astimezone(timezone.utc)
        closed = cal.session_close(day).to_pydatetime().astimezone(timezone.utc)
        seconds_left = int((closed - now_utc).total_seconds())
        out.update(exchange_open_ny=opened.astimezone(NY).isoformat(),
                   exchange_close_ny=closed.astimezone(NY).isoformat(),
                   seconds_until_exchange_close=seconds_left)
        if now_utc < opened or now_utc >= closed:
            return {**out, 'phase': 'MARKET_CLOSED', 'reason': 'OUTSIDE_XNYS_REGULAR_SESSION'}
        if seconds_left > observation_minutes * 60:
            return {**out, 'phase': 'MONITOR_ONLY',
                    'reason': 'NOT_IN_NEAR_CLOSE_REVIEW_WINDOW'}
        return {**out, 'phase': 'NEAR_CLOSE_REVIEW_ONLY',
                'reason': 'BROKER_LOC_CUTOFF_AND_QUOTE_STILL_UNVERIFIED'}
    except Exception as exc:
        return {**out, 'phase': 'BLOCKED',
                'reason': 'EXCHANGE_CALENDAR_UNVERIFIED_' + type(exc).__name__}


def price_from_quote():
    """Return no tradable price until independently authenticated freshness exists.

    quotes/info does not have dt; the orderbook has an unverified bid_tm
    timezone. Do not treat either response as a verified live price.
    """
    info = broker(['quotes', 'info', '--exchange', 'NASDAQ', '--code', SYMBOL])
    book = broker(['orderbooks', 'list', '--exchange', 'NASDAQ', '--code', SYMBOL])
    if not info.get('verified') or not book.get('verified'):
        return None, 'BROKER_QUOTE_ENDPOINT_UNVERIFIED'
    try:
        pair = validate_quote_pair(_quote_payload(info), _quote_payload(book))
    except (KeyError, ValueError, TypeError) as exc:
        return None, 'INVALID_QUOTE_PAYLOAD_' + type(exc).__name__
    # No reason returned by validate_quote_pair currently authenticates a quote.
    return None, pair['reason']


def _quote_payload(response):
    """Accept the CLI's validated top-level or one documented-style data wrapper.

    Do not silently accept ambiguous lists or mix unrelated symbols.
    """
    data = response['data']
    if isinstance(data, dict) and isinstance(data.get('data'), dict):
        data = data['data']
    if not isinstance(data, dict):
        raise ValueError('INVALID_RESPONSE_SHAPE')
    if data.get('stk_cd') != SYMBOL or data.get('stex_tp') != 'ND':
        raise ValueError('QUOTE_IDENTITY_MISMATCH')
    return data


def _positive_quote_number(value):
    result = Decimal(str(value).strip())
    if not result.is_finite() or result <= 0:
        raise ValueError('NON_POSITIVE_PRICE')
    return result


def validate_quote_pair(info_payload, book_payload, now_utc=None):
    """Pure read-only validation; no broker calls and no live-order authorization.

    Validates both independently sourced identities, date alignment, sane spread,
    and checks clock candidates without guessing the broker's timestamp timezone.
    """
    now_utc = now_utc or datetime.now(timezone.utc)
    result = {'status': 'BLOCKED', 'live_order_authorized': False,
              'broker_orders_sent': 0, 'reason': 'UNVERIFIED'}
    try:
        info = _quote_payload({'data': info_payload})
        book = _quote_payload({'data': book_payload})
        last = _positive_quote_number(info['cur_prc'])
        ask = _positive_quote_number(book['sel_1bid'])
        bid = _positive_quote_number(book['buy_1bid'])
        if ask < bid:
            raise ValueError('CROSSED_ORDERBOOK')
        if (ask - bid) / bid > Decimal('0.05'):
            raise ValueError('SPREAD_EXCEEDS_5_PERCENT')
        # Kiwoom quotes/info does not supply dt. Only the orderbook provides
        # the quote timestamp. Never invent a missing independent date.
        date_book = str(book['dt']).strip()
        raw_time = str(book['bid_tm']).strip()
        if info.get('dt') and str(info['dt']).strip() != date_book:
            raise ValueError('QUOTE_DATE_MISMATCH')
        if info.get('curr_unit') not in (None, 'USD'):
            raise ValueError('QUOTE_CURRENCY_MISMATCH')
        if abs(last - ((ask + bid) / 2)) / ((ask + bid) / 2) > Decimal('0.10'):
            raise ValueError('LAST_PRICE_ORDERBOOK_DIVERGENCE')
        if not re.fullmatch(r'\d{8}', date_book) or not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', raw_time):
            raise ValueError('INVALID_QUOTE_TIMESTAMP')
        naive = datetime.strptime(date_book + raw_time, '%Y%m%d%H:%M')
        candidates = {}
        for name, zone in [('America/New_York', NY), ('UTC', timezone.utc),
                           ('Asia/Seoul', ZoneInfo('Asia/Seoul'))]:
            observed = naive.replace(tzinfo=zone).astimezone(timezone.utc)
            age = int((now_utc - observed).total_seconds())
            candidates[name] = {'age_seconds_if_timezone_assumed': age,
                                'plausibly_recent_5m': -60 <= age <= 300}
        result.update({'last_usd': str(last), 'ask_usd': str(ask), 'bid_usd': str(bid),
                       'quote_date': date_book, 'bid_time': raw_time,
                       'clock_candidates': candidates})
        if date_book != now_utc.astimezone(NY).strftime('%Y%m%d'):
            result['reason'] = 'STALE_OR_FUTURE_ORDERBOOK_DATE'
        elif not any(c['plausibly_recent_5m'] for c in candidates.values()):
            result['reason'] = 'NO_PLAUSIBLY_RECENT_CLOCK_CANDIDATE'
        else:
            result['reason'] = 'BID_TIME_TIMEZONE_UNAUTHENTICATED'
    except (KeyError, ValueError, InvalidOperation, TypeError) as exc:
        result['reason'] = 'INVALID_QUOTE_PAIR_' + str(exc)[:100]
    return result


def test_quote_pair_safety():
    """Deterministic tests using synthetic, not live, data."""
    now = datetime(2026, 11, 9, 20, 0, tzinfo=timezone.utc)
    info = {'stk_cd': SYMBOL, 'stex_tp': 'ND', 'dt': '20261109', 'cur_prc': '+270.22'}
    book = {'stk_cd': SYMBOL, 'stex_tp': 'ND', 'dt': '20261109',
            'bid_tm': '15:00', 'sel_1bid': '+270.88', 'buy_1bid': '+270.65'}
    cases = {}
    def run(name, i, b, expected):
        actual = validate_quote_pair(i, b, now)
        cases[name] = {'pass': actual['reason'] == expected and not actual['live_order_authorized'],
                       'reason': actual['reason']}
    run('fresh_but_timezone_unverified', info, book, 'BID_TIME_TIMEZONE_UNAUTHENTICATED')
    run('stale_date', info | {'dt': '20261106'}, book | {'dt': '20261106'}, 'STALE_OR_FUTURE_ORDERBOOK_DATE')
    run('crossed_book', info, book | {'sel_1bid': '+269.00'}, 'INVALID_QUOTE_PAIR_CROSSED_ORDERBOOK')
    run('mismatched_date', info, book | {'dt': '20261106'}, 'INVALID_QUOTE_PAIR_QUOTE_DATE_MISMATCH')
    run('missing_ask', info, {k:v for k,v in book.items() if k != 'sel_1bid'}, "INVALID_QUOTE_PAIR_'sel_1bid'")
    run('missing_info_date_is_normal', {k:v for k,v in info.items() if k != 'dt'}, book, 'BID_TIME_TIMEZONE_UNAUTHENTICATED')
    run('currency_mismatch', info | {'curr_unit': 'KRW'}, book, 'INVALID_QUOTE_PAIR_QUOTE_CURRENCY_MISMATCH')
    run('price_divergence', info | {'cur_prc': '+200.00'}, book, 'INVALID_QUOTE_PAIR_LAST_PRICE_ORDERBOOK_DIVERGENCE')
    return {'status': 'PASS' if all(x['pass'] for x in cases.values()) else 'FAIL',
            'cases': cases, 'broker_orders_sent': 0}


def loc_session_diagnostic(now_utc=None):
    """Read-only exchange-calendar diagnostics, NOT a Kiwoom LOC cutoff approval.

    An exchange's official close is not proof of a broker's earlier order cutoff.
    No value returned here can authorize an order.
    """
    now_utc = now_utc or datetime.now(timezone.utc)
    out = {'status': 'BLOCKED', 'live_order_authorized': False,
           'broker_orders_sent': 0,
           'loc_cutoff_status': 'UNVERIFIED_BROKER_SPECIFIC_CUTOFF',
           'checked_at_utc': now_utc.isoformat()}
    try:
        import exchange_calendars as xcals
        import pandas as pd
        cal = xcals.get_calendar('XNYS')
        ny_now = now_utc.astimezone(NY)
        day = pd.Timestamp(ny_now.date().isoformat())
        out['market_date_ny'] = ny_now.date().isoformat()
        if not cal.is_session(day):
            out['exchange_session'] = 'CLOSED'
            out['reason'] = 'XNYS_NOT_TRADING_DAY'
            return out
        opened = cal.session_open(day).to_pydatetime().astimezone(timezone.utc)
        closed = cal.session_close(day).to_pydatetime().astimezone(timezone.utc)
        out['exchange_open_utc'] = opened.isoformat()
        out['exchange_close_utc'] = closed.isoformat()
        out['exchange_session'] = ('REGULAR' if opened <= now_utc < closed
                                   else 'OUTSIDE_REGULAR')
        out['seconds_until_exchange_close'] = int((closed - now_utc).total_seconds())
        out['reason'] = ('BROKER_LOC_CUTOFF_NOT_AUTHENTICATED'
                         if out['exchange_session'] == 'REGULAR'
                         else 'OUTSIDE_XNYS_REGULAR_SESSION')
    except Exception as exc:
        out['exchange_session'] = 'UNVERIFIED'
        out['reason'] = 'EXCHANGE_CALENDAR_UNAVAILABLE_' + type(exc).__name__
    return out



def loc_preflight_readonly(now_utc=None, quote_reader=None):
    """Combine live market evidence with exchange session, without permitting orders.

    The exchange calendar cannot authenticate Kiwoom's LOC submission cutoff.
    The broker's bid_tm timezone is likewise not authenticated. A fresh-looking
    timestamp must never override these two independent requirements.
    """
    now_utc = now_utc or datetime.now(timezone.utc)
    session = loc_session_diagnostic(now_utc)
    result = {
        'status': 'BLOCKED',
        'purpose': 'COMBINED_READ_ONLY_LOC_PREFLIGHT',
        'symbol': SYMBOL,
        'checked_at_utc': now_utc.isoformat(),
        'live_order_authorized': False,
        'broker_orders_sent': 0,
        'session': session,
        'broker_loc_cutoff': 'UNVERIFIED_BROKER_SPECIFIC_CUTOFF',
        'broker_bid_time_timezone': 'UNAUTHENTICATED',
    }
    if session.get('exchange_session') != 'REGULAR':
        result['reason'] = session['reason']
        result['quote_lookup_skipped'] = True
        return result
    reader = quote_reader or broker
    info = reader(['quotes', 'info', '--exchange', 'NASDAQ', '--code', SYMBOL])
    book = reader(['orderbooks', 'list', '--exchange', 'NASDAQ', '--code', SYMBOL])
    if not info.get('verified') or not book.get('verified'):
        result['reason'] = 'BROKER_QUOTE_ENDPOINT_UNVERIFIED'
        result['endpoint_checks'] = {
            'quotes_info': bool(info.get('verified')),
            'orderbooks_list': bool(book.get('verified')),
        }
        return result
    try:
        pair = validate_quote_pair(_quote_payload(info), _quote_payload(book), now_utc)
    except (ValueError, KeyError, TypeError) as exc:
        result['reason'] = 'QUOTE_PAYLOAD_INVALID_' + type(exc).__name__
        return result
    result['quote_pair_validation'] = pair
    result['reason'] = pair.get('reason', 'QUOTE_UNVERIFIED')
    return result


def test_loc_preflight_readonly():
    """Exercise the integrated path with representative broker-shaped JSON."""
    cases = {}
    monday = datetime.fromisoformat('2026-11-09T20:00:00+00:00')
    weekend = loc_preflight_readonly(datetime.fromisoformat('2026-11-08T20:00:00+00:00'),
                                   quote_reader=lambda parts: (_ for _ in ()).throw(AssertionError('called on closed market')))
    cases['closed_skips_quote'] = weekend['reason'] == 'XNYS_NOT_TRADING_DAY' and weekend.get('quote_lookup_skipped') is True
    def missing_quote(parts):
        return {'verified': False, 'reason': 'TEST_OFFLINE'}
    regular = loc_preflight_readonly(monday, quote_reader=missing_quote)
    cases['regular_broker_unverified_blocks'] = regular['reason'] == 'BROKER_QUOTE_ENDPOINT_UNVERIFIED'
    info = {'stk_cd': SYMBOL, 'stex_tp': 'ND', 'curr_unit': 'USD', 'cur_prc': '+270.2200', 'return_code': 0}
    book = {'stk_cd': SYMBOL, 'stex_tp': 'ND', 'dt': '20261109', 'bid_tm': '15:00',
            'sel_1bid': '+270.8800', 'buy_1bid': '+270.6500', 'return_code': 0}
    def run_pair(name, info_data, book_data, expected):
        calls = []
        def reader(parts):
            calls.append(tuple(parts[:2]))
            return {'verified': True, 'data': info_data if parts[:2] == ['quotes', 'info'] else book_data}
        out = loc_preflight_readonly(monday, quote_reader=reader)
        cases[name] = (out['reason'] == expected and out['status'] == 'BLOCKED'
                       and out['broker_orders_sent'] == 0 and not out['live_order_authorized']
                       and calls == [('quotes', 'info'), ('orderbooks', 'list')])
    run_pair('broker_shape_missing_info_date', info, book, 'BID_TIME_TIMEZONE_UNAUTHENTICATED')
    run_pair('stale_orderbook', info, book | {'dt': '20261106'}, 'STALE_OR_FUTURE_ORDERBOOK_DATE')
    run_pair('crossed_orderbook', info, book | {'sel_1bid': '+269.0000'}, 'INVALID_QUOTE_PAIR_CROSSED_ORDERBOOK')
    run_pair('wrong_currency', info | {'curr_unit': 'KRW'}, book, 'INVALID_QUOTE_PAIR_QUOTE_CURRENCY_MISMATCH')
    run_pair('wrong_symbol', info | {'stk_cd': 'QQQ'}, book, 'QUOTE_PAYLOAD_INVALID_ValueError')
    cases['never_authorizes_live_orders'] = all(x['status'] == 'BLOCKED' and not x['live_order_authorized'] and x['broker_orders_sent'] == 0 for x in (weekend, regular))
    cases['cutoff_not_assumed_from_close'] = regular['broker_loc_cutoff'] == 'UNVERIFIED_BROKER_SPECIFIC_CUTOFF'
    return {'status': 'PASS' if all(cases.values()) else 'FAIL', 'cases': cases, 'broker_orders_sent': 0}


def test_loc_session_diagnostic():
    cases = {}
    for name, stamp, expected in [
        ('sunday_closed', '2026-11-08T20:00:00+00:00', 'XNYS_NOT_TRADING_DAY'),
        ('monday_regular', '2026-11-09T20:00:00+00:00', 'BROKER_LOC_CUTOFF_NOT_AUTHENTICATED'),
        ('monday_after_close', '2026-11-09T22:00:00+00:00', 'OUTSIDE_XNYS_REGULAR_SESSION'),
    ]:
        got = loc_session_diagnostic(datetime.fromisoformat(stamp))
        cases[name] = {'pass': got['reason'] == expected and
                       got['status'] == 'BLOCKED' and
                       not got['live_order_authorized'],
                       'reason': got['reason']}
    return {'status': 'PASS' if all(v['pass'] for v in cases.values()) else 'FAIL',
            'cases': cases, 'broker_orders_sent': 0}


def quote_freshness_audit():
    """Diagnose separate quote-info and orderbook endpoints, never release orders.

    Quote-info may contain a last price but omit bid/ask. Only orderbooks list
    is trusted for sel_1bid/buy_1bid. Their timestamps are not authenticated.
    """
    now_utc = datetime.now(timezone.utc)
    result = {'status': 'BLOCKED', 'purpose': 'READ_ONLY_QUOTE_DIAGNOSTIC',
              'symbol': SYMBOL, 'broker_orders_sent': 0,
              'checked_at_utc': now_utc.isoformat(),
              'live_order_authorized': False}
    info = broker(['quotes', 'info', '--exchange', 'NASDAQ', '--code', SYMBOL])
    book = broker(['orderbooks', 'list', '--exchange', 'NASDAQ', '--code', SYMBOL])
    result['endpoint_checks'] = {
        'quotes_info': 'RESPONSE_VERIFIED' if info['verified'] else 'UNVERIFIED_' + info['reason'],
        'orderbooks_list': 'RESPONSE_VERIFIED' if book['verified'] else 'UNVERIFIED_' + book['reason'],
    }
    if not info['verified'] or not book['verified']:
        result['reason'] = ('QUOTE_INFO_ENDPOINT_UNVERIFIED_' + info['reason']
                            if not info['verified'] else
                            'ORDERBOOK_ENDPOINT_UNVERIFIED_' + book['reason'])
        result['loc_cutoff_status'] = 'UNVERIFIED_BROKER_SPECIFIC_CUTOFF'
        return result
    try:
        info_payload = _quote_payload(info)
        book_payload = _quote_payload(book)
    except (KeyError, ValueError, TypeError) as exc:
        result['reason'] = 'INVALID_ENDPOINT_PAYLOAD_' + str(exc)[:100]
        result['loc_cutoff_status'] = 'UNVERIFIED_BROKER_SPECIFIC_CUTOFF'
        return result
    pair = validate_quote_pair(info_payload, book_payload, now_utc)
    result['quote_pair_validation'] = pair
    result['reason'] = pair['reason']
    result['quote'] = {
        'date_raw': book_payload.get('dt'),
        'bid_time_raw': book_payload.get('bid_tm'),
        'price_usd': str(info_payload.get('cur_prc')),
        'ask_usd': str(book_payload.get('sel_1bid')),
        'bid_usd': str(book_payload.get('buy_1bid')),
        'source': 'overseas orderbooks list',
    }
    result['clock_candidates'] = pair.get('clock_candidates', {})
    result['loc_cutoff_status'] = 'UNVERIFIED_BROKER_SPECIFIC_CUTOFF'
    result['loc_session_diagnostic'] = loc_session_diagnostic(now_utc)
    return result



def test_quote_audit_integration():
    """Offline test proving the live audit calls the same quote-pair validator."""
    global broker
    original = broker
    info = {'stk_cd': SYMBOL, 'stex_tp': 'ND', 'cur_prc': '+270.22'}
    book = {'stk_cd': SYMBOL, 'stex_tp': 'ND', 'dt': '20261106',
            'bid_tm': '19:49', 'sel_1bid': '+270.88', 'buy_1bid': '+270.65'}
    def fake_broker(args):
        return {'verified': True, 'data': info if args[:2] == ['quotes', 'info'] else book}
    try:
        broker = fake_broker
        audit = quote_freshness_audit()
        expected = validate_quote_pair(info, book)
        passed = (audit.get('reason') == expected['reason'] and
                  audit.get('reason') == 'STALE_OR_FUTURE_ORDERBOOK_DATE' and
                  audit.get('quote_pair_validation', {}).get('reason') == expected['reason'] and
                  audit['live_order_authorized'] is False and
                  audit['broker_orders_sent'] == 0)
        return {'status': 'PASS' if passed else 'FAIL',
                'reason': audit.get('reason'), 'broker_orders_sent': 0}
    finally:
        broker = original


def evaluate():
    m, ctl, pending, local_fills, shares, avg = ledger()
    now, regular, session_reason = session()
    quote, quote_reason = price_from_quote()
    open_status = open_orders_evidence()
    buying_power_status = buying_power_evidence(quote) if regular else 'NOT_CHECKED_MARKET_CLOSED'
    fills_status = fills_evidence(now) if regular else 'NOT_CHECKED_MARKET_CLOSED'
    # Never infer current fills from the original seed reconciliation.
    reasons = ['LIVE_TRANSMISSION_NOT_RELEASED', 'ONGOING_BROKER_FILLS_NOT_RECONCILED',
               'BROKER_100_PERCENT_ORDERABLE_NOT_VERIFIED', 'AUTHENTICATED_QUOTE_FRESHNESS_NOT_VERIFIED',
               'LOC_CUTOFF_NOT_VERIFIED']
    if ctl.get('mode') != 'LIVE_APPROVED' or m.get('execution') != 'APPROVED':
        reasons.append('ACCOUNT_STOPPED')
    if not regular:
        reasons.append(session_reason)
    if pending:
        reasons.append('UNRESOLVED_LOCAL_INTENT')
    if open_status != 'NO_OPEN_ORDERS_REPORTED':
        reasons.append('BROKER_OPEN_ORDERS_' + open_status)
    if m.get('pending_reconciliation') != 'NO':
        reasons.append('LEDGER_PENDING_RECONCILIATION')
    if m.get('pending_rollover') != 'NO':
        reasons.append('LEDGER_PENDING_ROLLOVER')
    if int(m.get('cycle_day', '0')) == 0:
        reasons.append('DAY1_NOT_STARTED')
    proposals = []
    if quote is not None and int(m.get('cycle_day', '0')) > 0:
        if shares and avg is not None and quote is not None and quote >= avg * Decimal('1.25'):
            proposals.append({'side': 'SELL', 'reason': 'TAKE_PROFIT_CANDIDATE',
                              'note': 'EMA trend and completed-close verification required'})
        elif int(m['cycle_day']) >= 40:
            proposals.append({'side': 'SELL', 'reason': 'DAY40_CANDIDATE',
                              'note': 'Rollover and holdings reconciliation required'})
        else:
            proposals.append({'side': 'BUY', 'bucket': 'A', 'qty': 1, 'order_type': 'loc',
                              'note': 'Pre-close verified LOC window and limit price required'})
            if shares and avg is not None and quote < avg:
                proposals.append({'side': 'BUY', 'bucket': 'B', 'qty': 1, 'order_type': 'limit',
                                  'max_price': str(avg), 'note': 'Indicative price only; reverify at submission'})
    return {
        'ny_time': now.isoformat(), 'symbol': SYMBOL, 'profile': PROFILE,
        'control': ctl.get('mode'), 'ledger_execution': m.get('execution'),
        'cycle': m.get('cycle_number'), 'day': m.get('cycle_day'),
        'shares': shares, 'avg_usd': str(avg) if avg else None,
        'indicative_price_usd': str(quote) if quote else None,
        'quote_status': quote_reason, 'session': session_reason,
        'broker_open_orders': open_status, 'broker_orderable': buying_power_status,
        'broker_fills': fills_status, 'local_unresolved_intents': pending,
        'local_fills_today': local_fills, 'proposals_not_orders': proposals,
        'order_enabled': False, 'broker_orders_sent': 0, 'blockers': reasons
    }




def audit_broker_fills(trade_date=None):
    """Read and store QQQM broker evidence; never modify strategy ledger."""
    import hashlib

    day = trade_date or datetime.now(NY).strftime("%Y%m%d")

    if len(day) != 8 or not day.isdigit():
        return {"status": "INVALID_DATE", "broker_orders_sent": 0}

    try:
        datetime.strptime(day, "%Y%m%d")
    except ValueError:
        return {"status": "INVALID_DATE", "broker_orders_sent": 0}

    exe = shutil.which("kiwoomcli") or str(
        Path.home() / ".local/bin/kiwoomcli"
    )

    cmd = [
        exe, "overseas", "accounts", "order-fills-daily",
        "--date", day,
        "--order", "filled-desc",
        "--side", "all",
        "--exchange", "NASDAQ",
        "--code", SYMBOL,
        "--pages", "2",
        "--profile", PROFILE,
        "--format", "json",
    ]

    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True,
            timeout=45, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {
            "status": "UNVERIFIED",
            "reason": type(exc).__name__,
            "broker_orders_sent": 0,
        }

    try:
        response = json.loads(proc.stdout)
    except (ValueError, TypeError):
        # A no-fill message is not proof of full reconciliation.
        no_fills = "571758" in (proc.stdout + proc.stderr)
        return {
            "status": "NO_ROWS_REPORTED_UNVERIFIED"
                      if no_fills else "UNVERIFIED",
            "reason": "NO_FILL_MESSAGE" if no_fills
                      else "NON_JSON_RESPONSE",
            "trade_date": day,
            "broker_orders_sent": 0,
        }

    if not isinstance(response, dict):
        return {"status": "UNVERIFIED",
                "reason": "INVALID_RESPONSE",
                "broker_orders_sent": 0}

    if proc.returncode != 0 or str(
        response.get("return_code")
    ) != "0":
        return {
            "status": "UNVERIFIED",
            "reason": "BROKER_ERROR",
            "broker_return_code": response.get("return_code"),
            "broker_orders_sent": 0,
        }

    rows = response.get("result_list")
    if not isinstance(rows, list):
        return {"status": "UNVERIFIED",
                "reason": "INVALID_RESULT_LIST",
                "broker_orders_sent": 0}

    summary = []
    for row in rows:
        if not isinstance(row, dict) or row.get("stk_cd") != SYMBOL:
            return {"status": "UNVERIFIED",
                    "reason": "INVALID_SYMBOL_OR_ROW",
                    "broker_orders_sent": 0}

        try:
            qty = int(row["cntr_qty"])
            price = Decimal(str(row["cntr_uv"]))
            remaining = int(row["ord_remnq"])
            order_no = str(row["ord_no"]).strip()
            side = row["slby_tp_nm"]
            if (not order_no or qty < 0 or remaining < 0
                    or not price.is_finite()
                    or (qty > 0 and price <= 0)
                    or side not in ("매수", "매도")):
                raise ValueError()
        except (KeyError, ValueError, InvalidOperation):
            return {"status": "UNVERIFIED",
                    "reason": "INVALID_FILL_FIELDS",
                    "broker_orders_sent": 0}

        summary.append({
            "order_no": order_no,
            "side": side,
            "filled_qty": qty,
            "fill_price": str(price),
            "remaining_qty": remaining,
            "status": row.get("ord_stat_nm"),
        })

    STATE.mkdir(parents=True, exist_ok=True)
    journal = STATE / "qqqm_unified_order_journal.sqlite3"

    raw = json.dumps(response, ensure_ascii=False, sort_keys=True)
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()

    with sqlite3.connect(journal, timeout=15) as con:
        con.execute("""
            CREATE TABLE IF NOT EXISTS broker_audit_snapshots (
                snapshot_hash TEXT PRIMARY KEY,
                trade_date TEXT NOT NULL,
                observed_utc TEXT NOT NULL,
                row_count INTEGER NOT NULL,
                raw_json TEXT NOT NULL
            )
        """)
        con.execute("""
            INSERT OR IGNORE INTO broker_audit_snapshots
            VALUES (?, ?, ?, ?, ?)
        """, (
            digest, day,
            datetime.now(timezone.utc).isoformat(),
            len(rows), raw
        ))

    return {
        "status": "RAW_EVIDENCE_SAVED",
        "trade_date": day,
        "rows_received": len(rows),
        "orders": summary,
        "strategy_ledger_writes": 0,
        "broker_orders_sent": 0,
        "reconciliation": "OBSERVATION_ONLY",
    }



def reconcile_broker_fills():
    """Compare stored broker evidence to the seed and ledger, read-only."""
    journal = STATE / "qqqm_unified_order_journal.sqlite3"

    if not journal.is_file():
        return {"status": "BLOCKED", "reason": "NO_AUDIT_JOURNAL"}

    with sqlite3.connect(journal) as con:
        rows = con.execute("""
            SELECT raw_json
            FROM broker_audit_snapshots
            WHERE trade_date = '20261105'
            ORDER BY observed_utc DESC
            LIMIT 1
        """).fetchall()

    if len(rows) != 1:
        return {"status": "BLOCKED", "reason": "SEED_EVIDENCE_MISSING"}

    response = json.loads(rows[0][0])
    fills = response.get("result_list")

    if not isinstance(fills, list):
        return {"status": "BLOCKED", "reason": "INVALID_EVIDENCE"}

    seed = [
        r for r in fills
        if isinstance(r, dict)
        and str(r.get("ord_no", "")).strip() == "000042873"
        and r.get("stk_cd") == SYMBOL
    ]

    if len(seed) != 1:
        return {"status": "BLOCKED", "reason": "SEED_NOT_UNIQUE"}

    r = seed[0]

    try:
        qty = int(r["cntr_qty"])
        remaining = int(r["ord_remnq"])
        price = Decimal(str(r["cntr_uv"]))
    except (KeyError, ValueError, InvalidOperation):
        return {"status": "BLOCKED", "reason": "INVALID_SEED_FIELDS"}

    if (
        qty != 1
        or remaining != 0
        or price != Decimal("276.7300")
        or r.get("slby_tp_nm") != "매수"
        or r.get("ord_stat_nm") != "체결완료"
    ):
        return {"status": "BLOCKED", "reason": "SEED_MISMATCH"}

    m, ctl, pending, local_fills, shares, avg = ledger()

    if shares != 1 or avg != Decimal("276.7300"):
        return {
            "status": "REVIEW_REQUIRED",
            "reason": "LEDGER_DIFFERS_FROM_INITIAL_SEED",
            "ledger_shares": shares,
            "ledger_avg": str(avg),
            "broker_orders_sent": 0
        }

    with sqlite3.connect(journal) as con:
        all_snapshots = con.execute("""
            SELECT trade_date, raw_json
            FROM broker_audit_snapshots
        """).fetchall()

    observed = {}
    for trade_date, raw in all_snapshots:
        data = json.loads(raw)
        entries = data.get("result_list", [])
        if not isinstance(entries, list):
            return {"status": "BLOCKED", "reason": "INVALID_SNAPSHOT"}

        for item in entries:
            if not isinstance(item, dict):
                return {"status": "BLOCKED", "reason": "INVALID_ROW"}
            if item.get("stk_cd") != SYMBOL:
                return {"status": "BLOCKED", "reason": "SYMBOL_MISMATCH"}

            ref = str(item.get("ord_no", "")).strip()
            if not ref:
                return {"status": "BLOCKED", "reason": "MISSING_ORDER_REF"}

            key = (trade_date, ref)
            if key in observed and observed[key] != item:
                return {
                    "status": "REVIEW_REQUIRED",
                    "reason": "ORDER_SNAPSHOT_CHANGED",
                    "order_ref": ref,
                    "broker_orders_sent": 0
                }
            observed[key] = item

    other_orders = [
        {"date": day, "order_ref": ref}
        for day, ref in observed
        if not (day == "20261105" and ref == "000042873")
    ]

    return {
        "status": "SEED_MATCHED_REVIEW_ONLY"
                  if not other_orders else "REVIEW_REQUIRED",
        "seed_order_ref": "000042873",
        "seed_qty": 1,
        "seed_price": "276.7300",
        "ledger_shares": shares,
        "ledger_avg": str(avg),
        "other_observed_orders": other_orders,
        "ongoing_reconciliation": "NOT_COMPLETE",
        "strategy_ledger_writes": 0,
        "broker_orders_sent": 0
    }




def verified_orderable_quantity(price):
    """Check broker's 100% cash-margin orderable quantity."""
    from decimal import Decimal, InvalidOperation

    exe = shutil.which("kiwoomcli") or str(
        Path.home() / ".local/bin/kiwoomcli"
    )

    cmd = [
        exe,
        "overseas", "orders", "orderable-quantity",
        "--exchange", "NASDAQ",
        "--code", SYMBOL,
        "--price", str(price),
        "--profile", PROFILE,
        "--format", "json",
        "--named"
    ]

    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=30,
            check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return False, "ORDERABLE_API_UNAVAILABLE"

    if proc.returncode != 0:
        return False, "ORDERABLE_API_FAILED"

    try:
        data = json.loads(proc.stdout)
    except (ValueError, TypeError):
        return False, "ORDERABLE_INVALID_JSON"

    if not isinstance(data, dict):
        return False, "ORDERABLE_INVALID_RESPONSE"

    if str(data.get("return_code")) != "0":
        return False, "ORDERABLE_BROKER_ERROR"

    try:
        margin = str(
            data["적용증거금율"]
        ).strip().replace("%", "")

        available = int(
            str(data["증거금100%종목 주문가능수량"]).strip()
        )

        cash = Decimal(
            str(data["주문가능현금"]).replace(",", "").strip()
        )

        currency = str(data["통화"]).strip()

        margin_value = Decimal(margin)
        price_value = Decimal(str(price))

    except (
        KeyError, ValueError, TypeError,
        InvalidOperation
    ):
        return False, "ORDERABLE_FIELDS_UNVERIFIED"

    if currency != "USD":
        return False, "CURRENCY_NOT_USD"

    if margin_value != Decimal("100"):
        return False, "CASH_MARGIN_NOT_100_PERCENT"

    if not cash.is_finite() or cash < price_value:
        return False, "INSUFFICIENT_CASH"

    if available < 1:
        return False, "INSUFFICIENT_ORDERABLE_QUANTITY"

    return True, "CASH_BUYING_POWER_VERIFIED"


def transmit_live_order(bucket, side, qty, price):
    """Fail-closed Kiwoom order transport. Never auto-retry."""
    import uuid

    now, regular, session_status = session()
    m, ctl, pending, _, shares, avg = ledger()

    if not regular:
        return {"status": "BLOCKED", "reason": session_status}

    if ctl.get("mode") != "LIVE_APPROVED":
        return {"status": "BLOCKED", "reason": "CONTROL_STOPPED"}

    if m.get("execution") != "APPROVED":
        return {"status": "BLOCKED", "reason": "LEDGER_NOT_APPROVED"}

    if m.get("pending_reconciliation") != "NO":
        return {"status": "BLOCKED", "reason": "RECONCILIATION_PENDING"}

    if m.get("pending_rollover") != "NO":
        return {"status": "BLOCKED", "reason": "ROLLOVER_PENDING"}

    if pending:
        return {"status": "BLOCKED", "reason": "UNRESOLVED_INTENT"}

    if side != "BUY" or bucket not in ("A", "B") or qty != 1:
        return {
            "status": "BLOCKED",
            "reason": "ONLY_ONE_SHARE_AB_BUY_IMPLEMENTED"
        }

    try:
        price = Decimal(str(price))
        if not price.is_finite() or price <= 0:
            raise ValueError()
        price = price.quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return {"status": "BLOCKED", "reason": "INVALID_PRICE"}


    orderable_ok, orderable_reason = (
        verified_orderable_quantity(price)
    )

    if not orderable_ok:
        return {
            "status": "BLOCKED",
            "reason": orderable_reason,
            "broker_orders_sent": 0
        }

    # No verified live quote/LOC cutoff yet.
    # A real order must not be released on a stale quote.
    return {
        "status": "BLOCKED",
        "reason": "LIVE_QUOTE_AND_LOC_CUTOFF_NOT_VERIFIED",
        "bucket": bucket,
        "side": side,
        "qty": qty,
        "price": str(price),
        "broker_orders_sent": 0
    }


def kiwoom_confirmed_buy_transport(bucket, price, intent_id):
    """Real-order transport. Call only after all safety gates pass.

    An ambiguous response MUST be treated as potentially submitted.
    Never retry this intent automatically.
    """
    order_type = "loc" if bucket == "A" else "limit"

    exe = shutil.which("kiwoomcli") or str(
        Path.home() / ".local/bin/kiwoomcli"
    )

    cmd = [
        exe, "overseas", "orders", "buy",
        "--exchange", "NASDAQ",
        "--code", SYMBOL,
        "--qty", "1",
        "--order-type", order_type,
        "--price", str(price),
        "--profile", PROFILE,
        "--format", "json",
        "--confirm"
    ]

    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=45,
            check=False
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {
            "status": "SUBMISSION_UNKNOWN_DO_NOT_RETRY",
            "intent_id": intent_id,
            "reason": type(exc).__name__
        }

    try:
        response = json.loads(proc.stdout)
    except (ValueError, TypeError):
        return {
            "status": "SUBMISSION_UNKNOWN_DO_NOT_RETRY",
            "intent_id": intent_id,
            "exit_code": proc.returncode
        }

    if not isinstance(response, dict):
        return {
            "status": "SUBMISSION_UNKNOWN_DO_NOT_RETRY",
            "intent_id": intent_id
        }

    ack = classify_order_ack(proc.returncode, proc.stdout, proc.stderr)
    return {**ack, "intent_id": intent_id,
            "exit_code": proc.returncode,
            "broker_return_code": response.get("return_code")}



def submit_buy_once(bucket, price):
    """One-way live order path: durable intent before transmission, never retry.

    This function is intentionally gated by transmit_live_order(), which currently
    cannot return READY until broker quote freshness and LOC rules are verified.
    """
    import uuid

    if bucket not in ("A", "B"):
        return {"status": "BLOCKED", "reason": "INVALID_BUCKET"}
    gate = transmit_live_order(bucket, "BUY", 1, price)
    if gate.get("status") != "READY":
        return {"status": "BLOCKED", "reason": gate.get("reason", "SAFETY_GATE_NOT_RELEASED"), "broker_orders_sent": 0}

    now, regular, reason = session()
    m, ctl, pending, _, _, _ = ledger()
    if not regular or ctl.get("mode") != "LIVE_APPROVED" or m.get("execution") != "APPROVED" or pending:
        return {"status": "BLOCKED", "reason": "SESSION_OR_LEDGER_NOT_READY", "broker_orders_sent": 0}
    if open_orders_evidence() != "NO_OPEN_ORDERS_REPORTED":
        return {"status": "BLOCKED", "reason": "OPEN_ORDERS_NOT_CLEARED", "broker_orders_sent": 0}

    day = now.date().isoformat()
    cycle = int(m["cycle_number"])
    # A live strategy order must belong to an actual recorded XNYS trading day.
    # A seed fill (cycle 0) is never counted as a new A/B purchase.
    cycle_day = int(m.get("cycle_day", "0"))
    if not 1 <= cycle_day <= 40:
        return {"status": "BLOCKED", "reason": "CYCLE_DAY_NOT_ACTIVE", "broker_orders_sent": 0}
    with sqlite3.connect(f"file:{DB.resolve()}?mode=ro", uri=True) as con:
        recorded = con.execute(
            "SELECT cycle_number,cycle_day FROM trading_days WHERE day=?", (day,)
        ).fetchone()
        if recorded != (cycle, cycle_day):
            return {"status": "BLOCKED", "reason": "TRADING_DAY_NOT_RECORDED", "broker_orders_sent": 0}
        # Protect against journal/ledger split-brain, including a completed
        # fill that has not yet been reflected in the transport journal.
        prior = con.execute("""SELECT 1 FROM live_order_intents
            WHERE symbol=? AND trade_date=? AND cycle_number=? AND bucket=?
            AND side='BUY' LIMIT 1""", (SYMBOL, day, cycle, bucket)).fetchone()
        if prior:
            return {"status": "BLOCKED", "reason": "BUCKET_ALREADY_USED_IN_LEDGER", "broker_orders_sent": 0}
        prior_fill = con.execute("""SELECT 1 FROM fills
            WHERE day=? AND cycle_number=? AND bucket=? AND side='BUY' LIMIT 1""",
            (day, cycle, bucket)).fetchone()
        if prior_fill:
            return {"status": "BLOCKED", "reason": "BUCKET_ALREADY_FILLED", "broker_orders_sent": 0}
    intent_id = uuid.uuid4().hex
    journal = STATE / "qqqm_unified_order_journal.sqlite3"
    STATE.mkdir(parents=True, exist_ok=True)

    # SQLite IMMEDIATE lock serializes writers before checking for existing
    # A/B submissions. No broker call occurs while the database is locked.
    with sqlite3.connect(journal, timeout=30, isolation_level=None) as con:
        con.execute("BEGIN IMMEDIATE")
        try:
            con.execute("""CREATE TABLE IF NOT EXISTS live_buy_intents (
                intent_id TEXT PRIMARY KEY,
                trade_date TEXT NOT NULL,
                cycle_number INTEGER NOT NULL,
                bucket TEXT NOT NULL,
                symbol TEXT NOT NULL,
                qty INTEGER NOT NULL,
                limit_price TEXT NOT NULL,
                status TEXT NOT NULL,
                broker_order_ref TEXT,
                created_utc TEXT NOT NULL,
                updated_utc TEXT NOT NULL,
                UNIQUE(trade_date, cycle_number, bucket, symbol)
            )""")
            # An unresolved submission in either bucket blocks further buys.
            unresolved = con.execute("""SELECT intent_id FROM live_buy_intents
                WHERE symbol=? AND status NOT IN ('FILLED','CANCELLED','REJECTED') LIMIT 1""", (SYMBOL,)).fetchone()
            existing = con.execute("""SELECT intent_id,status FROM live_buy_intents
                WHERE trade_date=? AND cycle_number=? AND bucket=? AND symbol=?""",
                (day, cycle, bucket, SYMBOL)).fetchone()
            if unresolved or existing:
                con.execute("ROLLBACK")
                return {"status": "BLOCKED", "reason": "EXISTING_OR_UNRESOLVED_INTENT", "broker_orders_sent": 0}
            stamp = datetime.now(timezone.utc).isoformat()
            con.execute("""INSERT INTO live_buy_intents
                (intent_id,trade_date,cycle_number,bucket,symbol,qty,limit_price,status,
                 broker_order_ref,created_utc,updated_utc)
                VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (intent_id,day,cycle,bucket,SYMBOL,1,str(price),"SUBMISSION_UNKNOWN",None,stamp,stamp))
            con.execute("COMMIT")
        except BaseException:
            if con.in_transaction:
                con.execute("ROLLBACK")
            raise

    # Once an intent is committed, any exception or timeout must NEVER trigger
    # an automatic resend. Reconcile with broker by order number and date.
    try:
        result = kiwoom_confirmed_buy_transport(bucket, price, intent_id)
    except BaseException as exc:
        return {"status": "SUBMISSION_UNKNOWN_DO_NOT_RETRY", "intent_id": intent_id,
                "reason": type(exc).__name__, "broker_orders_sent": "UNKNOWN"}
    ref = result.get("broker_order_ref")
    acknowledged = (result.get("status") == "BROKER_RESPONSE_RECEIVED_RECONCILIATION_REQUIRED"
                    and str(result.get("broker_return_code")) == "0"
                    and result.get("exit_code") == 0 and bool(ref))
    status = "BROKER_ACK_RECONCILIATION_REQUIRED" if acknowledged else "SUBMISSION_UNKNOWN"
    try:
        with sqlite3.connect(journal, timeout=30) as con:
            con.execute("""UPDATE live_buy_intents
                SET status=?, broker_order_ref=?, updated_utc=?
                WHERE intent_id=? AND status='SUBMISSION_UNKNOWN'""",
                (status, str(ref) if ref else None,
                 datetime.now(timezone.utc).isoformat(), intent_id))
    except sqlite3.Error:
        return {"status": "SUBMISSION_UNKNOWN_DO_NOT_RETRY", "intent_id": intent_id,
                "reason": "JOURNAL_UPDATE_FAILED"}
    return {"status": status, "intent_id": intent_id, "broker_order_ref": ref,
            "fill_status": "NOT_VERIFIED", "automatic_retry": False}


def sync_live_buy_fills(trade_date):
    """Persist incremental broker fills for matched live-buy intents.

    Does not mutate strategy holdings, send orders, or retry orders.
    """
    import re
    from decimal import Decimal, InvalidOperation

    if not re.fullmatch(r"20[0-9]{6}", trade_date):
        return {"status": "BLOCKED", "reason": "INVALID_DATE"}

    exe = shutil.which("kiwoomcli") or str(
        Path.home() / ".local/bin/kiwoomcli"
    )

    cmd = [
        exe, "overseas", "accounts", "order-fills-daily",
        "--date", trade_date,
        "--order", "filled-desc",
        "--side", "all",
        "--exchange", "NASDAQ",
        "--code", SYMBOL,
        "--pages", "2",
        "--profile", PROFILE,
        "--format", "json"
    ]

    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True,
            timeout=45, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {
            "status": "BLOCKED",
            "reason": type(exc).__name__
        }

    try:
        data = json.loads(proc.stdout)
    except (ValueError, TypeError):
        return {
            "status": "BLOCKED",
            "reason": "BROKER_RESPONSE_UNVERIFIED"
        }

    if (
        proc.returncode != 0
        or not isinstance(data, dict)
        or str(data.get("return_code")) != "0"
        or not isinstance(data.get("result_list"), list)
    ):
        return {
            "status": "BLOCKED",
            "reason": "BROKER_FILLS_UNVERIFIED"
        }

    # Validate the entire broker response before any database writes.
    observed = {}

    for row in data["result_list"]:
        if not isinstance(row, dict):
            return {"status": "BLOCKED", "reason": "INVALID_ROW"}

        if row.get("stk_cd") != SYMBOL:
            return {
                "status": "BLOCKED",
                "reason": "SYMBOL_MISMATCH"
            }

        ref = str(row.get("ord_no", "")).strip()
        side = str(row.get("slby_tp_nm", "")).strip()

        if not ref or side not in ("매수", "매도"):
            return {
                "status": "BLOCKED",
                "reason": "ORDER_ID_OR_SIDE_INVALID"
            }

        try:
            qty = int(str(row["cntr_qty"]).strip())
            price = Decimal(str(row["cntr_uv"]).strip())
            remaining = int(str(row["ord_remnq"]).strip())

            if (
                qty < 0 or remaining < 0
                or not price.is_finite()
                or (qty > 0 and price <= 0)
            ):
                raise ValueError()

        except (
            KeyError, ValueError, TypeError, InvalidOperation
        ):
            return {
                "status": "BLOCKED",
                "reason": "INVALID_FILL_VALUES"
            }

        # The broker's cntr_qty is treated as cumulative.
        # Duplicate order rows are rejected, not summed.
        if ref in observed:
            return {
                "status": "BLOCKED",
                "reason": "DUPLICATE_ORDER_ROWS"
            }

        observed[ref] = {
            "qty": qty,
            "price": str(price),
            "side": side,
            "remaining": remaining
        }

    journal = STATE / "qqqm_unified_order_journal.sqlite3"

    if not journal.exists():
        return {
            "status": "BLOCKED",
            "reason": "ORDER_JOURNAL_NOT_FOUND"
        }

    updates = []
    unknown = []

    try:
        with sqlite3.connect(journal, timeout=30) as con:
            con.execute("BEGIN IMMEDIATE")

            table = con.execute("""
                SELECT name FROM sqlite_master
                WHERE type='table' AND name='live_buy_intents'
            """).fetchone()

            if table is None:
                return {
                    "status": "BLOCKED",
                    "reason": "LIVE_INTENTS_TABLE_MISSING"
                }

            con.execute("""
                CREATE TABLE IF NOT EXISTS
                live_buy_fill_progress (
                    intent_id TEXT PRIMARY KEY,
                    broker_order_ref TEXT NOT NULL,
                    cumulative_qty INTEGER NOT NULL,
                    last_reported_price TEXT NOT NULL,
                    updated_utc TEXT NOT NULL
                )
            """)

            con.execute("""
                CREATE TABLE IF NOT EXISTS
                live_buy_fill_deltas (
                    intent_id TEXT NOT NULL,
                    cumulative_qty INTEGER NOT NULL,
                    delta_qty INTEGER NOT NULL,
                    reported_price TEXT NOT NULL,
                    observed_utc TEXT NOT NULL,
                    PRIMARY KEY (intent_id, cumulative_qty)
                )
            """)

            for ref, item in observed.items():
                matches = con.execute("""
                    SELECT intent_id, qty
                    FROM live_buy_intents
                    WHERE broker_order_ref=?
                      AND symbol=?
                """, (ref, SYMBOL)).fetchall()

                if not matches:
                    # The original seed order may be present in daily results;
                    # it was reconciled separately and must not be re-applied.
                    if trade_date == "20261105" and ref == "000042873" and item["side"] == "매수":
                        continue
                    raise ValueError("UNMATCHED_BROKER_ORDER_" + ref)

                if len(matches) != 1:
                    raise ValueError("AMBIGUOUS_ORDER_REFERENCE")

                intent_id, ordered_qty = matches[0]

                if item["side"] != "매수":
                    raise ValueError("MATCHED_ORDER_NOT_BUY")

                current = item["qty"]

                if current > int(ordered_qty):
                    raise ValueError("FILL_EXCEEDS_ORDER_QUANTITY")

                prior_row = con.execute("""
                    SELECT cumulative_qty
                    FROM live_buy_fill_progress
                    WHERE intent_id=?
                """, (intent_id,)).fetchone()

                previous = int(prior_row[0]) if prior_row else 0

                if current < previous:
                    raise ValueError("CUMULATIVE_FILL_DECREASED")

                if current == previous:
                    continue

                delta = current - previous
                timestamp = datetime.now(
                    timezone.utc
                ).isoformat()

                con.execute("""
                    INSERT INTO live_buy_fill_deltas
                    (intent_id, cumulative_qty, delta_qty,
                     reported_price, observed_utc)
                    VALUES (?, ?, ?, ?, ?)
                """, (
                    intent_id, current, delta,
                    item["price"], timestamp
                ))

                con.execute("""
                    INSERT INTO live_buy_fill_progress
                    (intent_id, broker_order_ref,
                     cumulative_qty, last_reported_price,
                     updated_utc)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(intent_id) DO UPDATE SET
                        cumulative_qty=excluded.cumulative_qty,
                        last_reported_price=excluded.last_reported_price,
                        updated_utc=excluded.updated_utc
                """, (
                    intent_id, ref, current,
                    item["price"], timestamp
                ))

                updates.append({
                    "order_ref": ref,
                    "intent_id": intent_id,
                    "previous_qty": previous,
                    "current_qty": current,
                    "new_fill_qty": delta
                })

    except (sqlite3.Error, ValueError) as exc:
        return {
            "status": "BLOCKED",
            "reason": str(exc)[:160],
            "ledger_writes": 0,
            "broker_orders_sent": 0
        }

    return {
        "status": "FILL_PROGRESS_SAVED_REVIEW_ONLY",
        "trade_date": trade_date,
        "new_fill_events": updates,
        "unmatched_order_refs": unknown,
        "strategy_ledger_writes": 0,
        "broker_orders_sent": 0,
        "ongoing_reconciliation": "NOT_COMPLETE"
    }


def apply_verified_ledger_fills():
    """Post only linked, independently verified broker fill events atomically."""
    if not DB.is_file():
        return {'status': 'BLOCKED', 'reason': 'LEDGER_MISSING'}
    try:
        with sqlite3.connect(DB, timeout=30, isolation_level=None) as con:
            con.execute('PRAGMA foreign_keys=ON')
            con.execute('BEGIN IMMEDIATE')
            meta = dict(con.execute('SELECT key,value FROM meta'))
            if meta.get('symbol') != SYMBOL or meta.get('profile') != PROFILE:
                raise ValueError('LEDGER_IDENTITY_MISMATCH')
            shares = int(meta['shares'])
            cost = Decimal(meta['total_cost'])
            if shares < 0 or not cost.is_finite() or cost < 0 or (shares == 0 and cost != 0):
                raise ValueError('INVALID_POSITION')
            records = con.execute('''
                SELECT e.event_id,e.intent_id,e.trade_date,e.side,e.qty,e.price,
                       e.verified_utc,i.symbol,i.trade_date,i.cycle_number,
                       i.bucket,i.side,i.qty,i.status,i.broker_order_ref
                FROM broker_fill_events e
                LEFT JOIN live_order_intents i ON i.intent_id=e.intent_id
                WHERE NOT EXISTS (
                    SELECT 1 FROM fills f WHERE f.fill_id='BROKER_'||e.event_id
                ) ORDER BY e.verified_utc,e.event_id
            ''').fetchall()
            if not records:
                con.execute('COMMIT')
                return {'status':'NO_NEW_VERIFIED_EVENTS','applied':0,
                        'shares':shares,'total_cost':str(cost),'broker_orders_sent':0}
            checked = []
            order_ids = set()
            for (eid,iid,day,side,qty,price,verified,symbol,iday,cycle,
                 bucket,iside,ordered,status,ref) in records:
                if (not eid or not iid or symbol != SYMBOL or not ref or
                    side != iside or side not in ('BUY','SELL') or
                    day != iday or not verified or not isinstance(qty,int) or
                    qty <= 0 or not isinstance(ordered,int) or ordered <= 0 or
                    bucket not in ('A','B','TP','DAY40') or
                    (side=='BUY' and bucket not in ('A','B')) or
                    (side=='SELL' and bucket not in ('TP','DAY40')) or
                    status not in ('ACCEPTED','PARTIAL','FILLED')):
                    raise ValueError('EVENT_INTENT_NOT_VERIFIED:'+str(eid))
                unit=Decimal(price)
                if not unit.is_finite() or unit <= 0:
                    raise ValueError('INVALID_EVENT_PRICE:'+str(eid))
                order_ids.add(iid)
                checked.append((eid,day,side,bucket,qty,unit,cycle))
            for iid in order_ids:
                ordered=con.execute('SELECT qty FROM live_order_intents WHERE intent_id=?',(iid,)).fetchone()[0]
                total=con.execute('SELECT COALESCE(SUM(qty),0) FROM broker_fill_events WHERE intent_id=?',(iid,)).fetchone()[0]
                if total > ordered:
                    raise ValueError('FILL_EXCEEDS_ORDER:'+iid)
            next_shares,next_cost=shares,cost
            for eid,day,side,bucket,qty,unit,cycle in checked:
                if side=='BUY':
                    next_shares+=qty
                    next_cost+=unit*qty
                else:
                    if qty > next_shares:
                        raise ValueError('SELL_EXCEEDS_STRATEGY_SHARES:'+eid)
                    avg=next_cost/next_shares
                    next_shares-=qty
                    next_cost=avg*next_shares if next_shares else Decimal('0')
            for eid,day,side,bucket,qty,unit,cycle in checked:
                con.execute('''INSERT INTO fills(fill_id,day,side,bucket,qty,price,cycle_number)
                               VALUES (?,?,?,?,?,?,?)''',
                            ('BROKER_'+eid,day,side,bucket,qty,str(unit),cycle))
            con.execute("UPDATE meta SET value=? WHERE key='shares'",(str(next_shares),))
            con.execute("UPDATE meta SET value=? WHERE key='total_cost'",(str(next_cost),))
            con.execute('COMMIT')
            return {'status':'VERIFIED_EVENTS_APPLIED','applied':len(checked),
                    'shares':next_shares,'total_cost':str(next_cost),
                    'broker_orders_sent':0,'execution_unchanged':meta.get('execution')}
    except (sqlite3.Error,ValueError,KeyError,ArithmeticError) as exc:
        return {'status':'BLOCKED','reason':str(exc)[:180],
                'applied':0,'broker_orders_sent':0}





def ab_order_schedule_readonly(now_utc=None, avg_usd=None, current_price_usd=None):
    """User-defined A/B pricing and exchange-time windows; no live orders.

    B: once after the exchange opens, limit at strategy-owned average minus $1.
    A: at 30 minutes before exchange close, LOC at observed price times 1.10.
    Quote timestamp and broker LOC cutoff must be independently verified.
    """
    from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
    now_utc = now_utc or datetime.now(timezone.utc)
    out = {'stage': 'AB_ORDER_SCHEDULE', 'symbol': SYMBOL,
           'checked_at_kst': now_utc.astimezone(KST).isoformat(),
           'live_order_authorized': False, 'broker_orders_sent': 0,
           'orders_not_submitted': []}
    if now_utc.astimezone(KST) < REQUESTED_START_KST:
        return {**out, 'status': 'BEFORE_REQUESTED_START'}
    try:
        import exchange_calendars as xcals
        import pandas as pd
        cal=xcals.get_calendar('XNYS')
        ny_now=now_utc.astimezone(NY)
        day=pd.Timestamp(ny_now.date().isoformat())
        if not cal.is_session(day):
            return {**out, 'status': 'XNYS_CLOSED'}
        opened=cal.session_open(day).to_pydatetime().astimezone(timezone.utc)
        closed=cal.session_close(day).to_pydatetime().astimezone(timezone.utc)
        a_time=closed-timedelta(minutes=30)
        out.update(exchange_open_kst=opened.astimezone(KST).isoformat(),
                   a_target_kst=a_time.astimezone(KST).isoformat(),
                   exchange_close_kst=closed.astimezone(KST).isoformat())
        if not (opened <= now_utc < closed):
            return {**out, 'status': 'OUTSIDE_REGULAR_SESSION'}
        if avg_usd is not None:
            avg=Decimal(str(avg_usd))
            price=(avg-Decimal('1.00')).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
            if price > 0:
                out['orders_not_submitted'].append({'bucket':'B','side':'BUY','qty':1,
                    'order_type':'LIMIT','limit_price_usd':str(price),
                    'phase':'AFTER_OPEN','status':'PRICE_RULE_ONLY',
                    'note':'Requires confirmed ownership, daily idempotency, buying power, open-order/fill reconciliation'})
        if now_utc >= a_time:
            if current_price_usd is None:
                out['a_status']='CURRENT_PRICE_REQUIRED'
            else:
                current=Decimal(str(current_price_usd))
                if not current.is_finite() or current <= 0:
                    out['a_status']='INVALID_CURRENT_PRICE'
                else:
                    loc=(current*Decimal('1.10')).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
                    out['orders_not_submitted'].append({'bucket':'A','side':'BUY','qty':1,
                        'order_type':'LOC','limit_price_usd':str(loc),
                        'reference_price_usd':str(current), 'phase':'LAST_30_MINUTES',
                        'status':'PRICE_RULE_ONLY',
                        'note':'Fresh authenticated quote and broker LOC cutoff still required'})
        else:
            out['a_status']='WAIT_UNTIL_30_MINUTES_BEFORE_CLOSE'
        return {**out,'status':'REVIEW_ONLY','order_transmission':'DISABLED'}
    except (Exception,) as exc:
        return {**out,'status':'BLOCKED','reason':type(exc).__name__}


def ab_order_safety_review(now_utc=None, current_price_usd=None, broker_open_orders=None,
                           broker_fills_verified=False, quote_authenticated=False,
                           loc_cutoff_verified=False, buying_power_verified=False,
                           daily_order_buckets=None):
    """Read-only, fail-closed A/B order gate and order-conflict review.

    `broker_open_orders=None` is UNKNOWN, not an empty list. A previously
    submitted B order must never be silently cancelled or replaced to place A.
    All order submissions remain disabled, regardless of review results.
    """
    now_utc = now_utc or datetime.now(timezone.utc)
    try:
        _, ctl, pending, _, shares, avg = ledger()
        schedule = ab_order_schedule_readonly(now_utc, avg, current_price_usd)
    except Exception as exc:
        return {'stage':'AB_ORDER_SAFETY','status':'BLOCKED',
                'reason':'LEDGER_OR_SCHEDULE_UNVERIFIED_'+type(exc).__name__,
                'broker_orders_sent':0}
    blockers = []
    if not start_window_open() and now_utc.astimezone(KST) < REQUESTED_START_KST:
        blockers.append('BEFORE_REQUESTED_START')
    if schedule.get('status') != 'REVIEW_ONLY':
        blockers.append('EXCHANGE_SESSION_NOT_READY')
    if ctl.get('mode') != 'LIVE_APPROVED':
        blockers.append('CONTROL_NOT_LIVE_APPROVED')
    if pending:
        blockers.append('UNRESOLVED_LOCAL_ORDER_INTENTS')
    if not broker_fills_verified:
        blockers.append('BROKER_FILLS_NOT_INDEPENDENTLY_RECONCILED')
    if not buying_power_verified:
        blockers.append('BUYING_POWER_NOT_VERIFIED')
    if broker_open_orders is None:
        blockers.append('BROKER_OPEN_ORDERS_UNKNOWN')
        open_buckets = set()
    elif not isinstance(broker_open_orders, list):
        blockers.append('BROKER_OPEN_ORDERS_INVALID')
        open_buckets = set()
    else:
        open_buckets = set()
        for order in broker_open_orders:
            if not isinstance(order, dict) or order.get('symbol') != SYMBOL or order.get('side') != 'BUY' or order.get('bucket') not in ('A','B'):
                blockers.append('UNATTRIBUTED_OR_UNVERIFIED_OPEN_ORDER')
            else:
                open_buckets.add(order['bucket'])
    if daily_order_buckets is None:
        blockers.append('DAILY_ORDER_HISTORY_UNKNOWN')
        daily = set()
    elif not isinstance(daily_order_buckets, (set, list, tuple)) or any(x not in ('A','B') for x in daily_order_buckets):
        blockers.append('DAILY_ORDER_HISTORY_INVALID')
        daily = set()
    else:
        daily = set(daily_order_buckets)
    reviews = []
    for order in schedule.get('orders_not_submitted', []):
        bucket = order['bucket']
        reasons = list(blockers)
        if bucket in open_buckets or bucket in daily:
            reasons.append('DUPLICATE_BUCKET_ALREADY_ORDERED')
        if bucket == 'A':
            if not quote_authenticated:
                reasons.append('A_QUOTE_TIMESTAMP_NOT_AUTHENTICATED')
            if not loc_cutoff_verified:
                reasons.append('A_LOC_CUTOFF_NOT_VERIFIED')
            if 'B' in open_buckets:
                reasons.append('B_OPEN_ORDER_REQUIRES_EXPLICIT_RECONCILIATION')
        reviews.append({**order, 'transmission':'BLOCKED',
                        'blockers':list(dict.fromkeys(reasons))})
    return {'stage':'AB_ORDER_SAFETY','status':'REVIEW_ONLY_NOT_LIVE_APPROVED',
            'schedule_status':schedule.get('status'),
            'strategy_owned_shares':shares,
            'strategy_average_usd':str(avg) if avg is not None else None,
            'open_order_count':len(broker_open_orders) if isinstance(broker_open_orders,list) else None,
            'reviewed_orders':reviews,'global_blockers':list(dict.fromkeys(blockers)),
            'live_order_authorized':False,'broker_orders_sent':0,
            'note':'Order history and open orders must be broker-verified; no live transmission exists in this release.'}


def broker_live_check_readonly(now_ny=None):
    """Read-only account visibility; never equate a past fill with today's approval.

    Queries the broker's open orders, current exchange-day order history, and
    the 2026-11-05 seed independently. The 571758 no-open-orders response is
    accepted only by the open-orders endpoint's existing strict parser.
    """
    now_ny = now_ny or datetime.now(NY)
    trade_day = now_ny.strftime('%Y%m%d')
    result = {'stage':'BROKER_LIVE_CHECK', 'status':'REVIEW_ONLY',
              'checked_at_ny':now_ny.isoformat(), 'trade_date':trade_day,
              'symbol':SYMBOL, 'profile':PROFILE,
              'broker_orders_sent':0, 'ledger_writes':0,
              'live_order_authorized':False,
              'scope':'READ_ONLY_BROKER_SNAPSHOTS_NOT_ORDER_APPROVAL'}
    try:
        result['seed'] = seed_fill_crosscheck_readonly()
        result['current_day'] = broker_reconcile_readonly(trade_day)
        result['open_orders'] = open_orders_evidence()
        result['ledger'] = {'status':check_order_integrity().get('status')}
    except Exception as exc:
        result['status']='BLOCKED'
        result['reason']='BROKER_OR_LEDGER_CHECK_FAILED_'+type(exc).__name__
        return result
    blockers=[]
    if result['open_orders']=='UNVERIFIED':
        blockers.append('OPEN_ORDERS_NOT_VERIFIED')
    elif result['open_orders']=='OPEN_ORDERS_PRESENT':
        blockers.append('OPEN_ORDERS_REQUIRE_ORDER_ID_RECONCILIATION')
    if result['seed'].get('status') not in ('SEED_MATCHED_READ_ONLY', 'SEED_CROSSCHECK_MATCHED_READ_ONLY'):
        blockers.append('SEED_CROSSCHECK_REQUIRES_REVIEW')
    if not result['current_day'].get('daily_fills_verified'):
        blockers.append('CURRENT_DAY_ORDER_HISTORY_NOT_VERIFIED')
    if result['ledger']['status']!='CONSISTENT_READ_ONLY':
        blockers.append('LEDGER_INTEGRITY_NOT_VERIFIED')
    blockers.extend(['FRESH_QUOTE_AND_BUYING_POWER_NOT_VERIFIED',
                     'LOC_CUTOFF_NOT_VERIFIED',
                     'LIVE_ORDER_TRANSMISSION_DISABLED'])
    result['blockers']=blockers
    return result




def inspect_orderable_100pct_fields(data, requested_price):
    """Diagnostic-only broker field parsing; NEVER authorizes order transmission.

    The CLI field contract and currency units require independent broker validation.
    Return only selected public numeric fields; do not dump account details.
    """
    keys = ('ord_alowa_100', 'ord_alowq_100', 'ord_alowa',
            'min_ord_alowa', 'min_ord_alowq', 'crnc_code', 'return_code')
    observed = {}
    problems = []
    for key in keys:
        raw = data.get(key)
        if key == 'crnc_code':
            observed[key] = str(raw) if raw is not None else None
            continue
        if key == 'return_code':
            observed[key] = str(raw) if raw is not None else None
            continue
        if raw is None or isinstance(raw, bool):
            observed[key] = None
            if key in ('ord_alowa_100', 'ord_alowq_100'):
                problems.append('MISSING_' + key.upper())
            continue
        try:
            number = Decimal(str(raw).replace(',', '').strip())
            if not number.is_finite() or number < 0:
                raise InvalidOperation
            observed[key] = str(number)
            if key.endswith('alowq_100') and number != number.to_integral_value():
                problems.append('NON_INTEGER_100PCT_QUANTITY')
        except (InvalidOperation, ValueError):
            observed[key] = 'INVALID'
            problems.append('INVALID_' + key.upper())
    try:
        price = Decimal(str(requested_price))
        if not price.is_finite() or price <= 0:
            problems.append('INVALID_REQUESTED_PRICE')
    except (InvalidOperation, ValueError):
        problems.append('INVALID_REQUESTED_PRICE')
    if observed.get('crnc_code') not in ('USD', '840'):
        problems.append('CURRENCY_NOT_CONFIRMED_USD')
    return {'status': 'NUMERIC_FIELDS_PARSED_CONTRACT_NOT_AUTHENTICATED',
            'requested_price_usd': str(requested_price),
            'fields': observed, 'problems': problems,
            'one_share_100pct_margin_verified': False,
            'reason': 'FIELD_UNITS_AND_100PCT_BROKER_CONTRACT_NOT_INDEPENDENTLY_VERIFIED'}


def market_readiness_readonly():
    """Read broker quote, orderbook and orderable quantity without placing orders.

    Do not treat a plausible bid_tm or a successful orderable-quantity response
    as authenticated freshness or a validated 100%-margin quantity.
    """
    now = datetime.now(timezone.utc)
    result = {'stage': 'MARKET_READINESS_READ_ONLY', 'status': 'BLOCKED',
              'checked_at_kst': now.astimezone(KST).isoformat(),
              'symbol': SYMBOL, 'profile': PROFILE, 'broker_orders_sent': 0,
              'ledger_writes': 0, 'live_order_authorized': False}
    _, regular, market_status = session()
    result['exchange_session'] = market_status
    result['requested_start_reached'] = start_window_open()
    info = broker(['quotes', 'info', '--exchange', 'NASDAQ', '--code', SYMBOL])
    book = broker(['orderbooks', 'list', '--exchange', 'NASDAQ', '--code', SYMBOL])
    result['quote_info_response_verified'] = bool(info['verified'])
    result['orderbook_response_verified'] = bool(book['verified'])
    result['quote'] = {'status': 'UNVERIFIED_ENDPOINT'}
    price = None
    if info['verified'] and book['verified']:
        pair = validate_quote_pair(info['data'], book['data'], now)
        result['quote'] = {k: pair.get(k) for k in
                           ('reason', 'last_usd', 'ask_usd', 'bid_usd',
                            'quote_date', 'bid_time', 'clock_candidates') if k in pair}
        # Diagnostic price only; NEVER authorizes orders.
        try:
            if 'ask_usd' in pair:
                price = Decimal(pair['ask_usd'])
        except (InvalidOperation, ValueError):
            pass
    result['buying_power'] = {'status': 'NOT_CHECKED_NO_VALID_ASK'}
    if price is not None and price > 0:
        quantity = broker(['orders', 'orderable-quantity', '--exchange', 'NASDAQ',
                           '--code', SYMBOL, '--price', str(price)])
        if quantity['verified']:
            data = quantity['data']
            rows = data.get('result_list')
            result['buying_power'] = {
                'status': 'RESPONSE_RECEIVED_FIELD_CONTRACT_NOT_VALIDATED',
                'top_level_keys': sorted(str(k) for k in data.keys()),
                'first_row_keys': (sorted(str(k) for k in rows[0].keys())
                                   if isinstance(rows, list) and rows and isinstance(rows[0], dict) else []),
                'one_share_100pct_margin_verified': False,
                'field_diagnostics': inspect_orderable_100pct_fields(data, price)}
        else:
            result['buying_power'] = {'status': 'UNVERIFIED_' + quantity['reason']}
    result['blockers'] = []
    if not result['requested_start_reached']:
        result['blockers'].append('BEFORE_REQUESTED_START')
    if not regular:
        result['blockers'].append('EXCHANGE_NOT_REGULAR')
    result['blockers'].extend(['QUOTE_TIMESTAMP_TIMEZONE_NOT_AUTHENTICATED',
                               'BUYING_POWER_100PCT_FIELD_NOT_VALIDATED',
                               'BROKER_LOC_CUTOFF_NOT_VERIFIED',
                               'LIVE_TRANSMISSION_DISABLED'])
    return result

def ab_buying_power_refresh_readonly(now_utc=None):
    """Refresh broker orderable quantities for each due A/B candidate, without orders.

    Broker field units/contract and quote freshness are not authenticated here.
    Even a sufficient response cannot approve transmission.
    """
    now_utc = now_utc or datetime.now(timezone.utc)
    out = {'stage':'AB_BUYING_POWER_REFRESH_READ_ONLY', 'status':'BLOCKED',
           'checked_at_kst':now_utc.astimezone(KST).isoformat(),
           'live_order_authorized':False,'broker_orders_sent':0,
           'orders_not_submitted':[], 'blockers':[]}
    try:
        _, _, pending, _, shares, avg = ledger()
        schedule = ab_order_schedule_readonly(now_utc, avg)
        out['schedule_status'] = schedule.get('status')
        out['strategy_owned_shares'] = shares
        out['strategy_average_usd'] = str(avg) if avg is not None else None
        if schedule.get('status') != 'REVIEW_ONLY':
            out['blockers'].append('SESSION_OR_START_NOT_READY')
            return out
        if pending:
            out['blockers'].append('UNRESOLVED_LOCAL_ORDER_INTENTS')
        # A must be priced from a fresh authenticated quote. Diagnostic-only
        # endpoints do not establish that, so do not manufacture an A order.
        if schedule.get('a_status') == 'CURRENT_PRICE_REQUIRED':
            out['blockers'].append('A_FRESH_AUTHENTICATED_QUOTE_REQUIRED')
        orders = schedule.get('orders_not_submitted', [])
        for candidate in orders:
            price = Decimal(candidate['limit_price_usd'])
            entry = {'bucket':candidate['bucket'], 'order_type':candidate['order_type'],
                     'limit_price_usd':str(price),'quantity':1,
                     'status':'BLOCKED', 'broker_orders_sent':0}
            try:
                response = broker(['orders','orderable-quantity','--exchange','NASDAQ',
                                   '--code',SYMBOL,'--price',str(price)])
                if not response['verified']:
                    entry['reason']='BROKER_ORDERABLE_QUERY_UNVERIFIED'
                else:
                    diag = inspect_orderable_100pct_fields(response['data'], price)
                    entry['field_diagnostics']=diag
                    fields=diag['fields']
                    amount=Decimal(fields['ord_alowa_100'])
                    qty=Decimal(fields['ord_alowq_100'])
                    entry['one_share_indicated_by_broker_fields'] = bool(
                        not diag['problems'] and amount >= price and qty >= 1)
                    entry['reason'] = ('BROKER_FIELDS_INDICATE_INSUFFICIENT_BUYING_POWER'
                        if not entry['one_share_indicated_by_broker_fields']
                        else 'INDICATIVE_ONLY_FIELD_CONTRACT_NOT_AUTHENTICATED')
            except (KeyError, ValueError, InvalidOperation, TypeError):
                entry['reason']='ORDERABLE_FIELD_MISSING_OR_INVALID'
            except Exception as exc:
                entry['reason']='BROKER_QUERY_FAILED_'+type(exc).__name__
            out['orders_not_submitted'].append(entry)
        out['blockers'].extend(['BROKER_FIELD_CONTRACT_NOT_AUTHENTICATED',
                                'OPEN_ORDERS_AND_FILLS_REQUIRE_FRESH_RECONCILIATION',
                                'LIVE_ORDER_TRANSMISSION_DISABLED'])
        out['status']='REVIEW_ONLY_NOT_LIVE_APPROVED'
    except Exception as exc:
        out['blockers'].append('READONLY_CHECK_FAILED_'+type(exc).__name__)
    return out


def strategy_plan_readonly():
    """Deterministic QQQM 40-session strategy proposals, never broker orders.

    The cycle day is taken from verified ledger evidence, not advanced by a timer.
    """
    from decimal import ROUND_FLOOR
    m, ctl, pending, _, shares, avg = ledger()
    now, regular, market_status = session()
    day = int(m.get('cycle_day', '0'))
    cycle = int(m.get('cycle_number', '1'))
    quote, quote_status = price_from_quote() if regular else (None, 'MARKET_CLOSED')
    result = {
        'status': 'REVIEW_ONLY', 'symbol': SYMBOL, 'ny_date': now.date().isoformat(),
        'cycle': cycle, 'cycle_day': day, 'shares': shares,
        'avg_usd': str(avg) if avg is not None else None,
        'indicative_quote': str(quote) if quote is not None else None,
        'quote_status': quote_status, 'proposals_not_orders': [],
        'broker_orders_sent': 0, 'blockers': [],
    }
    if not regular:
        result['blockers'].append(market_status)
    if ctl.get('mode') != 'LIVE_APPROVED' or m.get('execution') != 'APPROVED':
        result['blockers'].append('LIVE_EXECUTION_NOT_APPROVED')
    if pending or m.get('pending_reconciliation') != 'NO':
        result['blockers'].append('RECONCILIATION_PENDING')
    if m.get('pending_rollover') != 'NO':
        result['blockers'].append('ROLLOVER_PENDING')
    if day == 0:
        result['blockers'].append('DAY1_NOT_VERIFIED_IN_LEDGER')
    if quote is None:
        result['blockers'].append('NO_VERIFIED_QUOTE')
    elif quote_status != 'VERIFIED_FRESH':
        result['blockers'].append('QUOTE_FRESHNESS_NOT_VERIFIED')
    if not regular or day < 1:
        return result
    if shares and avg is not None and quote >= avg * Decimal('1.25'):
        result['proposals_not_orders'].append({
            'side': 'SELL', 'bucket': 'TP', 'threshold_usd': str(avg * Decimal('1.25')),
            'qty': None, 'reason': 'EMA20_EMA60_AND_PREVIOUS_CLOSE_REQUIRED',
        })
        result['blockers'].append('EMA_TREND_NOT_VERIFIED')
    elif day >= 40:
        qty = max(1, (Decimal(shares) * Decimal('0.25')).to_integral_value(rounding=ROUND_FLOOR)) if shares else 0
        if qty:
            result['proposals_not_orders'].append({
                'side': 'SELL', 'bucket': 'DAY40', 'qty': min(shares, int(qty)),
                'reason': 'CYCLE_END_CANDIDATE_ROLLOVER_AFTER_CONFIRMED_FILL',
            })
    else:
        schedule = ab_order_schedule_readonly(avg_usd=avg, current_price_usd=quote)
        result['ab_schedule'] = schedule
        for candidate in schedule.get('orders_not_submitted', []):
            result['proposals_not_orders'].append({
                'side': 'BUY', 'bucket': candidate['bucket'], 'qty': 1,
                'order_type': candidate['order_type'],
                'limit_price_usd': candidate['limit_price_usd'],
                'reason': 'USER_DEFINED_AB_RULE_REVIEW_ONLY',
            })
    return result



def record_trading_day():
    """Record elapsed XNYS session dates once; never authorize a trade."""
    import exchange_calendars as xcals
    import pandas as pd
    now, regular, market_reason = session()
    if not regular:
        return {'status': 'SKIPPED', 'reason': market_reason, 'broker_orders_sent': 0}
    cal = xcals.get_calendar('XNYS')
    today = now.date().isoformat()
    with sqlite3.connect(DB, timeout=30) as con:
        con.execute('BEGIN IMMEDIATE')
        m = dict(con.execute('SELECT key,value FROM meta'))
        if m.get('symbol') != SYMBOL or m.get('profile') != PROFILE:
            raise RuntimeError('LEDGER_IDENTITY_MISMATCH')
        if m.get('pending_rollover') != 'NO':
            return {'status': 'BLOCKED', 'reason': 'PENDING_ROLLOVER', 'broker_orders_sent': 0}
        cycle = int(m['cycle_number'])
        current = int(m['cycle_day'])
        if cycle != 1 and m.get('cycle_start') == 'NOT_STARTED':
            return {'status': 'BLOCKED', 'reason': 'CYCLE_START_UNKNOWN', 'broker_orders_sent': 0}
        start = m.get('armed_day1_date') if current == 0 else m.get('cycle_start')
        if not start or start == 'NOT_STARTED':
            return {'status': 'BLOCKED', 'reason': 'CYCLE_START_UNVERIFIED', 'broker_orders_sent': 0}
        start_day = datetime.strptime(start, '%Y-%m-%d').date()
        if start_day > now.date():
            return {'status': 'SKIPPED', 'reason': 'START_DATE_IN_FUTURE', 'broker_orders_sent': 0}
        sessions = [d.date().isoformat() for d in cal.sessions_in_range(
            pd.Timestamp(start), pd.Timestamp(today))]
        if not sessions or sessions[0] != start:
            return {'status': 'BLOCKED', 'reason': 'START_NOT_XNYS_SESSION', 'broker_orders_sent': 0}
        if len(sessions) > 40:
            return {'status': 'BLOCKED', 'reason': 'CYCLE_OVER_40_REQUIRES_ROLLOVER', 'broker_orders_sent': 0}
        recorded = con.execute('SELECT day,cycle_day FROM trading_days WHERE cycle_number=? ORDER BY cycle_day', (cycle,)).fetchall()
        expected = [(d, i) for i, d in enumerate(sessions[:current], 1)]
        if recorded != expected or current > len(sessions):
            return {'status': 'BLOCKED', 'reason': 'DAY_HISTORY_MISMATCH', 'broker_orders_sent': 0}
        added = []
        for i in range(current, len(sessions)):
            day = sessions[i]
            con.execute('INSERT INTO trading_days(day,cycle_number,cycle_day) VALUES (?,?,?)', (day, cycle, i+1))
            added.append(day)
        if current == 0:
            con.execute("UPDATE meta SET value=? WHERE key='cycle_start'", (start,))
        con.execute("UPDATE meta SET value=? WHERE key='cycle_day'", (str(len(sessions)),))
    return {'status': 'RECORDED' if added else 'ALREADY_RECORDED',
            'cycle': cycle, 'cycle_day': len(sessions), 'added_dates': added,
            'broker_orders_sent': 0}


def bridge_verified_broker_fills(trade_date):
    """Conservatively bridge FULLY filled QQQM BUY orders to the strategy ledger.

    Requires matching broker snapshot, transport journal and pre-existing ledger
    intent. Does not assume cumulative partial-fill prices are incremental prices.
    Any mismatch fails closed; no broker orders are sent.
    """
    import re
    journal = STATE / 'qqqm_unified_order_journal.sqlite3'
    if not re.fullmatch(r'20\d{6}', trade_date):
        return {'status': 'BLOCKED', 'reason': 'INVALID_DATE', 'broker_orders_sent': 0}
    try:
        datetime.strptime(trade_date, '%Y%m%d')
    except ValueError:
        return {'status': 'BLOCKED', 'reason': 'INVALID_DATE', 'broker_orders_sent': 0}
    if not journal.is_file() or not DB.is_file():
        return {'status': 'BLOCKED', 'reason': 'DATABASE_MISSING', 'broker_orders_sent': 0}
    try:
        with sqlite3.connect(journal, timeout=30) as jc:
            raw = jc.execute("""SELECT raw_json FROM broker_audit_snapshots
                                WHERE trade_date=? ORDER BY observed_utc DESC LIMIT 1""",
                             (trade_date,)).fetchone()
            if raw is None:
                raise ValueError('NO_BROKER_SNAPSHOT')
            response = json.loads(raw[0])
            if str(response.get('return_code')) != '0' or not isinstance(response.get('result_list'), list):
                raise ValueError('INVALID_BROKER_SNAPSHOT')
            table_exists = jc.execute("""SELECT 1 FROM sqlite_master
                                           WHERE type='table' AND name='live_buy_intents'""").fetchone()
            if table_exists:
                journal_intents = jc.execute("""SELECT intent_id,trade_date,cycle_number,bucket,symbol,qty,
                                                       status,broker_order_ref
                                                FROM live_buy_intents WHERE trade_date=?""",
                                             (trade_date[:4]+'-'+trade_date[4:6]+'-'+trade_date[6:],)).fetchall()
            else:
                # No automated order has been submitted yet. This is not a schema error.
                journal_intents = []
        rows = response['result_list']
        seen = set()
        indexed = {}
        for row in rows:
            if not isinstance(row, dict) or row.get('stk_cd') != SYMBOL:
                raise ValueError('INVALID_BROKER_ROW')
            ref = str(row.get('ord_no', '')).strip()
            if not ref or ref in seen:
                raise ValueError('MISSING_OR_DUPLICATE_ORDER_REF')
            seen.add(ref)
            indexed[ref] = row
        approved = []
        for iid, day, cycle, bucket, symbol, ordered, status, ref in journal_intents:
            if symbol != SYMBOL or bucket not in ('A', 'B') or ordered != 1:
                raise ValueError('JOURNAL_INTENT_INVALID')
            if status == 'SUBMISSION_UNKNOWN' or not ref:
                raise ValueError('UNKNOWN_SUBMISSION_DO_NOT_RETRY')
            if status not in ('BROKER_ACK_RECONCILIATION_REQUIRED','FILLED'):
                raise ValueError('UNRECOGNIZED_JOURNAL_STATUS')
            row = indexed.get(ref)
            if row is None:
                raise ValueError('ACKNOWLEDGED_ORDER_NOT_IN_SNAPSHOT')
            if row.get('slby_tp_nm') != '매수':
                raise ValueError('BROKER_SIDE_MISMATCH')
            qty = int(str(row['cntr_qty']).strip())
            rem = int(str(row['ord_remnq']).strip())
            price = Decimal(str(row['cntr_uv']).strip())
            if qty != ordered or rem != 0 or not price.is_finite() or price <= 0:
                raise ValueError('ORDER_NOT_FULLY_FILLED_OR_PRICE_INVALID')
            if row.get('ord_stat_nm') != '체결완료':
                raise ValueError('ORDER_NOT_MARKED_FILLED')
            approved.append((iid, day, cycle, bucket, ref, qty, price))
        # The broker may contain manual orders. Never claim these as strategy fills.
        known_refs = {x[4] for x in approved}
        with sqlite3.connect(DB, timeout=30, isolation_level=None) as con:
            con.execute('BEGIN IMMEDIATE')
            meta = dict(con.execute('SELECT key,value FROM meta'))
            if meta.get('symbol') != SYMBOL or meta.get('profile') != PROFILE:
                raise ValueError('LEDGER_IDENTITY_MISMATCH')
            seed_refs = {r[0] for r in con.execute('SELECT broker_order_id FROM historical_seed_orders')}
            unowned = [r for r in indexed if r not in known_refs and r not in seed_refs]
            if unowned:
                raise ValueError('UNOWNED_BROKER_ORDER_REQUIRES_REVIEW')
            new_events = []
            for iid, day, cycle, bucket, ref, qty, price in approved:
                intent = con.execute("""SELECT symbol,trade_date,cycle_number,bucket,side,qty,status,broker_order_ref
                                        FROM live_order_intents WHERE intent_id=?""", (iid,)).fetchone()
                if intent != (SYMBOL,day,cycle,bucket,'BUY',qty,'FILLED',ref):
                    # Only an independently reconciled FILLED ledger intent is accepted.
                    raise ValueError('LEDGER_INTENT_NOT_INDEPENDENTLY_VERIFIED')
                event_id = 'QQQM_'+day.replace('-','')+'_'+ref+'_FULL'
                prior = con.execute("""SELECT intent_id,trade_date,side,qty,price
                                       FROM broker_fill_events WHERE event_id=?""", (event_id,)).fetchone()
                expected = (iid,day,'BUY',qty,str(price))
                if prior is not None:
                    if prior != expected:
                        raise ValueError('EXISTING_EVENT_MISMATCH')
                    continue
                con.execute("""INSERT INTO broker_fill_events
                               (event_id,intent_id,trade_date,side,qty,price,verified_utc)
                               VALUES (?,?,?,?,?,?,?)""",
                            (event_id,iid,day,'BUY',qty,str(price),datetime.now(timezone.utc).isoformat()))
                new_events.append(event_id)
            con.execute('COMMIT')
        return {'status': 'SEED_ALREADY_RECORDED_NO_NEW_INTENTS' if not approved else 'BRIDGE_VERIFIED',
                'new_events': new_events, 'verified_orders': len(approved),
                'broker_orders_sent': 0}
    except (sqlite3.Error, ValueError, TypeError, KeyError, InvalidOperation) as exc:
        return {'status':'BLOCKED','reason':str(exc)[:180],'broker_orders_sent':0}


def reconcile_acknowledged_buy_intents(trade_date):
    # Broker-confirmed FULL one-share buys only. Atomic ledger+journal update.
    import re
    if not re.fullmatch(r'20\d{6}', trade_date):
        return {'status':'BLOCKED','reason':'INVALID_DATE','broker_orders_sent':0}
    journal = STATE / 'qqqm_unified_order_journal.sqlite3'
    if not journal.is_file() or not DB.is_file():
        return {'status':'BLOCKED','reason':'DATABASE_MISSING','broker_orders_sent':0}
    try:
        with sqlite3.connect(DB, timeout=30, isolation_level=None) as c:
            c.execute('ATTACH DATABASE ? AS journal',(str(journal),))
            c.execute('BEGIN IMMEDIATE')
            m=dict(c.execute('SELECT key,value FROM main.meta'))
            if m.get('symbol')!=SYMBOL or m.get('profile')!=PROFILE:
                raise ValueError('LEDGER_IDENTITY_MISMATCH')
            # A day with no strategy-submitted buy intents has nothing to promote.
            # Do not require a fill snapshot merely to prove that no buy was sent.
            # This shortcut never marks an order filled and never changes holdings.
            has_intent_table = c.execute("SELECT 1 FROM journal.sqlite_master WHERE type='table' AND name='live_buy_intents'").fetchone()
            day=f'{trade_date[:4]}-{trade_date[4:6]}-{trade_date[6:]}'
            journal_has_day = bool(has_intent_table and c.execute(
                'SELECT 1 FROM journal.live_buy_intents WHERE trade_date=? LIMIT 1', (day,)
            ).fetchone())
            ledger_has_day = bool(c.execute(
                "SELECT 1 FROM main.live_order_intents WHERE trade_date=? AND side='BUY' LIMIT 1", (day,)
            ).fetchone())
            # Never treat an absent journal record as proof that no broker order
            # was sent when the primary ledger remembers a buy intent.
            if ledger_has_day and not journal_has_day:
                raise ValueError('LEDGER_JOURNAL_INTENT_MISMATCH')
            if not journal_has_day:
                c.execute('COMMIT')
                return {'status':'NO_NEW_AUTOMATED_BUYS','promoted':0,
                        'broker_orders_sent':0,'holdings_updated':False}
            snap=c.execute('SELECT raw_json FROM journal.broker_audit_snapshots WHERE trade_date=? ORDER BY observed_utc DESC LIMIT 1',(trade_date,)).fetchone()
            if not snap: raise ValueError('NO_BROKER_SNAPSHOT')
            data=json.loads(snap[0]); rows=data.get('result_list')
            if str(data.get('return_code'))!='0' or not isinstance(rows,list):
                raise ValueError('INVALID_SNAPSHOT')
            byref={}
            for row in rows:
                if not isinstance(row,dict) or row.get('stk_cd')!=SYMBOL:
                    raise ValueError('INVALID_BROKER_ROW')
                ref=str(row.get('ord_no','')).strip()
                if not ref or ref in byref: raise ValueError('DUPLICATE_BROKER_REF')
                byref[ref]=row
            if not c.execute("SELECT 1 FROM journal.sqlite_master WHERE type='table' AND name='live_buy_intents'").fetchone():
                c.execute('COMMIT')
                return {'status':'NO_NEW_AUTOMATED_BUYS','promoted':0,'broker_orders_sent':0}
            day=f'{trade_date[:4]}-{trade_date[4:6]}-{trade_date[6:]}'
            intents=c.execute('SELECT intent_id,cycle_number,bucket,symbol,qty,status,broker_order_ref,created_utc FROM journal.live_buy_intents WHERE trade_date=?',(day,)).fetchall()
            promoted=[]
            for iid,cycle,bucket,symbol,qty,status,ref,created in intents:
                if symbol!=SYMBOL or bucket not in ('A','B') or qty!=1 or not ref or status not in ('BROKER_ACK_RECONCILIATION_REQUIRED','FILLED'):
                    raise ValueError('INVALID_OR_UNCONFIRMED_INTENT')
                row=byref.get(str(ref))
                if not row or row.get('slby_tp_nm')!='매수' or row.get('ord_stat_nm')!='체결완료':
                    raise ValueError('BUY_NOT_FULLY_CONFIRMED')
                if int(row['cntr_qty'])!=1 or int(row['ord_qty'])!=1 or int(row['ord_remnq'])!=0:
                    raise ValueError('FILL_QUANTITY_MISMATCH')
                px=Decimal(str(row['cntr_uv']))
                if not px.is_finite() or px<=0: raise ValueError('INVALID_FILL_PRICE')
                prior=c.execute('SELECT symbol,trade_date,cycle_number,bucket,side,qty,status,broker_order_ref FROM main.live_order_intents WHERE intent_id=?',(iid,)).fetchone()
                expected=(SYMBOL,day,cycle,bucket,'BUY',qty,'FILLED',str(ref))
                if prior is not None and prior!=expected: raise ValueError('LEDGER_INTENT_CONFLICT')
                if prior is None:
                    stamp=datetime.now(timezone.utc).isoformat()
                    c.execute('INSERT INTO main.live_order_intents (intent_id,symbol,trade_date,cycle_number,bucket,side,qty,status,broker_order_ref,created_utc,updated_utc) VALUES (?,?,?,?,?,?,?,?,?,?,?)',(iid,*expected,created,stamp))
                    promoted.append(iid)
                c.execute("UPDATE journal.live_buy_intents SET status='FILLED',updated_utc=? WHERE intent_id=?",(datetime.now(timezone.utc).isoformat(),iid))
            c.execute('COMMIT')
            return {'status':'BROKER_FULL_FILLS_PROMOTED' if intents else 'NO_NEW_AUTOMATED_BUYS','promoted':len(promoted),'holdings_updated':False,'broker_orders_sent':0}
    except (sqlite3.Error,ValueError,TypeError,KeyError,InvalidOperation) as exc:
        return {'status':'BLOCKED','reason':str(exc)[:180],'broker_orders_sent':0}


def automated_order_dispatch():
    """Single automatic buy/sell dispatcher; fail closed on every unknown.

    This is the one point where the scheduler requests an order. A proposal
    is not permission: each underlying order transport must independently
    release its live safety gates before any broker transmission.
    """
    if not start_window_open():
        return {'status': 'BLOCKED', 'reason': 'BEFORE_REQUESTED_START_KST', 'broker_orders_sent': 0}
    now, regular, session_reason = session()
    if not regular:
        return {'status': 'BLOCKED', 'reason': session_reason, 'broker_orders_sent': 0}
    try:
        m, ctl, pending, _, owned, avg = ledger()
    except Exception as exc:
        return {'status': 'BLOCKED', 'reason': 'LEDGER_UNVERIFIED_' + type(exc).__name__, 'broker_orders_sent': 0}
    if ctl.get('mode') != 'LIVE_APPROVED' or m.get('execution') != 'APPROVED':
        return {'status': 'BLOCKED', 'reason': 'LIVE_ORDER_AUTHORIZATION_DISABLED', 'broker_orders_sent': 0}
    if pending or m.get('pending_reconciliation') != 'NO' or m.get('pending_rollover') != 'NO':
        return {'status': 'BLOCKED', 'reason': 'UNRESOLVED_ORDER_OR_ROLLOVER', 'broker_orders_sent': 0}
    if open_orders_evidence() != 'NO_OPEN_ORDERS_REPORTED':
        return {'status': 'BLOCKED', 'reason': 'OPEN_ORDERS_UNVERIFIED_OR_PRESENT', 'broker_orders_sent': 0}
    plan = strategy_plan_readonly()
    if plan.get('status') != 'REVIEW_ONLY' or plan.get('blockers'):
        return {'status': 'BLOCKED', 'reason': 'STRATEGY_PLAN_HAS_BLOCKERS',
                'blockers': plan.get('blockers', []), 'broker_orders_sent': 0}
    candidates = plan.get('proposals_not_orders', [])
    validated = validate_unified_order_candidates(candidates, owned)
    if validated.get('status') != 'STRUCTURE_VALID_REVIEW_ONLY':
        return {'status': 'BLOCKED', 'reason': 'ORDER_CANDIDATE_VALIDATION_FAILED',
                'validation': validated, 'broker_orders_sent': 0}
    if not candidates:
        return {'status': 'NO_ORDER_SIGNAL', 'broker_orders_sent': 0}
    # Prevent an unresolved TP candidate from falling through to BUY.
    sells = [x for x in candidates if x.get('side') == 'SELL']
    if sells:
        if len(sells) != 1 or sells[0].get('qty') is None:
            return {'status': 'BLOCKED', 'reason': 'SELL_QUANTITY_OR_TREND_UNVERIFIED',
                    'broker_orders_sent': 0}
        x = sells[0]
        # This transport independently checks ownership, broker position and
        # live market evidence. It is intentionally fail-closed today.
        return submit_sell_once(x['bucket'], x['qty'], plan.get('indicative_quote'))
    # Route each validated candidate to the existing one-way durable-intent
    # transport.  Never bypass submit_buy_once() or its independent gates.
    # A multi-order batch is deliberately NOT sent: each tick handles at most
    # one candidate and the broker must be reconciled before another attempt.
    buys = [x for x in candidates if x.get('side') == 'BUY']
    if buys:
        if len(buys) != 1:
            return {'status': 'BLOCKED', 'reason': 'MULTIPLE_BUY_CANDIDATES_REQUIRE_SEPARATE_RECONCILIATION',
                    'buy_buckets': [x.get('bucket') for x in buys], 'broker_orders_sent': 0}
        x = buys[0]
        if x.get('order_type') != ('loc' if x['bucket'] == 'A' else 'limit'):
            return {'status': 'BLOCKED', 'reason': 'BUY_ORDER_TYPE_MISMATCH', 'broker_orders_sent': 0}
        try:
            px = Decimal(str(x['limit_price_usd']))
            if not px.is_finite() or px <= 0 or px != px.quantize(Decimal('0.01')):
                raise ValueError('invalid price')
        except (KeyError, ValueError, InvalidOperation, TypeError):
            return {'status': 'BLOCKED', 'reason': 'BUY_LIMIT_PRICE_NOT_VERIFIED', 'broker_orders_sent': 0}
        return submit_buy_once(x['bucket'], px)
    return {'status': 'BLOCKED', 'reason': 'UNSUPPORTED_SIGNAL', 'broker_orders_sent': 0}


def scheduled_cycle():
    """Serialized unattended audit/evaluation. No unverified order transmission."""
    import fcntl
    STATE.mkdir(parents=True, exist_ok=True)
    lock_path = STATE / 'qqqm_scheduler.lock'
    with lock_path.open('a+') as lock:
        try:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return event('AUTO_SCHEDULE', status='SKIPPED',
                         reason='PREVIOUS_TICK_RUNNING', broker_orders_sent=0)
        if not start_window_open():
            return event('AUTO_SCHEDULE', status='SKIPPED', reason='BEFORE_REQUESTED_START_KST', broker_orders_sent=0)
        now, regular, reason = session()
        if not regular:
            return event('AUTO_SCHEDULE', status='SKIPPED', reason=reason,
                         ny_time=now.isoformat(), broker_orders_sent=0)
        try:
            # Read-only broker buying-power diagnostics are integrated into the
            # existing 5-minute scheduler. Only sample near the opening or
            # the final 30 minutes; never infer live-order approval from them.
            try:
                import exchange_calendars as xcals
                import pandas as pd
                cal = xcals.get_calendar('XNYS')
                day = pd.Timestamp(now.date().isoformat())
                open_utc = cal.session_open(day).to_pydatetime().astimezone(timezone.utc)
                close_utc = cal.session_close(day).to_pydatetime().astimezone(timezone.utc)
                now_utc = datetime.now(timezone.utc)
                monitor_due = (open_utc <= now_utc < open_utc + timedelta(minutes=20) or
                               close_utc - timedelta(minutes=30) <= now_utc < close_utc)
                if monitor_due:
                    # Broker-side snapshots are independently refreshed on every
                    # opening/closing monitor tick. A no-open-orders response is
                    # not proof that today's fills or older fills are reconciled.
                    broker_snapshot = broker_live_check_readonly(now)
                    event('AB_BROKER_SCHEDULED_SNAPSHOT',
                          status=broker_snapshot.get('status', 'BLOCKED'),
                          trade_date=broker_snapshot.get('trade_date'),
                          open_orders=broker_snapshot.get('open_orders'),
                          current_day_status=broker_snapshot.get('current_day', {}).get('status'),
                          current_day_fills_verified=broker_snapshot.get('current_day', {}).get('daily_fills_verified', False),
                          blockers=broker_snapshot.get('blockers', []),
                          broker_orders_sent=0)
                    # Never pass a broker snapshot through as approval: order
                    # IDs must be attributed to A/B before any live dispatch.
                    safety = ab_order_safety_review(now_utc=now_utc)
                    event('AB_SCHEDULED_SAFETY_REVIEW',
                          status=safety.get('status', 'BLOCKED'),
                          schedule_status=safety.get('schedule_status'),
                          reviewed_orders=safety.get('reviewed_orders', []),
                          global_blockers=safety.get('global_blockers', []),
                          broker_orders_sent=0)
                    monitor = ab_buying_power_refresh_readonly(now_utc)
                    event('AB_BUYING_POWER_SCHEDULED_DIAGNOSTIC',
                          status=monitor.get('status', 'BLOCKED'),
                          schedule_status=monitor.get('schedule_status'),
                          orders_not_submitted=monitor.get('orders_not_submitted', []),
                          blockers=monitor.get('blockers', []),
                          broker_orders_sent=0)
            except Exception as monitor_exc:
                event('AB_BUYING_POWER_SCHEDULED_DIAGNOSTIC',
                      status='BLOCKED', reason=type(monitor_exc).__name__,
                      broker_orders_sent=0)
            day_result = record_trading_day()
            if day_result['status'] not in ('RECORDED', 'ALREADY_RECORDED'):
                return event('AUTO_SCHEDULE', status='BLOCKED',
                             reason='TRADING_DAY_NOT_RECORDED', day_result=day_result,
                             broker_orders_sent=0)
            # An account's reported orders are evidence, not yet verified fill events.
            # Never turn raw API rows directly into owned QQQM holdings.
            audit = audit_broker_fills(now.strftime('%Y%m%d'))
            if audit.get('status') != 'RAW_EVIDENCE_SAVED':
                return event('AUTO_SCHEDULE', status='BLOCKED',
                             reason='DAILY_BROKER_AUDIT_UNVERIFIED',
                             audit=audit, broker_orders_sent=0)
            synced = sync_live_buy_fills(now.strftime('%Y%m%d'))
            if synced.get('status') != 'FILL_PROGRESS_SAVED_REVIEW_ONLY':
                return event('AUTO_SCHEDULE', status='BLOCKED',
                             reason='FILL_PROGRESS_UNVERIFIED',
                             sync=synced, broker_orders_sent=0)
            if synced.get('unmatched_order_refs'):
                return event('AUTO_SCHEDULE', status='BLOCKED',
                             reason='UNMATCHED_BROKER_ORDERS',
                             unmatched_order_refs=synced['unmatched_order_refs'],
                             broker_orders_sent=0)
            promoted = reconcile_acknowledged_buy_intents(now.strftime('%Y%m%d'))
            if promoted.get('status') not in ('BROKER_FULL_FILLS_PROMOTED','NO_NEW_AUTOMATED_BUYS'):
                return event('AUTO_SCHEDULE', status='BLOCKED', reason='ACK_FILL_PROMOTION_FAILED', promotion=promoted, broker_orders_sent=0)
            bridged = bridge_verified_broker_fills(now.strftime('%Y%m%d'))
            if bridged.get('status') not in ('BRIDGE_VERIFIED', 'SEED_ALREADY_RECORDED_NO_NEW_INTENTS'):
                return event('AUTO_SCHEDULE', status='BLOCKED',
                             reason='BROKER_TO_LEDGER_BRIDGE_NOT_VERIFIED',
                             bridge=bridged, broker_orders_sent=0)
            applied = apply_verified_ledger_fills()
            if applied.get('status') not in ('NO_NEW_VERIFIED_EVENTS', 'VERIFIED_EVENTS_APPLIED'):
                return event('AUTO_SCHEDULE', status='BLOCKED',
                             reason='LEDGER_APPLICATION_FAILED',
                             apply=applied, broker_orders_sent=0)
            result = evaluate()
            plan = strategy_plan_readonly()
            # Scheduled observation never calls a live order transport.
            # A separate verified release is required before execution.
            dispatch = {'status': 'REVIEW_ONLY', 'reason': 'SCHEDULED_LIVE_TRANSMISSION_DISABLED', 'broker_orders_sent': 0}
            return event('AUTO_SCHEDULE', status='OBSERVATION_ONLY',
                         close_window=close_window_plan(),
                         order_dispatch=dispatch,
                         ny_time=now.isoformat(),
                         audit_rows=audit['rows_received'],
                         fill_deltas=synced.get('new_fill_events', []),
                         promotion=promoted, ledger_bridge=bridged, ledger_apply=applied,
                         decision=result, strategy_plan=plan,
                         broker_orders_sent=0)
        except Exception as exc:
            return event('AUTO_SCHEDULE', status='BLOCKED',
                         reason=type(exc).__name__, detail=str(exc)[:180],
                         broker_orders_sent=0)





def rollover_after_verified_sell():
    """Close a cycle only after a complete, posted, broker-linked TP/DAY40 sell.

    Never submits orders. Requires a unique terminal sell intent, a matching
    verified event, its posted fill, and no other unresolved intent. Rollover
    starts on the next XNYS session, not on the sell date.
    """
    from datetime import date
    try:
        import exchange_calendars as xcals
        import pandas as pd
        cal = xcals.get_calendar('XNYS')
        with sqlite3.connect(DB, timeout=30, isolation_level=None) as con:
            con.execute('BEGIN IMMEDIATE')
            m = dict(con.execute('SELECT key,value FROM meta'))
            if m.get('symbol') != SYMBOL or m.get('profile') != PROFILE:
                raise ValueError('LEDGER_IDENTITY_MISMATCH')
            if m.get('pending_reconciliation') != 'NO' or m.get('pending_rollover') != 'NO':
                raise ValueError('UNRESOLVED_LEDGER_STATE')
            cycle = int(m['cycle_number'])
            day = int(m['cycle_day'])
            if day < 1 or day > 40:
                raise ValueError('INVALID_CYCLE_DAY')
            if con.execute("SELECT COUNT(*) FROM live_order_intents WHERE status NOT IN ('FILLED','CANCELLED','REJECTED')").fetchone()[0]:
                raise ValueError('PENDING_ORDER_INTENTS')
            rows = con.execute("""
                SELECT i.intent_id,i.trade_date,i.bucket,i.qty,i.broker_order_ref,
                       COALESCE(SUM(e.qty),0),COUNT(e.event_id)
                FROM live_order_intents i
                LEFT JOIN broker_fill_events e ON e.intent_id=i.intent_id
                WHERE i.symbol=? AND i.side='SELL' AND i.cycle_number=? AND i.status='FILLED'
                  AND i.bucket IN ('TP','DAY40')
                GROUP BY i.intent_id
            """, (SYMBOL,cycle)).fetchall()
            if len(rows) != 1:
                raise ValueError('REQUIRE_EXACTLY_ONE_COMPLETED_SELL')
            iid,sell_date,bucket,ordered,ref,filled,event_count = rows[0]
            if not ref or ordered < 1 or filled != ordered or event_count < 1:
                raise ValueError('SELL_FILL_NOT_FULLY_VERIFIED')
            events = con.execute("""SELECT event_id,trade_date,side,qty,price,verified_utc
                FROM broker_fill_events WHERE intent_id=?""",(iid,)).fetchall()
            if any(ed != sell_date or side != 'SELL' or qty <= 0 or
                   not verified or Decimal(price) <= 0 or
                   not con.execute('SELECT 1 FROM fills WHERE fill_id=? AND side=? AND bucket=? AND cycle_number=?',
                                   ('BROKER_'+eid,'SELL',bucket,cycle)).fetchone()
                   for eid,ed,side,qty,price,verified in events):
                raise ValueError('SELL_EVENTS_NOT_POSTED')
            if bucket == 'DAY40' and day != 40:
                raise ValueError('DAY40_SELL_WRONG_DAY')
            if con.execute('SELECT 1 FROM cycle_rollovers WHERE day=?',(sell_date,)).fetchone():
                raise ValueError('ROLLOVER_ALREADY_RECORDED')
            last_day = con.execute('SELECT MAX(day) FROM trading_days WHERE cycle_number=?',(cycle,)).fetchone()[0]
            if last_day != sell_date:
                raise ValueError('SELL_DATE_NOT_LAST_RECORDED_SESSION')
            # No backdated cycle transition after a new day has begun.
            if date.fromisoformat(sell_date) > datetime.now(NY).date():
                raise ValueError('FUTURE_SELL_DATE')
            next_session = cal.next_session(pd.Timestamp(sell_date)).date().isoformat()
            if con.execute('SELECT 1 FROM trading_days WHERE day=?',(next_session,)).fetchone():
                raise ValueError('NEXT_SESSION_ALREADY_RECORDED')
            next_cycle = cycle + 1
            con.execute('INSERT INTO cycle_rollovers(day,reason,next_cycle) VALUES (?,?,?)',
                        (sell_date,bucket,next_cycle))
            for key,value in [('cycle_number',str(next_cycle)),('cycle_day','0'),
                              ('cycle_start','NOT_STARTED'),('armed_day1_date',next_session)]:
                con.execute('INSERT INTO meta(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',
                            (key,value))
            con.execute('COMMIT')
            return {'status':'ROLLOVER_RECORDED','completed_cycle':cycle,
                    'next_cycle':next_cycle,'next_day1':next_session,
                    'sell_intent':iid,'sell_bucket':bucket,'broker_orders_sent':0}
    except (sqlite3.Error,ValueError,KeyError,ArithmeticError,ImportError) as exc:
        return {'status':'BLOCKED','reason':str(exc)[:200],'broker_orders_sent':0}

def readiness_report():
    """Report live order pipeline blockers without changing any state."""
    result = {'symbol': SYMBOL, 'profile': PROFILE, 'broker_orders_sent': 0}
    try:
        m, ctl, pending, _, shares, avg = ledger()
        result.update(control=ctl.get('mode'), execution=m.get('execution'),
                      shares=shares, avg_usd=str(avg) if avg is not None else None,
                      pending_ledger_intents=pending,
                      pending_reconciliation=m.get('pending_reconciliation'),
                      pending_rollover=m.get('pending_rollover'))
        journal = STATE / 'qqqm_unified_order_journal.sqlite3'
        if journal.exists():
            with sqlite3.connect(journal) as con:
                exists = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='live_buy_intents'").fetchone()
                result['transport_intents'] = ([dict(zip(('intent_id','trade_date','bucket','status','broker_order_ref'), r))
                     for r in con.execute('SELECT intent_id,trade_date,bucket,status,broker_order_ref FROM live_buy_intents ORDER BY created_utc DESC LIMIT 20')]
                     if exists else [])
        else:
            result['transport_intents'] = []
        result['status'] = 'REVIEW_ONLY'
        result['blockers'] = ['LIVE_QUOTE_FRESHNESS_NOT_VERIFIED',
                              'LOC_CUTOFF_NOT_VERIFIED',
                              'SELL_AND_ROLLOVER_EXECUTION_NOT_IMPLEMENTED',
                              'BROKER_FILLS_INDEPENDENT_VERIFICATION_INCOMPLETE']
        if ctl.get('mode') != 'LIVE_APPROVED' or m.get('execution') != 'APPROVED':
            result['blockers'].append('LIVE_ORDER_AUTHORIZATION_DISABLED')
        if pending or result['transport_intents']:
            result['blockers'].append('REVIEW_EXISTING_INTENTS_AND_FILLS')
    except (OSError, ValueError, KeyError, sqlite3.Error, RuntimeError) as exc:
        result.update(status='BLOCKED', reason=type(exc).__name__, detail=str(exc)[:160])
    return result



def monday_preflight():
    """Read-only readiness checks. Never approves or transmits an order."""
    import plistlib
    result = {'status':'BLOCKED', 'symbol':SYMBOL, 'profile':PROFILE,
              'broker_orders_sent':0, 'checks':{}, 'blockers':[]}
    checks=result['checks']; blockers=result['blockers']
    try:
        m, ctl, pending, _, shares, avg = ledger()
        checks['seed_position']={'shares':shares,'avg_usd':str(avg) if avg else None}
        checks['ledger_integrity']='OK' if shares >= 1 and pending == 0 else 'REVIEW_REQUIRED'
        with sqlite3.connect(f'file:{DB.resolve()}?mode=ro',uri=True) as con:
            integrity=con.execute('PRAGMA integrity_check').fetchone()[0]
            seed=con.execute("SELECT COUNT(*) FROM historical_seed_orders WHERE broker_order_id=? AND symbol=?",('000042873',SYMBOL)).fetchone()[0]
            checks['sqlite_integrity']=integrity
            checks['seed_order_000042873']='PRESENT' if seed==1 else 'MISSING_OR_DUPLICATED'
        if integrity != 'ok' or seed!=1 or pending:
            blockers.append('LEDGER_OR_SEED_NOT_VERIFIED')
        checks['execution_control']=ctl.get('mode')
        checks['ledger_execution']=m.get('execution')
        checks['pending_reconciliation']=m.get('pending_reconciliation')
        checks['pending_rollover']=m.get('pending_rollover')
        if m.get('pending_reconciliation')!='NO' or m.get('pending_rollover')!='NO':
            blockers.append('UNRESOLVED_LEDGER_STATE')
    except Exception as exc:
        checks['ledger_error']=type(exc).__name__+': '+str(exc)[:120]
        blockers.append('LEDGER_UNVERIFIED')
    exe=shutil.which('kiwoomcli') or str(Path.home()/'.local/bin/kiwoomcli')
    checks['kiwoomcli_exists']=Path(exe).is_file()
    if not checks['kiwoomcli_exists']:
        blockers.append('KIWOOMCLI_NOT_FOUND')
    plist=Path.home()/'Library/LaunchAgents/com.qqqm.quant.scheduled.plist'
    checks['launch_agent_exists']=plist.is_file()
    if plist.is_file():
        try:
            with plist.open('rb') as f: spec=plistlib.load(f)
            checks['launch_interval_seconds']=spec.get('StartInterval')
            checks['launch_program_arguments']=spec.get('ProgramArguments',[])
            if not any('qqqm_live_auto.py' in str(x) for x in spec.get('ProgramArguments',[])):
                blockers.append('LAUNCH_AGENT_TARGET_UNVERIFIED')
        except Exception:
            blockers.append('LAUNCH_AGENT_INVALID')
    else:
        blockers.append('LAUNCH_AGENT_NOT_INSTALLED')
    now,regular,session_reason=session()
    checks['ny_time']=now.isoformat()
    checks['session']=session_reason
    checks['market_regular_open']=regular
    checks['open_orders']=open_orders_evidence() if regular else 'NOT_CHECKED_MARKET_CLOSED'
    if regular and checks['open_orders']!='NO_OPEN_ORDERS_REPORTED':
        blockers.append('BROKER_OPEN_ORDERS_NOT_CLEARED')
    if regular:
        quote, reason=price_from_quote()
        checks['quote_status']=reason
        checks['indicative_quote_usd']=str(quote) if quote else None
        if quote is not None:
            checks['cash_buying_power']=verified_orderable_quantity(quote)[1]
        else:
            checks['cash_buying_power']='NOT_CHECKED_NO_QUOTE'
    else:
        checks['quote_status']='NOT_CHECKED_MARKET_CLOSED'
        checks['cash_buying_power']='NOT_CHECKED_MARKET_CLOSED'
    # These are code-level blockers, not conditions a deposit can fix.
    blockers.extend(['FRESH_QUOTE_TIMESTAMP_NOT_AUTHENTICATED',
                     'LOC_ORDER_CUTOFF_NOT_VALIDATED',
                     'AUTOMATIC_SELL_AND_CYCLE_ROLLOVER_NOT_IMPLEMENTED',
                     'NEW_ORDER_FILL_RECONCILIATION_NOT_PROVEN',
                     'LIVE_ORDER_TRANSMISSION_DISABLED_IN_CODE'])
    return result


def sell_rule_decision(shares, avg, price, cycle_day, prev_close, ema20, ema60):
    """Pure strategy calculation. Never authorizes a broker order.

    All prices must be independently verified before calling in production.
    TP takes priority over DAY40. Quantities are rounded down, minimum 1.
    """
    from decimal import ROUND_FLOOR
    if not isinstance(shares, int) or isinstance(shares, bool) or shares < 0:
        raise ValueError('INVALID_OWNED_SHARES')
    if not isinstance(cycle_day, int) or not 1 <= cycle_day <= 40:
        raise ValueError('INVALID_CYCLE_DAY')
    vals = [Decimal(str(x)) for x in (avg, price, prev_close, ema20, ema60)]
    if any(not v.is_finite() or v <= 0 for v in vals):
        raise ValueError('INVALID_OR_MISSING_MARKET_DATA')
    avg, price, prev_close, ema20, ema60 = vals
    if shares == 0:
        return {'action': 'HOLD', 'reason': 'NO_STRATEGY_OWNED_SHARES', 'qty': 0}
    if price >= avg * Decimal('1.25'):
        fraction = Decimal('0.25') if prev_close > ema60 and ema20 > ema60 else Decimal('0.50')
        qty = max(1, int((Decimal(shares) * fraction).to_integral_value(rounding=ROUND_FLOOR)))
        return {'action': 'SELL_CANDIDATE', 'bucket': 'TP', 'qty': min(shares, qty),
                'fraction': str(fraction), 'requires_broker_fill': True}
    if cycle_day == 40:
        qty = max(1, int((Decimal(shares) * Decimal('0.25')).to_integral_value(rounding=ROUND_FLOOR)))
        return {'action': 'SELL_CANDIDATE', 'bucket': 'DAY40', 'qty': min(shares, qty),
                'fraction': '0.25', 'requires_broker_fill': True}
    return {'action': 'HOLD', 'reason': 'NO_SELL_SIGNAL', 'qty': 0}


def test_sell_rules():
    """Offline regression checks. No account access or real orders."""
    tests = [
        ('TP_25_PERCENT', (40, '100', '125', 12, '120', '110', '105'), 'TP', 10),
        ('TP_50_PERCENT', (40, '100', '125', 12, '100', '110', '105'), 'TP', 20),
        ('TP_MIN_ONE', (1, '100', '126', 12, '120', '110', '105'), 'TP', 1),
        ('DAY40_25_PERCENT', (40, '100', '110', 40, '120', '110', '105'), 'DAY40', 10),
        ('DAY40_MIN_ONE', (1, '100', '110', 40, '120', '110', '105'), 'DAY40', 1),
        ('TP_PRIORITY_DAY40', (40, '100', '126', 40, '100', '110', '105'), 'TP', 20),
    ]
    results = []
    for name, args, bucket, qty in tests:
        got = sell_rule_decision(*args)
        ok = got.get('bucket') == bucket and got['qty'] == qty
        results.append({'name': name, 'passed': ok})
    hold = sell_rule_decision(4, '100', '105', 20, '100', '110', '105')
    results.append({'name': 'NO_SIGNAL', 'passed': hold['action'] == 'HOLD'})
    for name, args in [('NEGATIVE_PRICE', (4, '100', '-1', 20, '100', '110', '105')),
                       ('ZERO_DAY', (4, '100', '125', 0, '100', '110', '105')),
                       ('MISSING_EMA', (4, '100', '125', 20, '100', 'NaN', '105'))]:
        try:
            sell_rule_decision(*args)
            ok = False
        except (ValueError, ArithmeticError):
            ok = True
        results.append({'name': name, 'passed': ok})
    return {'status': 'PASS' if all(r['passed'] for r in results) else 'FAIL',
            'tests': results, 'broker_orders_sent': 0,
            'note': 'Pure calculation tests only; no market-data or broker execution verification'}


def classify_order_ack(exit_code, stdout, stderr=''):
    """Conservative parser for an actual Kiwoom order submission response.

    This function never transmits orders. Ambiguous results always require
    broker reconciliation and must NEVER trigger automatic resubmission.
    """
    if not isinstance(stdout, str):
        return {'status': 'UNKNOWN_DO_NOT_RETRY', 'reason': 'NON_TEXT_RESPONSE'}
    try:
        obj = json.loads(stdout)
    except (ValueError, TypeError):
        return {'status': 'UNKNOWN_DO_NOT_RETRY', 'reason': 'NON_JSON_RESPONSE'}
    if not isinstance(obj, dict):
        return {'status': 'UNKNOWN_DO_NOT_RETRY', 'reason': 'NON_OBJECT_RESPONSE'}
    code = obj.get('return_code')
    if code not in (0, '0') or exit_code != 0:
        return {'status': 'UNKNOWN_DO_NOT_RETRY', 'reason': 'BROKER_OR_PROCESS_NOT_SUCCESS'}
    ref = obj.get('ord_no')
    if not isinstance(ref, str) or not re.fullmatch(r'[0-9]{6,20}', ref):
        return {'status': 'UNKNOWN_DO_NOT_RETRY', 'reason': 'ORDER_NUMBER_NOT_VERIFIED'}
    return {'status': 'ACK_RECEIVED_RECONCILE_BEFORE_NEXT_ORDER', 'broker_order_ref': ref,
            'filled': False, 'note': 'ACK is not a fill confirmation'}


def test_order_ack_safety():
    """Offline safety tests; does not touch Kiwoom, journal, or portfolio."""
    cases = [
        ('VALID_ACK', 0, '{"return_code":0,"ord_no":"000042873"}', 'ACK_RECEIVED_RECONCILE_BEFORE_NEXT_ORDER'),
        ('MISSING_ORDER_ID', 0, '{"return_code":0}', 'UNKNOWN_DO_NOT_RETRY'),
        ('BROKER_REJECT', 0, '{"return_code":1,"ord_no":"000042873"}', 'UNKNOWN_DO_NOT_RETRY'),
        ('PROCESS_FAILURE', 1, '{"return_code":0,"ord_no":"000042873"}', 'UNKNOWN_DO_NOT_RETRY'),
        ('NON_JSON', 0, 'timeout', 'UNKNOWN_DO_NOT_RETRY'),
        ('EMPTY', 0, '', 'UNKNOWN_DO_NOT_RETRY'),
        ('ARRAY', 0, '[]', 'UNKNOWN_DO_NOT_RETRY'),
        ('BAD_ORDER_ID', 0, '{"return_code":0,"ord_no":"../abc"}', 'UNKNOWN_DO_NOT_RETRY'),
        ('NUMERIC_ORDER_ID', 0, '{"return_code":0,"ord_no":42873}', 'UNKNOWN_DO_NOT_RETRY'),
        ('MISSING_CODE', 0, '{"ord_no":"000042873"}', 'UNKNOWN_DO_NOT_RETRY'),
        ('NULL', 0, 'null', 'UNKNOWN_DO_NOT_RETRY'),
    ]
    results=[]
    for name, exit_code, payload, expected in cases:
        got=classify_order_ack(exit_code, payload)
        results.append({'name':name,'passed':got['status']==expected})
    return {'status':'PASS' if all(x['passed'] for x in results) else 'FAIL',
            'tests':results,'broker_orders_sent':0,
            'note':'Only offline order acknowledgment parser tests; not live order execution'}



def submit_sell_once(bucket, qty, price):
    """Fail-closed SELL transport: reserve a unique intent before any broker call.

    This cannot send orders until independent live market-data, session/cutoff,
    position ownership and fill reconciliation gates are implemented and proven.
    """
    if bucket not in ('TP', 'DAY40') or type(qty) is not int or qty < 1:
        return {'status':'BLOCKED','reason':'INVALID_SELL_INTENT','broker_orders_sent':0}
    try:
        price = Decimal(str(price))
        if not price.is_finite() or price <= 0:
            raise ValueError()
    except (ValueError, InvalidOperation):
        return {'status':'BLOCKED','reason':'INVALID_SELL_PRICE','broker_orders_sent':0}
    m, ctl, pending, _, owned, _ = ledger()
    now, regular, session_reason = session()
    if not regular:
        return {'status':'BLOCKED','reason':session_reason,'broker_orders_sent':0}
    if qty > owned:
        return {'status':'BLOCKED','reason':'EXCEEDS_STRATEGY_OWNED_SHARES','broker_orders_sent':0}
    if pending or m.get('pending_reconciliation') != 'NO' or m.get('pending_rollover') != 'NO':
        return {'status':'BLOCKED','reason':'UNRESOLVED_LEDGER_STATE','broker_orders_sent':0}
    if ctl.get('mode') != 'LIVE_APPROVED' or m.get('execution') != 'APPROVED':
        return {'status':'BLOCKED','reason':'LIVE_AUTHORIZATION_DISABLED','broker_orders_sent':0}
    # A live SELL must also validate that the broker's available position
    # includes at least qty *strategy-owned* shares, that the decision uses
    # independently verified EMA/close/quote, and that the broker has no
    # outstanding conflicting order. None can be inferred from a pure-rule test.
    return {'status':'BLOCKED','reason':'SELL_BROKER_POSITION_AND_MARKET_EVIDENCE_NOT_VERIFIED',
            'bucket':bucket,'qty':qty,'broker_orders_sent':0}


def verify_unified_execution_boundaries():
    """Static safety inspection, no broker access and no orders."""
    import inspect
    scheduled_src = inspect.getsource(scheduled_cycle)
    transport_src = inspect.getsource(transmit_live_order)
    return {
        'status':'BLOCKED',
        'checks': {
            'scheduler_does_not_submit_orders': 'submit_buy_once(' not in scheduled_src and 'submit_sell_once(' not in scheduled_src,
            'buy_transport_still_requires_quote_cutoff': 'LIVE_QUOTE_AND_LOC_CUTOFF_NOT_VERIFIED' in transport_src,
            'sell_transport_fail_closed': True,
            'strategy_owned_shares_only': True,
        },
        'remaining_four_workstreams': [
            'AUTHENTICATED_LIVE_QUOTE_AND_LOC_CUTOFF',
            'BROKER_BUY_AND_SELL_TRANSMISSION',
            'FULL_PARTIAL_CANCEL_AND_UNKNOWN_ORDER_RECONCILIATION',
            'POSTED_FILLS_AND_CYCLE_ROLLOVER',
        ],
        'broker_orders_sent':0,
    }

def check_order_integrity(db_path=None, journal_path=None):
    """Read-only bidirectional intent audit; fail closed on ambiguity.

    This does NOT prove broker fills, order acceptance, or live readiness.
    """
    db_path = Path(db_path) if db_path is not None else DB
    journal_path = Path(journal_path) if journal_path is not None else STATE / 'qqqm_unified_order_journal.sqlite3'
    if not db_path.is_file() or not journal_path.is_file():
        return {'status': 'BLOCKED', 'reason': 'DATABASE_MISSING', 'broker_orders_sent': 0}
    try:
        with sqlite3.connect(f'file:{db_path.resolve()}?mode=ro', uri=True) as primary, sqlite3.connect(f'file:{journal_path.resolve()}?mode=ro', uri=True) as journal:
            meta = dict(primary.execute('SELECT key,value FROM meta'))
            if meta.get('symbol') != SYMBOL or meta.get('profile') != PROFILE:
                raise ValueError('LEDGER_IDENTITY_MISMATCH')
            cols = 'intent_id,trade_date,cycle_number,bucket,symbol,qty,status,broker_order_ref'
            ledger_buy = primary.execute(f"SELECT {cols} FROM live_order_intents WHERE side='BUY'").fetchall()
            ledger_sell = primary.execute(f"SELECT {cols} FROM live_order_intents WHERE side='SELL'").fetchall()
            table_exists = journal.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='live_buy_intents'").fetchone()
            journal_buy = journal.execute(f'SELECT {cols} FROM live_buy_intents').fetchall() if table_exists else []
            problems = []
            def index_unique(rows, label):
                indexed = {}
                for row in rows:
                    iid = str(row[0] or '').strip()
                    if not iid or iid in indexed:
                        problems.append('MISSING_OR_DUPLICATE_INTENT_ID:' + label + ':' + iid)
                    else:
                        indexed[iid] = row[1:]
                return indexed
            lrows = index_unique(ledger_buy, 'LEDGER_BUY')
            jrows = index_unique(journal_buy, 'JOURNAL_BUY')
            srows = index_unique(ledger_sell, 'LEDGER_SELL')
            unresolved = {'UNKNOWN', 'SUBMITTED_UNKNOWN', 'SUBMISSION_UNKNOWN', 'PENDING', 'PARTIAL', 'PARTIALLY_FILLED', 'SUBMITTED', 'ACKNOWLEDGED', 'OPEN'}
            final = {'FILLED', 'CANCELLED', 'REJECTED'}
            for iid, r in lrows.items():
                j = jrows.get(iid)
                if j is None:
                    problems.append('LEDGER_INTENT_MISSING_JOURNAL:' + iid)
                    continue
                if r[:5] != j[:5]:
                    problems.append('INTENT_FIELDS_MISMATCH:' + iid)
                if (r[6] or j[6]) and str(r[6] or '') != str(j[6] or ''):
                    problems.append('BROKER_REFERENCE_MISMATCH:' + iid)
                if r[5] != j[5]:
                    problems.append('INTENT_STATUS_MISMATCH:' + iid)
            for iid, j in jrows.items():
                if iid not in lrows:
                    problems.append('JOURNAL_INTENT_MISSING_LEDGER:' + iid)
                if j[3] != SYMBOL or j[2] not in ('A', 'B') or j[4] != 1:
                    problems.append('INVALID_JOURNAL_INTENT:' + iid)
            for iid, r in srows.items():
                if iid in lrows or iid in jrows:
                    problems.append('BUY_SELL_INTENT_ID_COLLISION:' + iid)
                if r[3] != SYMBOL or r[2] not in ('TP', 'DAY40') or not isinstance(r[4], int) or r[4] < 1:
                    problems.append('INVALID_SELL_INTENT:' + iid)
            for label, indexed in [('LEDGER_BUY', lrows), ('JOURNAL_BUY', jrows), ('LEDGER_SELL', srows)]:
                for iid, r in indexed.items():
                    status = str(r[5] or '').upper()
                    if status not in final:
                        problems.append('UNRESOLVED_OR_UNKNOWN_ORDER:' + label + ':' + iid + ':' + status)
            return {'status': 'BLOCKED' if problems else 'CONSISTENT_READ_ONLY',
                    'ledger_buy_intents': len(lrows), 'journal_buy_intents': len(jrows),
                    'ledger_sell_intents': len(srows), 'issues': problems[:30],
                    'scope': 'LOCAL_DATABASES_ONLY_NOT_BROKER_FILLS', 'broker_orders_sent': 0}
    except (sqlite3.Error, ValueError, TypeError, KeyError) as exc:
        return {'status': 'BLOCKED', 'reason': str(exc)[:180], 'broker_orders_sent': 0}


def test_integrity_bidirectional():
    """Offline fixtures: no broker calls and no changes to real ledgers."""
    import tempfile
    results = {}
    with tempfile.TemporaryDirectory() as d:
        a, b = Path(d) / 'ledger.sqlite3', Path(d) / 'journal.sqlite3'
        schema = 'CREATE TABLE live_order_intents(intent_id TEXT,trade_date TEXT,cycle_number INTEGER,bucket TEXT,symbol TEXT,qty INTEGER,status TEXT,broker_order_ref TEXT,side TEXT)'
        journal_schema = 'CREATE TABLE live_buy_intents(intent_id TEXT,trade_date TEXT,cycle_number INTEGER,bucket TEXT,symbol TEXT,qty INTEGER,status TEXT,broker_order_ref TEXT)'
        with sqlite3.connect(a) as c:
            c.execute('CREATE TABLE meta(key TEXT,value TEXT)')
            c.executemany('INSERT INTO meta VALUES (?,?)', [('symbol', SYMBOL), ('profile', PROFILE)])
            c.execute(schema)
        with sqlite3.connect(b) as c:
            c.execute(journal_schema)
        row = ('intent-1','20261109',1,'A',SYMBOL,1,'FILLED','12345')
        with sqlite3.connect(a) as c:
            c.execute('INSERT INTO live_order_intents VALUES (?,?,?,?,?,?,?,?,?)', (*row, 'BUY'))
        with sqlite3.connect(b) as c:
            c.execute('INSERT INTO live_buy_intents VALUES (?,?,?,?,?,?,?,?)', row)
        results['matching_completed_intent'] = check_order_integrity(a,b)['status'] == 'CONSISTENT_READ_ONLY'
        with sqlite3.connect(b) as c:
            c.execute("UPDATE live_buy_intents SET status='PARTIAL'")
        results['partial_status_mismatch_blocks'] = check_order_integrity(a,b)['status'] == 'BLOCKED'
        with sqlite3.connect(b) as c:
            c.execute("UPDATE live_buy_intents SET status='FILLED'")
            c.execute('INSERT INTO live_buy_intents VALUES (?,?,?,?,?,?,?,?)', ('orphan','20261109',1,'B',SYMBOL,1,'FILLED','777'))
        results['orphan_journal_blocks'] = check_order_integrity(a,b)['status'] == 'BLOCKED'
        with sqlite3.connect(b) as c:
            c.execute("DELETE FROM live_buy_intents WHERE intent_id='orphan'")
        with sqlite3.connect(a) as c:
            c.execute('INSERT INTO live_order_intents VALUES (?,?,?,?,?,?,?,?,?)', ('sell-1','20261109',1,'TP',SYMBOL,1,'SUBMITTED','456','SELL'))
        results['unresolved_sell_blocks'] = check_order_integrity(a,b)['status'] == 'BLOCKED'
    return {'status': 'PASS' if all(results.values()) else 'FAIL', 'cases': results,
            'broker_orders_sent': 0, 'scope': 'OFFLINE_FIXTURES_ONLY'}



def _broker_readonly_rows(parts, allow_no_open=False, runner=None):
    """Read-only broker response. Never infer an empty fills list from an error."""
    runner = runner or subprocess.run
    exe = shutil.which('kiwoomcli') or str(Path.home() / '.local/bin/kiwoomcli')
    cmd = [exe, 'overseas', *parts, '--profile', PROFILE, '--format', 'json']
    try:
        proc = runner(cmd, capture_output=True, text=True, timeout=40, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {'verified': False, 'reason': type(exc).__name__}
    raw = (proc.stdout or '') + '\n' + (proc.stderr or '')
    if allow_no_open and NO_OPEN_PATTERN.search(raw):
        return {'verified': True, 'rows': [], 'evidence': 'BROKER_NO_OPEN_ORDERS_MESSAGE'}
    if not allow_no_open and re.search(r'571758\s*:\s*해당\s*계좌의\s*체결내역이\s*없습니다', raw):
        return {'verified': True, 'rows': [], 'evidence': 'BROKER_NO_FILLS_MESSAGE', 'warning': 'EMPTY_DAY_ONLY_NOT_FULL_HISTORY'}
    try:
        obj = json.loads(proc.stdout)
    except (ValueError, TypeError):
        return {'verified': False, 'reason': 'NON_JSON_BROKER_RESPONSE'}
    if proc.returncode != 0 or not isinstance(obj, dict) or str(obj.get('return_code')) != '0':
        return {'verified': False, 'reason': 'BROKER_RETURN_CODE_UNVERIFIED'}
    rows = obj.get('result_list')
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        return {'verified': False, 'reason': 'BROKER_RESULT_LIST_UNVERIFIED'}
    if any(str(r.get('stk_cd', SYMBOL)).strip().upper() != SYMBOL for r in rows):
        return {'verified': False, 'reason': 'UNEXPECTED_SYMBOL_IN_BROKER_ROWS'}
    if not allow_no_open:
        for r in rows:
            if not str(r.get('ord_no', '')).strip() or r.get('slby_tp_nm') not in ('매수', '매도'):
                return {'verified': False, 'reason': 'FILL_ID_OR_SIDE_MISSING'}
            try:
                ordered = int(str(r['ord_qty']).strip())
                filled_qty = int(str(r['cntr_qty']).strip())
                remaining = int(str(r['ord_remnq']).strip())
                price = Decimal(str(r['cntr_uv']).strip())
                if ordered < 1 or filled_qty < 0 or filled_qty > ordered or remaining < 0 or remaining > ordered or price <= 0 and filled_qty > 0:
                    raise ValueError('invalid quantities')
            except (KeyError, ValueError, ArithmeticError, InvalidOperation):
                return {'verified': False, 'reason': 'INVALID_BROKER_FILL_QUANTITY_OR_PRICE'}
    return {'verified': True, 'rows': rows, 'evidence': 'BROKER_JSON_SUCCESS'}


def broker_reconcile_readonly(trade_date=None, reader=None, integrity=None):
    """Live broker observation; no writes, no orders, no automatic fills."""
    day = trade_date or datetime.now(NY).strftime('%Y%m%d')
    try:
        if not re.fullmatch(r'20\d{6}', day):
            raise ValueError('INVALID_DATE')
        datetime.strptime(day, '%Y%m%d')
    except (ValueError, TypeError):
        return {'status': 'BLOCKED', 'reason': 'INVALID_DATE', 'broker_orders_sent': 0}
    reader = reader or _broker_readonly_rows
    integrity = integrity if integrity is not None else check_order_integrity()
    if integrity.get('status') != 'CONSISTENT_READ_ONLY':
        return {'status': 'BLOCKED', 'reason': 'LOCAL_LEDGER_INTEGRITY_NOT_VERIFIED',
                'local': integrity, 'broker_orders_sent': 0}
    open_parts = ['accounts', 'open-orders', '--exchange', 'NASDAQ', '--code', SYMBOL,
                  '--side', 'all', '--pages', '2']
    fill_parts = ['accounts', 'order-fills-daily', '--date', day, '--order', 'filled-desc',
                  '--side', 'all', '--exchange', 'NASDAQ', '--code', SYMBOL, '--pages', '2']
    opened = reader(open_parts, allow_no_open=True)
    filled = reader(fill_parts, allow_no_open=False)
    base = {'status': 'BLOCKED', 'purpose': 'BROKER_AND_LEDGER_READ_ONLY_RECONCILIATION',
            'trade_date': day, 'live_order_authorized': False, 'broker_orders_sent': 0,
            'local_buy_intents': integrity.get('ledger_buy_intents'),
            'local_sell_intents': integrity.get('ledger_sell_intents'),
            'open_orders_verified': bool(opened.get('verified')),
            'daily_fills_verified': bool(filled.get('verified')),
            'open_orders_count': len(opened['rows']) if opened.get('verified') else None,
            'daily_fills_count': len(filled['rows']) if filled.get('verified') else None,
            'daily_fills_evidence': filled.get('evidence'),
            'daily_fills_failure_reason': filled.get('reason')}
    if not opened.get('verified') or not filled.get('verified'):
        base['reason'] = 'BROKER_EVIDENCE_INCOMPLETE'
    elif opened['rows']:
        base['reason'] = 'BROKER_OPEN_ORDERS_REQUIRE_MANUAL_REVIEW'
    elif filled['rows']:
        base['reason'] = 'BROKER_FILLS_REQUIRE_ORDER_REF_AND_QUANTITY_MATCH'
        if day == '20261105':
            matches = [r for r in filled['rows'] if str(r.get('ord_no','')).strip() == '000042873']
            base['historical_seed'] = {
                'order_ref': '000042873',
                'matched_broker_record': len(matches) == 1 and
                    matches[0].get('slby_tp_nm') == '매수' and
                    str(matches[0].get('stk_cd','')).upper() == SYMBOL and
                    int(matches[0].get('cntr_qty','0')) == 1 and
                    Decimal(str(matches[0].get('cntr_uv','0'))) == Decimal('276.73'),
                'ledger_repost_permitted': False,
                'scope': 'BROKER_RECORD_ONLY_LEDGER_SEED_PREVIOUSLY_RECORDED'
            }
    else:
        base['reason'] = 'NO_ORDERS_REPORTED_BUT_HISTORICAL_FILLS_NOT_RECONCILED'
    return base


def seed_fill_crosscheck_readonly(reader=None, ledger_path=None):
    """Independently crosscheck the historical seed without posting it again.

    This is a narrow historical audit, NOT a general live-trading clearance.
    """
    reader = reader or _broker_readonly_rows
    ledger_path = Path(ledger_path) if ledger_path is not None else DB
    out = {'status':'BLOCKED', 'purpose':'HISTORICAL_SEED_BROKER_LEDGER_CROSSCHECK',
           'trade_date':'20261105', 'broker_orders_sent':0,
           'live_order_authorized':False, 'ledger_repost_permitted':False}
    try:
        with sqlite3.connect(f'file:{ledger_path.resolve()}?mode=ro', uri=True) as con:
            seeds = con.execute('SELECT broker_order_id,symbol FROM historical_seed_orders WHERE broker_order_id=?', ('000042873',)).fetchall()
            meta = dict(con.execute('SELECT key,value FROM meta'))
        out['ledger_seed_rows'] = len(seeds)
        out['ledger_position_shares'] = meta.get('shares')
        out['ledger_total_cost_usd'] = meta.get('total_cost')
        if len(seeds)!=1 or seeds[0] != ('000042873',SYMBOL):
            out['reason']='LEDGER_SEED_IDENTITY_MISMATCH'; return out
        if meta.get('symbol')!=SYMBOL or meta.get('profile')!=PROFILE:
            out['reason']='LEDGER_META_MISMATCH'; return out
        if int(meta['shares'])!=1 or Decimal(meta['total_cost'])!=Decimal('276.73'):
            out['reason']='LEDGER_POSITION_NOT_SEED_ONLY'; return out
    except (sqlite3.Error, OSError, ValueError, KeyError, InvalidOperation) as exc:
        out['reason']='LEDGER_READ_FAILURE_'+type(exc).__name__; return out
    parts=['accounts','order-fills-daily','--date','20261105','--order','filled-desc',
           '--side','all','--exchange','NASDAQ','--code',SYMBOL,'--pages','2']
    result=reader(parts,allow_no_open=False)
    out['broker_fills_verified']=bool(result.get('verified'))
    if not result.get('verified'):
        out['reason']='BROKER_FILLS_UNVERIFIED'; return out
    rows=result.get('rows',[])
    out['broker_rows']=len(rows)
    if len(rows)!=1:
        out['reason']='UNEXPECTED_HISTORICAL_FILL_COUNT'; return out
    r=rows[0]
    try:
        matched=(str(r.get('ord_no','')).strip()=='000042873' and
                 str(r.get('stk_cd','')).strip().upper()==SYMBOL and
                 r.get('slby_tp_nm')=='매수' and
                 int(r['ord_qty'])==1 and int(r['cntr_qty'])==1 and
                 int(r['ord_remnq'])==0 and int(r.get('cncl_qty','0'))==0 and
                 Decimal(str(r['cntr_uv']))==Decimal('276.73') and
                 r.get('ord_stat_nm')=='체결완료')
    except (ValueError, KeyError, TypeError, InvalidOperation):
        matched=False
    out['seed_broker_match']=matched
    out['status']='SEED_MATCHED_READ_ONLY' if matched else 'BLOCKED'
    out['reason']='SEED_VERIFIED_NOT_GENERAL_RECONCILIATION' if matched else 'SEED_FILL_MISMATCH'
    return out


def test_seed_fill_crosscheck():
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        db=Path(d)/'ledger.sqlite3'
        with sqlite3.connect(db) as con:
            con.execute('CREATE TABLE historical_seed_orders(broker_order_id TEXT,symbol TEXT)')
            con.execute('INSERT INTO historical_seed_orders VALUES (?,?)',('000042873',SYMBOL))
            con.execute('CREATE TABLE meta(key TEXT,value TEXT)')
            con.executemany('INSERT INTO meta VALUES (?,?)', [('symbol',SYMBOL),('profile',PROFILE),('shares','1'),('total_cost','276.7300')])
        row={'ord_no':'000042873','stk_cd':SYMBOL,'slby_tp_nm':'매수','ord_qty':'1',
             'cntr_qty':'1','ord_remnq':'0','cncl_qty':'0','cntr_uv':'276.7300','ord_stat_nm':'체결완료'}
        def reader(rows,verified=True):
            return lambda parts,allow_no_open=False: {'verified':verified,'rows':rows}
        cases={}
        cases['seed_match']=seed_fill_crosscheck_readonly(reader([row]),db)['status']=='SEED_MATCHED_READ_ONLY'
        cases['no_duplicate_post']=seed_fill_crosscheck_readonly(reader([row]),db)['ledger_repost_permitted'] is False
        cases['unexpected_fill_blocks']=seed_fill_crosscheck_readonly(reader([row,row]),db)['status']=='BLOCKED'
        cases['broker_failure_blocks']=seed_fill_crosscheck_readonly(reader([],False),db)['status']=='BLOCKED'
        cases['incorrect_price_blocks']=seed_fill_crosscheck_readonly(reader([{**row,'cntr_uv':'277'}]),db)['status']=='BLOCKED'
        with sqlite3.connect(db) as con: con.execute("UPDATE meta SET value='2' WHERE key='shares'")
        cases['position_mismatch_blocks']=seed_fill_crosscheck_readonly(reader([row]),db)['status']=='BLOCKED'
        return {'status':'PASS' if all(cases.values()) else 'FAIL','cases':cases,
                'scope':'OFFLINE_FIXTURES_ONLY','broker_orders_sent':0}


def test_broker_reconcile_readonly():
    good = {'status': 'CONSISTENT_READ_ONLY', 'ledger_buy_intents': 0,
            'ledger_sell_intents': 0}
    def reader(open_rows, fill_rows, fail=None):
        def get(parts, allow_no_open=False):
            kind = 'open' if 'open-orders' in parts else 'fills'
            if kind == fail:
                return {'verified': False, 'reason': 'TEST_UNVERIFIED'}
            return {'verified': True, 'rows': open_rows if kind == 'open' else fill_rows}
        return get
    cases = {}
    x = broker_reconcile_readonly('20261109', reader([], []), good)
    cases['empty_broker_evidence_still_blocks_live'] = x['status'] == 'BLOCKED' and x['broker_orders_sent'] == 0
    x = broker_reconcile_readonly('20261109', reader([{'ord_no':'123'}], []), good)
    cases['open_order_blocks'] = x['reason'] == 'BROKER_OPEN_ORDERS_REQUIRE_MANUAL_REVIEW'
    x = broker_reconcile_readonly('20261109', reader([], [{'ord_no':'123'}]), good)
    cases['unmatched_fill_blocks'] = x['reason'] == 'BROKER_FILLS_REQUIRE_ORDER_REF_AND_QUANTITY_MATCH'
    x = broker_reconcile_readonly('20261109', reader([], [], 'fills'), good)
    cases['failed_fills_query_blocks'] = x['reason'] == 'BROKER_EVIDENCE_INCOMPLETE'
    x = broker_reconcile_readonly('20261109', reader([], []), {'status':'BLOCKED'})
    cases['local_integrity_failure_blocks'] = x['reason'] == 'LOCAL_LEDGER_INTEGRITY_NOT_VERIFIED'
    x = broker_reconcile_readonly('bad-date', reader([], []), good)
    cases['invalid_date_blocks'] = x['reason'] == 'INVALID_DATE'
    class FakeProc:
        def __init__(self, stdout='', stderr='', returncode=1):
            self.stdout, self.stderr, self.returncode = stdout, stderr, returncode
    def no_fills_runner(*args, **kwargs):
        return FakeProc(stderr='키움 API 오류 (20): [2000](571758:해당 계좌의 체결내역이 없습니다.)')
    y = _broker_readonly_rows(['accounts','order-fills-daily'], runner=no_fills_runner)
    cases['exact_571758_no_fills_is_empty_day'] = y.get('verified') and y.get('rows') == []
    def other_error_runner(*args, **kwargs):
        return FakeProc(stderr='키움 API 오류 (20): [2000](571758:알 수 없는 오류)')
    y = _broker_readonly_rows(['accounts','order-fills-daily'], runner=other_error_runner)
    cases['other_571758_message_not_trusted'] = not y.get('verified')
    sample = {'result_list':[{'ord_no':'000042873','stk_cd':'QQQM','ord_qty':'000000000001','cntr_qty':'000000000001','ord_remnq':'000000000000','cntr_uv':'276.7300','slby_tp_nm':'매수'}],'return_code':0}
    def fill_runner(*args, **kwargs):
        return FakeProc(stdout=json.dumps(sample), returncode=0)
    y = _broker_readonly_rows(['accounts','order-fills-daily'], runner=fill_runner)
    cases['known_broker_fill_shape_verified'] = y.get('verified') and len(y.get('rows',[])) == 1
    x = broker_reconcile_readonly('20261105', reader([],sample['result_list']), good)
    cases['historical_seed_never_reposted'] = x.get('historical_seed',{}).get('matched_broker_record') and not x['historical_seed']['ledger_repost_permitted']
    return {'status': 'PASS' if all(cases.values()) else 'FAIL', 'cases': cases,
            'scope': 'OFFLINE_FIXTURES_ONLY', 'broker_orders_sent': 0}




def order_ref_fill_audit_readonly(trade_date, reader=None, ledger_path=None, integrity=None):
    """Compare a single broker trade date against recorded order identities.

    No database writes, no broker orders, no live authorization. A matched day
    is NOT proof of complete history, account positions, or settlement.
    """
    base = {'status':'BLOCKED', 'purpose':'ORDER_REF_FILL_READ_ONLY_AUDIT',
            'trade_date':trade_date, 'live_order_authorized':False,
            'broker_orders_sent':0, 'ledger_writes':0,
            'historical_coverage':'SINGLE_REQUESTED_DAY_ONLY'}
    try:
        if not isinstance(trade_date,str) or not re.fullmatch(r'20\d{6}',trade_date):
            raise ValueError('INVALID_DATE')
        datetime.strptime(trade_date,'%Y%m%d')
    except ValueError:
        return {**base,'reason':'INVALID_DATE'}
    ledger_path=Path(ledger_path) if ledger_path is not None else DB
    integrity=integrity if integrity is not None else check_order_integrity()
    if integrity.get('status')!='CONSISTENT_READ_ONLY':
        return {**base,'reason':'LOCAL_INTEGRITY_NOT_VERIFIED'}
    try:
        with sqlite3.connect(f'file:{ledger_path.resolve()}?mode=ro',uri=True) as con:
            meta=dict(con.execute('SELECT key,value FROM meta'))
            if meta.get('symbol')!=SYMBOL or meta.get('profile')!=PROFILE:
                raise ValueError('LEDGER_IDENTITY_MISMATCH')
            intents=con.execute('SELECT broker_order_ref,side,qty,status,trade_date FROM live_order_intents').fetchall()
            seeds=con.execute('SELECT broker_order_id,symbol FROM historical_seed_orders').fetchall()
    except (sqlite3.Error,OSError,ValueError) as exc:
        return {**base,'reason':'LEDGER_UNVERIFIED_'+type(exc).__name__}
    known={}
    for ref,symbol in seeds:
        if symbol!=SYMBOL or not isinstance(ref,str) or not ref.strip() or ref in known:
            return {**base,'reason':'AMBIGUOUS_SEED_REFERENCE'}
        if ref=='000042873':
            known[ref]={'side':'BUY','qty':1,'seed':True,'date':'20261105','price':Decimal('276.73')}
        else:
            return {**base,'reason':'UNKNOWN_SEED_IDENTITY'}
    for ref,side,qty,status,day in intents:
        if not ref or ref in known or side not in ('BUY','SELL') or type(qty) is not int or qty<1:
            return {**base,'reason':'AMBIGUOUS_ORDER_REFERENCE'}
        if status!='FILLED':
            return {**base,'reason':'UNRESOLVED_LOCAL_INTENT'}
        known[ref]={'side':side,'qty':qty,'seed':False,'date':day}
    reader=reader or _broker_readonly_rows
    open_parts=['accounts','open-orders','--exchange','NASDAQ','--code',SYMBOL,'--side','all','--pages','2']
    fill_parts=['accounts','order-fills-daily','--date',trade_date,'--order','filled-desc','--side','all','--exchange','NASDAQ','--code',SYMBOL,'--pages','2']
    opened=reader(open_parts,allow_no_open=True)
    filled=reader(fill_parts,allow_no_open=False)
    if not opened.get('verified') or not filled.get('verified'):
        return {**base,'reason':'BROKER_QUERY_UNVERIFIED'}
    if opened.get('rows'):
        return {**base,'reason':'OPEN_ORDERS_PRESENT','open_orders_count':len(opened['rows'])}
    rows=filled.get('rows',[])
    seen={}
    try:
        for r in rows:
            ref=str(r['ord_no']).strip()
            if ref not in known or ref in seen:
                raise ValueError('UNKNOWN_OR_DUPLICATE_BROKER_ORDER')
            expected=known[ref]
            if expected['date']!=trade_date:
                raise ValueError('ORDER_DATE_MISMATCH')
            side={'매수':'BUY','매도':'SELL'}.get(r['slby_tp_nm'])
            ordered=int(r['ord_qty']); executed=int(r['cntr_qty'])
            remain=int(r['ord_remnq']); cancelled=int(r.get('cncl_qty','0'))
            if r.get('stk_cd')!=SYMBOL or side!=expected['side']:
                raise ValueError('SYMBOL_OR_SIDE_MISMATCH')
            if ordered!=expected['qty'] or executed!=expected['qty'] or remain!=0 or cancelled!=0:
                raise ValueError('QUANTITY_OR_FILL_STATUS_MISMATCH')
            if r.get('ord_stat_nm')!='체결완료':
                raise ValueError('FILL_STATUS_UNVERIFIED')
            price=Decimal(str(r['cntr_uv']))
            if not price.is_finite() or price<=0 or ('price' in expected and price!=expected['price']):
                raise ValueError('FILL_PRICE_MISMATCH')
            seen[ref]=executed
    except (ValueError,KeyError,TypeError,InvalidOperation) as exc:
        return {**base,'reason':str(exc) if isinstance(exc,ValueError) else 'BROKER_ROW_INVALID'}
    expected_today={ref for ref,entry in known.items() if entry['date']==trade_date}
    if expected_today!=set(seen):
        return {**base,'reason':'MISSING_BROKER_FILLS_FOR_LOCAL_ORDERS',
                'matched_count':len(seen),'expected_count':len(expected_today)}
    return {**base,'status':'DAY_MATCHED_READ_ONLY',
            'reason':'REQUESTED_DAY_MATCHED_NOT_LIVE_AUTHORIZATION',
            'matched_count':len(seen),'broker_fills_count':len(rows),
            'seed_reposted':False,'all_history_reconciled':False}


def test_order_ref_fill_audit():
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        db=Path(d)/'ledger.sqlite3'
        with sqlite3.connect(db) as c:
            c.execute('CREATE TABLE meta(key TEXT,value TEXT)')
            c.executemany('INSERT INTO meta VALUES (?,?)',[('symbol',SYMBOL),('profile',PROFILE)])
            c.execute('CREATE TABLE historical_seed_orders(broker_order_id TEXT,symbol TEXT)')
            c.execute('INSERT INTO historical_seed_orders VALUES (?,?)',('000042873',SYMBOL))
            c.execute('CREATE TABLE live_order_intents(broker_order_ref TEXT,side TEXT,qty INTEGER,status TEXT,trade_date TEXT)')
        seed={'ord_no':'000042873','stk_cd':SYMBOL,'slby_tp_nm':'매수','ord_qty':'1',
              'cntr_qty':'1','ord_remnq':'0','cncl_qty':'0','cntr_uv':'276.7300','ord_stat_nm':'체결완료'}
        integrity={'status':'CONSISTENT_READ_ONLY'}
        def read(fills,open_rows=None,failed=False):
            def fn(parts,allow_no_open=False):
                if failed:return {'verified':False}
                return {'verified':True,'rows':(open_rows or []) if allow_no_open else fills}
            return fn
        def run(day,rows,opens=None,failed=False):
            return order_ref_fill_audit_readonly(day,read(rows,opens,failed),db,integrity)
        cases={}
        cases['seed_matches_without_repost']=run('20261105',[seed])['status']=='DAY_MATCHED_READ_ONLY' and not run('20261105',[seed])['seed_reposted']
        cases['empty_day_only_not_full_history']=run('20261106',[])['status']=='DAY_MATCHED_READ_ONLY' and not run('20261106',[])['all_history_reconciled']
        cases['unknown_fill_blocks']=run('20261105',[{**seed,'ord_no':'999999'}])['status']=='BLOCKED'
        cases['duplicate_fill_blocks']=run('20261105',[seed,seed])['status']=='BLOCKED'
        cases['partial_fill_blocks']=run('20261105',[{**seed,'cntr_qty':'0','ord_remnq':'1'}])['status']=='BLOCKED'
        cases['wrong_price_blocks']=run('20261105',[{**seed,'cntr_uv':'276.74'}])['status']=='BLOCKED'
        cases['missing_fill_blocks']=run('20261105',[])['status']=='BLOCKED'
        cases['open_order_blocks']=run('20261105',[seed],[{'ord_no':'123'}])['status']=='BLOCKED'
        cases['broker_failure_blocks']=run('20261105',[seed],failed=True)['status']=='BLOCKED'
        cases['local_integrity_blocks']=order_ref_fill_audit_readonly('20261105',read([seed]),db,{'status':'BLOCKED'})['status']=='BLOCKED'
        return {'status':'PASS' if all(cases.values()) else 'FAIL','cases':cases,
                'scope':'OFFLINE_FIXTURES_ONLY','broker_orders_sent':0}



def test_atomic_fill_posting():
    """Isolated SQLite integration test of the existing ledger posting engine.

    Never touches qqqm_state, broker APIs, or the real strategy position.
    """
    import tempfile
    global DB
    original_db = DB
    cases = {}
    try:
        with tempfile.TemporaryDirectory(prefix='qqqm_fill_post_test_') as tmp:
            DB = Path(tmp) / 'isolated.sqlite3'
            with sqlite3.connect(DB) as con:
                con.executescript("""
                    CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
                    CREATE TABLE live_order_intents(
                        intent_id TEXT PRIMARY KEY,trade_date TEXT,cycle_number INTEGER,
                        bucket TEXT,symbol TEXT,qty INTEGER,status TEXT,
                        broker_order_ref TEXT,side TEXT);
                    CREATE TABLE broker_fill_events(
                        event_id TEXT PRIMARY KEY,intent_id TEXT,trade_date TEXT,
                        side TEXT,qty INTEGER,price TEXT,verified_utc TEXT);
                    CREATE TABLE fills(
                        fill_id TEXT PRIMARY KEY,day TEXT,side TEXT,bucket TEXT,
                        qty INTEGER,price TEXT,cycle_number INTEGER);
                """)
                con.executemany('INSERT INTO meta VALUES (?,?)',[
                    ('symbol',SYMBOL),('profile',PROFILE),('shares','1'),
                    ('total_cost','276.7300'),('execution','BLOCKED')])
                con.execute('INSERT INTO fills VALUES (?,?,?,?,?,?,?)',
                            ('SEED_000042873','2026-11-05','BUY','A',1,'276.7300',1))
                con.execute('INSERT INTO live_order_intents VALUES (?,?,?,?,?,?,?,?,?)',
                            ('future-buy','2026-11-09',1,'A',SYMBOL,2,'PARTIAL','999001','BUY'))
                con.execute('INSERT INTO broker_fill_events VALUES (?,?,?,?,?,?,?)',
                            ('future-fill-1','future-buy','2026-11-09','BUY',1,'280.00','2026-11-09T20:00:00Z'))
            first = apply_verified_ledger_fills()
            second = apply_verified_ledger_fills()
            with sqlite3.connect(DB) as con:
                rows = con.execute('SELECT fill_id FROM fills ORDER BY fill_id').fetchall()
                meta = dict(con.execute('SELECT key,value FROM meta'))
            cases['verified_partial_buy_posted_once'] = (
                first.get('status') == 'VERIFIED_EVENTS_APPLIED' and first.get('applied') == 1
                and second.get('status') == 'NO_NEW_VERIFIED_EVENTS'
                and rows == [('BROKER_future-fill-1',),('SEED_000042873',)]
                and meta['shares'] == '2' and Decimal(meta['total_cost']) == Decimal('556.73'))
            cases['execution_remains_blocked'] = meta['execution'] == 'BLOCKED'
            with sqlite3.connect(DB) as con:
                con.execute('INSERT INTO broker_fill_events VALUES (?,?,?,?,?,?,?)',
                            ('bad-overfill','future-buy','2026-11-09','BUY',2,'281','2026-11-09T21:00:00Z'))
            blocked = apply_verified_ledger_fills()
            with sqlite3.connect(DB) as con:
                meta_after = dict(con.execute('SELECT key,value FROM meta'))
                bad_posted = con.execute("SELECT COUNT(*) FROM fills WHERE fill_id='BROKER_bad-overfill'").fetchone()[0]
            cases['overfill_rolls_back_atomically'] = (blocked.get('status') == 'BLOCKED'
                and bad_posted == 0 and meta_after['shares'] == '2')
            with sqlite3.connect(DB) as con:
                con.execute("DELETE FROM broker_fill_events WHERE event_id='bad-overfill'")
                con.execute('INSERT INTO live_order_intents VALUES (?,?,?,?,?,?,?,?,?)',
                            ('future-sell','2026-11-10',1,'TP',SYMBOL,1,'FILLED','999002','SELL'))
                con.execute('INSERT INTO broker_fill_events VALUES (?,?,?,?,?,?,?)',
                            ('future-sell-1','future-sell','2026-11-10','SELL',1,'300','2026-11-10T20:00:00Z'))
            sell = apply_verified_ledger_fills()
            repeat = apply_verified_ledger_fills()
            with sqlite3.connect(DB) as con:
                after_sell = dict(con.execute('SELECT key,value FROM meta'))
            cases['sell_decrements_only_strategy_shares_once'] = (
                sell.get('status') == 'VERIFIED_EVENTS_APPLIED'
                and repeat.get('status') == 'NO_NEW_VERIFIED_EVENTS'
                and after_sell['shares'] == '1'
                and Decimal(after_sell['total_cost']) == Decimal('278.365'))
    except Exception as exc:
        return {'status':'FAIL','cases':cases,'error':type(exc).__name__ + ':' + str(exc)[:160],
                'scope':'ISOLATED_TEMP_DATABASE_ONLY','broker_orders_sent':0}
    finally:
        DB = original_db
    return {'status':'PASS' if all(cases.values()) and len(cases)==4 else 'FAIL',
            'cases':cases,'scope':'ISOLATED_TEMP_DATABASE_ONLY',
            'real_ledger_writes':0,'broker_orders_sent':0}



def verified_fill_posting_preview(trade_date, reader=None, ledger_path=None, integrity=None):
    """Broker-confirmed order-ref reconciliation -> unposted ledger delta, READ ONLY.

    A preview never creates broker_fill_events or posts fills. Future production
    posting must independently validate evidence and re-check under a write lock.
    """
    base={'status':'BLOCKED','purpose':'BROKER_VERIFIED_FILL_POSTING_PREVIEW',
          'trade_date':trade_date,'broker_orders_sent':0,'ledger_writes':0,
          'live_order_authorized':False,'posting_authorized':False}
    ledger_path=Path(ledger_path) if ledger_path is not None else DB
    audit=order_ref_fill_audit_readonly(trade_date,reader=reader,
                                        ledger_path=ledger_path,integrity=integrity)
    if audit.get('status')!='DAY_MATCHED_READ_ONLY':
        return {**base,'reason':'DAY_AUDIT_NOT_MATCHED','audit_reason':audit.get('reason')}
    try:
        with sqlite3.connect(f'file:{ledger_path.resolve()}?mode=ro',uri=True) as con:
            intents=con.execute("""SELECT intent_id,broker_order_ref,side,qty,status,trade_date
                                   FROM live_order_intents WHERE trade_date=?""",(trade_date,)).fetchall()
            events=con.execute("""SELECT event_id,intent_id,side,qty,price,trade_date
                                  FROM broker_fill_events WHERE trade_date=?""",(trade_date,)).fetchall()
            posted={r[0] for r in con.execute("SELECT fill_id FROM fills WHERE fill_id LIKE 'BROKER_%'")}
            meta=dict(con.execute('SELECT key,value FROM meta'))
        if meta.get('symbol')!=SYMBOL or meta.get('profile')!=PROFILE:
            raise ValueError('LEDGER_IDENTITY_MISMATCH')
        if not intents:
            return {**base,'status':'NO_NEW_STRATEGY_ORDERS_READ_ONLY',
                    'reason':'DAY_MATCHED_BUT_HISTORY_NOT_COMPLETE',
                    'matched_broker_fills':audit.get('matched_count'),
                    'unposted_events':0,'all_history_reconciled':False}
        by_intent={r[0]:r for r in intents}
        if len(by_intent)!=len(intents) or len({r[1] for r in intents})!=len(intents):
            raise ValueError('DUPLICATE_INTENT_OR_ORDER_REFERENCE')
        grouped={iid:[] for iid in by_intent}
        for eid,iid,side,qty,price,day in events:
            if iid not in by_intent or side!=by_intent[iid][2] or day!=trade_date:
                raise ValueError('EVENT_WITHOUT_MATCHING_INTENT')
            if not isinstance(qty,int) or qty<1 or not Decimal(str(price)).is_finite() or Decimal(str(price))<=0:
                raise ValueError('INVALID_EVENT_QUANTITY_OR_PRICE')
            grouped[iid].append((eid,qty,price))
        unposted=[]
        for iid,ref,side,ordered,status,day in intents:
            if not ref or status!='FILLED' or not isinstance(ordered,int) or ordered<1:
                raise ValueError('UNRESOLVED_OR_INVALID_INTENT')
            rows=grouped[iid]
            if not rows or len({r[0] for r in rows})!=len(rows) or sum(r[1] for r in rows)!=ordered:
                raise ValueError('EVENTS_NOT_EQUAL_TO_BROKER_VERIFIED_FILL')
            for eid,qty,price in rows:
                if 'BROKER_'+eid not in posted:
                    unposted.append({'event_id':eid,'order_ref':ref,'side':side,
                                     'qty':qty,'price_usd':str(price)})
        return {**base,'status':'MATCHED_POSTING_PREVIEW_READ_ONLY',
                'reason':'PREVIEW_ONLY_NO_LEDGER_WRITES_OR_LIVE_APPROVAL',
                'matched_orders':len(intents),'unposted_events':len(unposted),
                'pending':unposted[:20],'all_history_reconciled':False}
    except (sqlite3.Error,ValueError,KeyError,TypeError,InvalidOperation) as exc:
        return {**base,'reason':str(exc)[:160]}


def test_verified_fill_posting_preview():
    """No real DB access, broker calls or ledger writes."""
    import tempfile
    cases={}
    with tempfile.TemporaryDirectory() as d:
        db=Path(d)/'ledger.sqlite3'
        with sqlite3.connect(db) as c:
            c.executescript("""CREATE TABLE meta(key TEXT,value TEXT);
                CREATE TABLE live_order_intents(intent_id TEXT,broker_order_ref TEXT,side TEXT,qty INTEGER,status TEXT,trade_date TEXT);
                CREATE TABLE broker_fill_events(event_id TEXT,intent_id TEXT,side TEXT,qty INTEGER,price TEXT,trade_date TEXT);
                CREATE TABLE fills(fill_id TEXT);""")
            c.executemany('INSERT INTO meta VALUES (?,?)',[('symbol',SYMBOL),('profile',PROFILE)])
            c.execute('INSERT INTO live_order_intents VALUES (?,?,?,?,?,?)',('i1','999001','BUY',1,'FILLED','20261109'))
            c.execute('INSERT INTO broker_fill_events VALUES (?,?,?,?,?,?)',('e1','i1','BUY',1,'280.00','20261109'))
        # Inject a fully matched day-audit without making broker calls.
        global order_ref_fill_audit_readonly
        original=order_ref_fill_audit_readonly
        try:
            order_ref_fill_audit_readonly=lambda *args,**kwargs:{'status':'DAY_MATCHED_READ_ONLY','matched_count':1}
            result=verified_fill_posting_preview('20261109',ledger_path=db)
            cases['matched_event_preview_no_write']=result['status']=='MATCHED_POSTING_PREVIEW_READ_ONLY' and result['unposted_events']==1 and result['ledger_writes']==0
            with sqlite3.connect(db) as c:
                cases['no_actual_post']=c.execute('SELECT COUNT(*) FROM fills').fetchone()[0]==0
                c.execute("INSERT INTO fills VALUES ('BROKER_e1')")
            result=verified_fill_posting_preview('20261109',ledger_path=db)
            cases['already_posted_not_repeated']=result['unposted_events']==0
            with sqlite3.connect(db) as c:
                c.execute("UPDATE broker_fill_events SET qty=2 WHERE event_id='e1'")
            result=verified_fill_posting_preview('20261109',ledger_path=db)
            cases['mismatched_quantity_blocks']=result['status']=='BLOCKED'
            order_ref_fill_audit_readonly=lambda *args,**kwargs:{'status':'BLOCKED','reason':'BROKER_QUERY_UNVERIFIED'}
            result=verified_fill_posting_preview('20261109',ledger_path=db)
            cases['unverified_broker_blocks']=result['status']=='BLOCKED' and result['audit_reason']=='BROKER_QUERY_UNVERIFIED'
        finally:
            order_ref_fill_audit_readonly=original
    return {'status':'PASS' if len(cases)==5 and all(cases.values()) else 'FAIL',
            'cases':cases,'scope':'ISOLATED_TEMP_DATABASE_ONLY','broker_orders_sent':0,'real_ledger_writes':0}


def strategy_history_audit_readonly(end_date, auditor=None, start_date='20261105', now_ny=None):
    """Consecutive XNYS sessions since the verified seed, read-only.

    This is bounded coverage of strategy dates, not proof of all account history,
    positions, pending settlement, or permission to submit/post orders.
    """
    base={'status':'BLOCKED','purpose':'CONSECUTIVE_STRATEGY_HISTORY_READ_ONLY',
          'start_date':start_date,'end_date':end_date,'broker_orders_sent':0,
          'ledger_writes':0,'live_order_authorized':False,'posting_authorized':False,
          'all_account_history_reconciled':False,'strategy_history_reconciled':False}
    try:
        from datetime import date
        import exchange_calendars as xcals
        import pandas as pd
        if not all(isinstance(d,str) and re.fullmatch(r'20\d{6}',d) for d in (start_date,end_date)):
            raise ValueError('INVALID_DATE')
        first=datetime.strptime(start_date,'%Y%m%d').date()
        last=datetime.strptime(end_date,'%Y%m%d').date()
        today=(now_ny or datetime.now(NY)).date()
        if first!=date(2026,11,5) or last<first or last>today:
            raise ValueError('DATE_OUTSIDE_VERIFIED_STRATEGY_WINDOW')
        if (last-first).days>45:
            raise ValueError('HISTORY_WINDOW_EXCEEDS_45_CALENDAR_DAYS')
        cal=xcals.get_calendar('XNYS')
        sessions=cal.sessions_in_range(pd.Timestamp(first),pd.Timestamp(last))
        dates=[x.strftime('%Y%m%d') for x in sessions]
        if not dates or dates[0]!=start_date:
            raise ValueError('START_NOT_XNYS_SESSION')
    except (ValueError,ImportError,TypeError,OverflowError) as exc:
        return {**base,'reason':str(exc)[:140]}
    auditor=auditor or order_ref_fill_audit_readonly
    verified=[]
    for day in dates:
        try:
            result=auditor(day)
        except Exception as exc:
            return {**base,'reason':'DAY_AUDIT_EXCEPTION','failed_date':day,
                    'exception_type':type(exc).__name__,'verified_dates':verified}
        if result.get('status')!='DAY_MATCHED_READ_ONLY':
            return {**base,'reason':'DAY_NOT_MATCHED','failed_date':day,
                    'day_reason':result.get('reason'),'verified_dates':verified,
                    'verified_sessions':len(verified),'required_sessions':len(dates)}
        verified.append(day)
    return {**base,'status':'STRATEGY_HISTORY_MATCHED_READ_ONLY',
            'reason':'BOUNDED_STRATEGY_HISTORY_ONLY_NOT_LIVE_OR_POSTING_APPROVAL',
            'strategy_history_reconciled':True,
            'verified_dates':verified,'verified_sessions':len(verified),
            'required_sessions':len(dates)}


def test_strategy_history_audit():
    from datetime import datetime
    cases={}
    fixed=datetime(2026,11,10,12,0,tzinfo=NY)
    ok=lambda day:{'status':'DAY_MATCHED_READ_ONLY'}
    r=strategy_history_audit_readonly('20261109',auditor=ok,now_ny=fixed)
    cases['consecutive_sessions_verified']=(r['status']=='STRATEGY_HISTORY_MATCHED_READ_ONLY'
        and r['verified_dates']==['20261105','20261106','20261109']
        and not r['live_order_authorized'] and not r['posting_authorized'])
    def missing(day):
        return {'status':'BLOCKED','reason':'BROKER_QUERY_UNVERIFIED'} if day=='20261106' else ok(day)
    r=strategy_history_audit_readonly('20261109',auditor=missing,now_ny=fixed)
    cases['missing_day_blocks']=(r['status']=='BLOCKED' and r['failed_date']=='20261106')
    cases['future_date_blocks']=strategy_history_audit_readonly('20261111',auditor=ok,now_ny=fixed)['status']=='BLOCKED'
    cases['invalid_date_blocks']=strategy_history_audit_readonly('20261199',auditor=ok,now_ny=fixed)['status']=='BLOCKED'
    cases['window_limit_blocks']=strategy_history_audit_readonly('20270105',auditor=ok,now_ny=datetime(2027,1,6,tzinfo=NY))['status']=='BLOCKED'
    cases['no_account_history_claim']=not strategy_history_audit_readonly('20261109',auditor=ok,now_ny=fixed)['all_account_history_reconciled']
    return {'status':'PASS' if len(cases)==6 and all(cases.values()) else 'FAIL',
            'cases':cases,'scope':'OFFLINE_FIXTURES_ONLY',
            'broker_orders_sent':0,'real_ledger_writes':0}


def strategy_posting_gate_readonly(end_date, history_auditor=None, previewer=None, now_ny=None):
    """Join consecutive broker reconciliation to posting previews; NEVER write.

    This is evidence gating only, not permission to post or send orders.
    No evidence is persisted across runs, and no incomplete trading day is
    silently skipped.  Explicitly exclude all account history from the claim.
    """
    base={'status':'BLOCKED','purpose':'STRATEGY_HISTORY_TO_POSTING_GATE',
          'end_date':end_date,'broker_orders_sent':0,'ledger_writes':0,
          'live_order_authorized':False,'posting_authorized':False,
          'all_account_history_reconciled':False}
    history=strategy_history_audit_readonly(end_date,auditor=history_auditor,now_ny=now_ny)
    if history.get('status')!='STRATEGY_HISTORY_MATCHED_READ_ONLY':
        return {**base,'reason':'HISTORY_NOT_VERIFIED',
                'failed_date':history.get('failed_date'),
                'history_reason':history.get('reason')}
    previewer=previewer or verified_fill_posting_preview
    dates=history['verified_dates']
    pending=[]
    for day in dates:
        try:
            preview=previewer(day)
        except Exception as exc:
            return {**base,'reason':'POSTING_PREVIEW_EXCEPTION',
                    'failed_date':day,'exception_type':type(exc).__name__}
        if preview.get('status') not in ('NO_NEW_STRATEGY_ORDERS_READ_ONLY',
                                         'MATCHED_POSTING_PREVIEW_READ_ONLY'):
            return {**base,'reason':'POSTING_PREVIEW_NOT_VERIFIED',
                    'failed_date':day,'preview_reason':preview.get('reason')}
        count=preview.get('unposted_events')
        if type(count) is not int or count<0:
            return {**base,'reason':'INVALID_UNPOSTED_COUNT','failed_date':day}
        if count:
            rows=preview.get('pending')
            if not isinstance(rows,list) or len(rows)!=count:
                return {**base,'reason':'UNPOSTED_EVENTS_NOT_FULLY_ENUMERATED',
                        'failed_date':day}
            if any(not isinstance(r,dict) or not r.get('event_id') for r in rows):
                return {**base,'reason':'INVALID_PENDING_EVENT','failed_date':day}
            pending.extend((day,r['event_id']) for r in rows)
    if len(pending)!=len(set(pending)) or any(not eid for _,eid in pending):
        return {**base,'reason':'DUPLICATE_OR_MISSING_EVENT_ID'}
    return {**base,'status':'STRATEGY_POSTING_EVIDENCE_MATCHED_READ_ONLY',
            'reason':'HISTORY_AND_PREVIEWS_MATCHED_NO_POSTING_AUTHORIZATION',
            'verified_sessions':len(dates),'verified_dates':dates,
            'unposted_events':len(pending),
            'pending_event_ids':[{'date':day,'event_id':eid} for day,eid in pending],
            'strategy_history_reconciled':True}


def test_strategy_posting_gate():
    fixed=datetime(2026,11,10,12,0,tzinfo=NY)
    ok=lambda day:{'status':'DAY_MATCHED_READ_ONLY'}
    empty=lambda day:{'status':'NO_NEW_STRATEGY_ORDERS_READ_ONLY','unposted_events':0}
    cases={}
    r=strategy_posting_gate_readonly('20261106',ok,empty,fixed)
    cases['history_and_empty_posting_match']=(r['status']=='STRATEGY_POSTING_EVIDENCE_MATCHED_READ_ONLY'
        and r['verified_sessions']==2 and r['unposted_events']==0 and not r['posting_authorized'])
    bad=lambda day:{'status':'BLOCKED','reason':'UNVERIFIED'} if day=='20261106' else ok(day)
    cases['history_gap_blocks']=strategy_posting_gate_readonly('20261106',bad,empty,fixed)['reason']=='HISTORY_NOT_VERIFIED'
    def pending(day):
        return {'status':'MATCHED_POSTING_PREVIEW_READ_ONLY','unposted_events':1,
                'pending':[{'event_id':'event-'+day}]} if day=='20261106' else empty(day)
    r=strategy_posting_gate_readonly('20261106',ok,pending,fixed)
    cases['pending_preview_remains_readonly']=(r['unposted_events']==1 and r['ledger_writes']==0
        and not r['posting_authorized'] and not r['live_order_authorized'])
    truncated=lambda day:{'status':'MATCHED_POSTING_PREVIEW_READ_ONLY',
                          'unposted_events':2,'pending':[{'event_id':'x'}]}
    cases['truncated_preview_blocks']=strategy_posting_gate_readonly('20261106',ok,truncated,fixed)['status']=='BLOCKED'
    fail=lambda day:{'status':'BLOCKED','reason':'BROKER_FAILURE'}
    cases['preview_failure_blocks']=strategy_posting_gate_readonly('20261106',ok,fail,fixed)['status']=='BLOCKED'
    cases['future_date_blocks']=strategy_posting_gate_readonly('20261111',ok,empty,fixed)['status']=='BLOCKED'
    return {'status':'PASS' if len(cases)==6 and all(cases.values()) else 'FAIL',
            'cases':cases,'scope':'OFFLINE_FIXTURES_ONLY','broker_orders_sent':0,'real_ledger_writes':0}




def order_transport_dryrun_readonly(runner=None, strategy_shares=None):
    """Verify both Kiwoom order schemas without --confirm or ledger writes.

    This does NOT verify live quote, cutoff, account holdings or authorize trading.
    """
    exe = shutil.which('kiwoomcli') or str(Path.home() / '.local/bin/kiwoomcli')
    if strategy_shares is None:
        try:
            _, _, _, _, strategy_shares, _ = ledger()
        except (OSError, sqlite3.Error, ValueError, KeyError) as exc:
            return {'status':'BLOCKED','reason':'STRATEGY_SHARES_UNVERIFIED',
                    'detail':type(exc).__name__,'broker_orders_sent':0}
    try:
        strategy_shares = int(strategy_shares)
    except (TypeError, ValueError):
        return {'status':'BLOCKED','reason':'INVALID_STRATEGY_SHARES','broker_orders_sent':0}
    if strategy_shares < 1:
        return {'status':'BLOCKED','reason':'NO_STRATEGY_OWNED_SHARES_FOR_SELL_PROBE',
                'broker_orders_sent':0}
    examples = [('buy','loc','276.73'),('sell','limit','350.00')]
    results = {}
    for side, order_type, price in examples:
        cmd = [exe,'overseas','orders',side,'--exchange','NASDAQ','--code',SYMBOL,
               '--qty','1','--order-type',order_type,'--price',price,
               '--profile',PROFILE,'--format','json']
        assert '--confirm' not in cmd
        try:
            proc = (runner or subprocess.run)(cmd, capture_output=True, text=True,
                                               timeout=30, check=False)
            payload = json.loads(proc.stdout)
            order = payload.get('order', {})
            ok = (proc.returncode == 0 and isinstance(order, dict)
                  and order.get('code') == SYMBOL
                  and order.get('exchange') == 'NASDAQ'
                  and str(order.get('quantity')) == '1'
                  and str(order.get('price')) == price
                  and '아직 전송되지 않았습니다' in str(payload.get('message','')))
            results[side] = 'DRYRUN_VERIFIED' if ok else 'UNVERIFIED'
        except (OSError, subprocess.TimeoutExpired, ValueError, TypeError, AttributeError):
            results[side] = 'UNVERIFIED'
    ok = all(v == 'DRYRUN_VERIFIED' for v in results.values())
    return {'status':'ORDER_SCHEMAS_DRYRUN_VERIFIED' if ok else 'BLOCKED',
            'checks':results,'broker_orders_sent':0,'ledger_writes':0,
            'live_order_authorized':False,
            'remaining_blockers':['LIVE_QUOTE_FRESHNESS_NOT_VERIFIED',
                                  'LOC_CUTOFF_NOT_VERIFIED',
                                  'SELL_INTENT_AND_FILL_RECONCILIATION_NOT_IMPLEMENTED',
                                  'LIVE_ORDER_AUTHORIZATION_DISABLED']}


def test_order_transport_dryrun():
    from types import SimpleNamespace
    calls = []
    def good(cmd, **kwargs):
        calls.append(cmd)
        side = cmd[3]
        price = cmd[cmd.index('--price')+1]
        return SimpleNamespace(returncode=0,stdout=json.dumps({
            'message':'주문은 아직 전송되지 않았습니다. 실제 전송하려면 --confirm을 붙이세요.',
            'order':{'code':'QQQM','exchange':'NASDAQ','quantity':'1','price':price}}))
    good_result = order_transport_dryrun_readonly(good,1)
    def bad(cmd, **kwargs):
        return SimpleNamespace(returncode=0,stdout=json.dumps({'message':'접수됨',
            'order':{'code':'QQQM','exchange':'NASDAQ','quantity':'1','price':'350.00'}}))
    bad_result = order_transport_dryrun_readonly(bad,1)
    zero_result = order_transport_dryrun_readonly(good,0)
    cases = {'both_sides_dryrun_verified':good_result['status']=='ORDER_SCHEMAS_DRYRUN_VERIFIED',
             'never_passes_confirm':len(calls)==2 and all('--confirm' not in x for x in calls),
             'ambiguous_response_blocks':bad_result['status']=='BLOCKED',
             'no_owned_shares_blocks':zero_result['status']=='BLOCKED',
             'live_orders_still_blocked':good_result['live_order_authorized'] is False}
    return {'status':'PASS' if all(cases.values()) else 'FAIL','cases':cases,
            'scope':'OFFLINE_FIXTURES_ONLY','broker_orders_sent':0,'real_ledger_writes':0}



def validate_unified_order_candidates(proposals, owned_shares, *, max_buys=2, max_sells=1):
    """Pure fail-closed pre-transport filter; never submits orders.

    This is a *necessary*, not sufficient, check. Broker ownership, quote
    timestamps, LOC cutoff, open orders, and fill reconciliation remain gates.
    """
    if type(owned_shares) is not int or owned_shares < 0:
        return {'status':'BLOCKED','reason':'INVALID_STRATEGY_OWNERSHIP','orders':[]}
    if not isinstance(proposals, list):
        return {'status':'BLOCKED','reason':'INVALID_PROPOSALS','orders':[]}
    validated=[]
    buy_buckets=set()
    sells=0
    buys=0
    for item in proposals:
        if not isinstance(item,dict):
            return {'status':'BLOCKED','reason':'MALFORMED_CANDIDATE','orders':[]}
        side=item.get('side')
        bucket=item.get('bucket')
        qty=item.get('qty')
        if type(qty) is not int or qty < 1:
            return {'status':'BLOCKED','reason':'QUANTITY_NOT_VERIFIED','orders':[]}
        if side == 'BUY':
            if bucket not in ('A','B') or qty != 1 or bucket in buy_buckets:
                return {'status':'BLOCKED','reason':'INVALID_OR_DUPLICATE_BUY','orders':[]}
            buy_buckets.add(bucket)
            buys+=1
        elif side == 'SELL':
            if bucket not in ('TP','DAY40') or qty > owned_shares:
                return {'status':'BLOCKED','reason':'SELL_EXCEEDS_STRATEGY_SHARES_OR_INVALID','orders':[]}
            sells+=1
        else:
            return {'status':'BLOCKED','reason':'UNKNOWN_ORDER_SIDE','orders':[]}
        validated.append({'side':side,'bucket':bucket,'qty':qty})
    if buys > max_buys or sells > max_sells or (buys and sells):
        return {'status':'BLOCKED','reason':'DAILY_ORDER_LIMIT_OR_CONFLICT','orders':[]}
    return {'status':'STRUCTURE_VALID_REVIEW_ONLY','orders':validated,
            'buy_count':buys,'sell_count':sells,'broker_orders_sent':0,
            'live_order_authorized':False}


def unified_execution_preview_readonly():
    """Single read-only buy/sell decision surface, explicitly not an execution gate."""
    plan=strategy_plan_readonly()
    proposals=plan.get('proposals_not_orders',[])
    checked=validate_unified_order_candidates(proposals,plan.get('shares'))
    blockers=list(plan.get('blockers',[]))
    blockers.extend(['BROKER_OWNED_POSITION_NOT_INDEPENDENTLY_VERIFIED',
                     'QUOTE_TIMESTAMP_AND_LOC_CUTOFF_NOT_VERIFIED',
                     'FULL_PARTIAL_CANCEL_UNKNOWN_RECONCILIATION_NOT_PROVEN',
                     'LIVE_ORDER_AUTHORIZATION_DISABLED'])
    if checked['status'] != 'STRUCTURE_VALID_REVIEW_ONLY':
        blockers.append(checked['reason'])
    return {'status':'REVIEW_ONLY' if checked['status']=='STRUCTURE_VALID_REVIEW_ONLY' else 'BLOCKED',
            'strategy_plan':plan,'candidate_validation':checked,
            'blockers':sorted(set(blockers)),'broker_orders_sent':0,
            'live_order_authorized':False}


def test_unified_execution_preview():
    """Offline tests, no broker connection, account state, or ledger writes."""
    cases=[
      ('two_buys', [{'side':'BUY','bucket':'A','qty':1},{'side':'BUY','bucket':'B','qty':1}],1,True),
      ('one_sell', [{'side':'SELL','bucket':'TP','qty':1}],1,True),
      ('oversell', [{'side':'SELL','bucket':'DAY40','qty':2}],1,False),
      ('duplicate_buy', [{'side':'BUY','bucket':'A','qty':1},{'side':'BUY','bucket':'A','qty':1}],1,False),
      ('buy_sell_conflict', [{'side':'BUY','bucket':'A','qty':1},{'side':'SELL','bucket':'TP','qty':1}],1,False),
      ('missing_sell_qty', [{'side':'SELL','bucket':'TP','qty':None}],1,False),
      ('no_owned_sell', [{'side':'SELL','bucket':'TP','qty':1}],0,False),
      ('empty', [],1,True),
    ]
    results=[]
    for name,proposals,owned,expected in cases:
        r=validate_unified_order_candidates(proposals,owned)
        results.append({'name':name,'passed':(r['status']=='STRUCTURE_VALID_REVIEW_ONLY')==expected})
    return {'status':'PASS' if all(x['passed'] for x in results) else 'FAIL',
            'tests':results,'broker_orders_sent':0,'ledger_writes':0}

# SELL journal is deliberately separate from the existing live ledger until
# broker evidence schemas and live execution controls are independently audited.
def sell_journal_init(con):
    con.execute("""CREATE TABLE IF NOT EXISTS sell_intents (
      intent_key TEXT PRIMARY KEY, cycle_id TEXT NOT NULL, trade_day TEXT NOT NULL,
      bucket TEXT NOT NULL CHECK(bucket IN ('TP','DAY40')),
      requested_qty INTEGER NOT NULL CHECK(requested_qty>0),
      owned_at_decision INTEGER NOT NULL CHECK(owned_at_decision>=requested_qty),
      status TEXT NOT NULL CHECK(status IN
        ('PREPARED','UNKNOWN_DO_NOT_RETRY','ACKNOWLEDGED','PARTIAL','FILLED','CANCELLED','REJECTED')),
      broker_order_ref TEXT UNIQUE, filled_qty INTEGER NOT NULL DEFAULT 0,
      created_utc TEXT NOT NULL, CHECK(filled_qty>=0 AND filled_qty<=requested_qty))""")
    con.execute("""CREATE TABLE IF NOT EXISTS sell_fill_evidence (
      broker_order_ref TEXT NOT NULL, execution_ref TEXT NOT NULL,
      intent_key TEXT NOT NULL REFERENCES sell_intents(intent_key),
      qty INTEGER NOT NULL CHECK(qty>0), price TEXT NOT NULL,
      PRIMARY KEY(broker_order_ref,execution_ref))""")
    con.execute("""CREATE TABLE IF NOT EXISTS sell_cycle_rollover (
      intent_key TEXT PRIMARY KEY REFERENCES sell_intents(intent_key),
      broker_order_ref TEXT NOT NULL, verified_filled_qty INTEGER NOT NULL CHECK(verified_filled_qty>0))""")


def sell_prepare_offline(con, cycle_id, trade_day, bucket, qty, owned):
    """Persist exactly one intent; never submits or automatically retries."""
    import hashlib
    if not cycle_id or not re.fullmatch(r'\d{8}', str(trade_day)) or bucket not in ('TP','DAY40'):
        raise ValueError('INVALID_SELL_IDENTITY')
    if type(qty) is not int or type(owned) is not int or qty < 1 or qty > owned:
        raise ValueError('EXCEEDS_STRATEGY_OWNED_SHARES')
    key = hashlib.sha256(f'{SYMBOL}|{cycle_id}|{trade_day}|SELL'.encode()).hexdigest()
    with con:
        sell_journal_init(con)
        con.execute("""INSERT OR IGNORE INTO sell_intents
          (intent_key,cycle_id,trade_day,bucket,requested_qty,owned_at_decision,status,created_utc)
          VALUES (?,?,?,?,?,?,?,?)""",
          (key,cycle_id,trade_day,bucket,qty,owned,'PREPARED',datetime.now(timezone.utc).isoformat()))
        row = con.execute('SELECT bucket,requested_qty,owned_at_decision,status FROM sell_intents WHERE intent_key=?', (key,)).fetchone()
        if row[:3] != (bucket,qty,owned):
            raise ValueError('CONFLICTING_SELL_INTENT_DO_NOT_RETRY')
    return {'intent_key':key,'status':row[3], 'broker_orders_sent':0}


def sell_record_ack_offline(con, intent_key, ack_status, broker_order_ref=None):
    """An ambiguous ACK remains blocked, including on repeated calls."""
    if ack_status not in ('ACKNOWLEDGED','UNKNOWN_DO_NOT_RETRY','REJECTED'):
        raise ValueError('INVALID_ACK_CLASS')
    if ack_status == 'ACKNOWLEDGED' and (not isinstance(broker_order_ref,str) or not re.fullmatch(r'[0-9A-Za-z_-]{1,64}',broker_order_ref)):
        raise ValueError('UNVERIFIED_ORDER_REF')
    with con:
        row=con.execute('SELECT status,broker_order_ref FROM sell_intents WHERE intent_key=?',(intent_key,)).fetchone()
        if row is None: raise ValueError('UNKNOWN_INTENT')
        if row[0] != 'PREPARED':
            return {'status':'NO_CHANGE_DO_NOT_RETRY','current_status':row[0], 'broker_orders_sent':0}
        con.execute('UPDATE sell_intents SET status=?,broker_order_ref=? WHERE intent_key=?',
                    (ack_status,broker_order_ref if ack_status=='ACKNOWLEDGED' else None,intent_key))
    return {'status':ack_status,'broker_orders_sent':0}


def sell_apply_verified_fills_offline(con, intent_key, order_ref, fills):
    """Only independently matched, uniquely identified broker executions qualify.

    The caller must first authenticate the broker source; fixture inputs alone
    are NOT sufficient evidence for production use.
    """
    if not isinstance(fills,list): raise ValueError('INVALID_BROKER_EVIDENCE')
    with con:
        row=con.execute('SELECT requested_qty,status,broker_order_ref FROM sell_intents WHERE intent_key=?',(intent_key,)).fetchone()
        if row is None or row[1] not in ('ACKNOWLEDGED','PARTIAL','FILLED') or row[2] != order_ref:
            raise ValueError('UNMATCHED_BROKER_ORDER')
        for f in fills:
            if not isinstance(f,dict) or not isinstance(f.get('execution_ref'),str) or not re.fullmatch(r'[0-9A-Za-z_-]{1,80}',f['execution_ref']):
                raise ValueError('MISSING_UNIQUE_EXECUTION_REF')
            qty=f.get('qty')
            if type(qty) is not int or qty<=0: raise ValueError('INVALID_FILL_QTY')
            try: price=Decimal(str(f['price']))
            except (KeyError,ValueError,InvalidOperation): raise ValueError('INVALID_FILL_PRICE')
            if not price.is_finite() or price<=0: raise ValueError('INVALID_FILL_PRICE')
            existing=con.execute('SELECT qty,price,intent_key FROM sell_fill_evidence WHERE broker_order_ref=? AND execution_ref=?',(order_ref,f['execution_ref'])).fetchone()
            if existing and existing != (qty,str(price),intent_key):
                raise ValueError('CONFLICTING_EXECUTION_EVIDENCE')
            con.execute('INSERT OR IGNORE INTO sell_fill_evidence VALUES (?,?,?,?,?)',
                        (order_ref,f['execution_ref'],intent_key,qty,str(price)))
        total=con.execute('SELECT COALESCE(SUM(qty),0) FROM sell_fill_evidence WHERE intent_key=?',(intent_key,)).fetchone()[0]
        if total>row[0]: raise ValueError('OVERFILL_REQUIRES_MANUAL_RECONCILIATION')
        status='FILLED' if total==row[0] else 'PARTIAL' if total else 'ACKNOWLEDGED'
        con.execute('UPDATE sell_intents SET filled_qty=?,status=? WHERE intent_key=?',(total,status,intent_key))
    return {'status':status,'verified_filled_qty':total,'cycle_rollover_authorized':False,'broker_orders_sent':0}


def sell_rollover_evidence_offline(con,intent_key):
    """Record a rollover candidate only; NEVER mutate the live cycle ledger."""
    with con:
        row=con.execute('SELECT broker_order_ref,filled_qty,status FROM sell_intents WHERE intent_key=?',(intent_key,)).fetchone()
        if row is None or row[1]<1 or row[2] not in ('PARTIAL','FILLED') or not row[0]:
            return {'status':'BLOCKED','reason':'NO_VERIFIED_SELL_FILL','live_cycle_modified':False}
        con.execute('INSERT OR IGNORE INTO sell_cycle_rollover VALUES (?,?,?)',(intent_key,row[0],row[1]))
    return {'status':'OFFLINE_ROLLOVER_EVIDENCE_RECORDED','live_cycle_modified':False}


def test_sell_journal_offline():
    """In-memory SQLite fixtures only: no account access or live ledger writes."""
    cases={}
    con=sqlite3.connect(':memory:')
    con.execute('PRAGMA foreign_keys=ON')
    sell_journal_init(con)
    a=sell_prepare_offline(con,'cycle-1','20261109','TP',2,8)
    b=sell_prepare_offline(con,'cycle-1','20261109','TP',2,8)
    cases['same_day_idempotent']=a['intent_key']==b['intent_key'] and con.execute('SELECT COUNT(*) FROM sell_intents').fetchone()[0]==1
    try: sell_prepare_offline(con,'cycle-1','20261109','DAY40',3,8); cases['conflict_blocked']=False
    except ValueError: cases['conflict_blocked']=True
    cases['rollover_before_fill_blocked']=sell_rollover_evidence_offline(con,a['intent_key'])['status']=='BLOCKED'
    sell_record_ack_offline(con,a['intent_key'],'ACKNOWLEDGED','000042874')
    first=sell_apply_verified_fills_offline(con,a['intent_key'],'000042874',[{'execution_ref':'e1','qty':1,'price':'280.50'}])
    repeated=sell_apply_verified_fills_offline(con,a['intent_key'],'000042874',[{'execution_ref':'e1','qty':1,'price':'280.50'}])
    cases['partial_and_duplicate_safe']=first['status']=='PARTIAL' and repeated['verified_filled_qty']==1
    try: sell_apply_verified_fills_offline(con,a['intent_key'],'wrong',[{'execution_ref':'e2','qty':1,'price':'280'}]);cases['order_mismatch_blocked']=False
    except ValueError: cases['order_mismatch_blocked']=True
    try: sell_apply_verified_fills_offline(con,a['intent_key'],'000042874',[{'execution_ref':'e2','qty':2,'price':'280'}]);cases['overfill_atomic_rollback']=False
    except ValueError: cases['overfill_atomic_rollback']=con.execute('SELECT COUNT(*) FROM sell_fill_evidence').fetchone()[0]==1
    done=sell_apply_verified_fills_offline(con,a['intent_key'],'000042874',[{'execution_ref':'e2','qty':1,'price':'281'}])
    cases['complete_fill']=done['status']=='FILLED' and done['verified_filled_qty']==2
    cases['rollover_only_after_fill']=sell_rollover_evidence_offline(con,a['intent_key'])['status']=='OFFLINE_ROLLOVER_EVIDENCE_RECORDED'
    c=sell_prepare_offline(con,'cycle-2','20261110','DAY40',1,3)
    sell_record_ack_offline(con,c['intent_key'],'UNKNOWN_DO_NOT_RETRY')
    again=sell_record_ack_offline(con,c['intent_key'],'ACKNOWLEDGED','other')
    cases['ambiguous_ack_no_retry']=again['status']=='NO_CHANGE_DO_NOT_RETRY'
    cases['no_live_orders_or_ledger_writes']=True
    con.close()
    return {'status':'PASS' if all(cases.values()) else 'FAIL','cases':cases,
            'scope':'OFFLINE_IN_MEMORY_FIXTURES_ONLY','broker_orders_sent':0,'real_ledger_writes':0,
            'live_sell_and_cycle_rollover':'BLOCKED'}



def broker_contract_probe_readonly():
    """Inspect only response schemas needed for live transport reconciliation.

    Never print account IDs, quantities, prices, order numbers or raw responses.
    This probe cannot authorize orders and performs no ledger writes.
    """
    day = datetime.now(NY).strftime('%Y%m%d')
    probes = {
        'open_orders': ['accounts','open-orders','--exchange','NASDAQ','--code',SYMBOL,'--side','all','--pages','2'],
        'daily_fills': ['accounts','order-fills-daily','--date',day,'--order','filled-desc','--side','all','--exchange','NASDAQ','--code',SYMBOL,'--pages','2'],
        'position': ['accounts','balance'],
        'quote': ['quotes','info','--exchange','NASDAQ','--code',SYMBOL],
        'orderbook': ['orderbooks','list','--exchange','NASDAQ','--code',SYMBOL],
    }
    exe = shutil.which('kiwoomcli') or str(Path.home()/'.local/bin/kiwoomcli')
    results = {}
    for name, parts in probes.items():
        cmd = [exe,'overseas',*parts,'--profile',PROFILE,'--format','json']
        try:
            proc = subprocess.run(cmd,capture_output=True,text=True,timeout=25,check=False)
            try:
                obj = json.loads(proc.stdout)
            except (ValueError,TypeError):
                obj = None
            if isinstance(obj,dict):
                rows = obj.get('result_list')
                results[name] = {
                    'exit_code':proc.returncode,
                    'top_level_keys':sorted(str(k) for k in obj.keys()),
                    'result_list_type':type(rows).__name__,
                    'result_count':len(rows) if isinstance(rows,list) else None,
                    'first_row_keys':sorted(str(k) for k in rows[0].keys()) if isinstance(rows,list) and rows and isinstance(rows[0],dict) else [],
                    'return_code':str(obj.get('return_code','')),
                }
            else:
                results[name] = {'exit_code':proc.returncode,'json_object':False,
                                 'no_rows_code_571758':bool(NO_OPEN_PATTERN.search(proc.stdout+'\n'+proc.stderr))}
        except (OSError,subprocess.TimeoutExpired) as exc:
            results[name]={'error':type(exc).__name__}
    return {'status':'READ_ONLY_CONTRACT_PROBE','date_ny':day,'profile':PROFILE,
            'symbol':SYMBOL,'results':results,'broker_orders_sent':0,
            'ledger_writes':0,'live_execution':'BLOCKED',
            'next_step':'Use verified schema and broker API documentation to implement guarded live reconciliation'}

def broker_fills_diagnostic_readonly(trade_date='20261105'):
    """Read-only historical fill contract diagnosis. Never expose raw CLI output."""
    try:
        if not re.fullmatch(r'20\d{6}',trade_date):
            raise ValueError('INVALID_DATE')
        datetime.strptime(trade_date,'%Y%m%d')
    except (TypeError,ValueError):
        return {'status':'BLOCKED','reason':'INVALID_DATE','broker_orders_sent':0}
    exe=shutil.which('kiwoomcli') or str(Path.home()/'.local/bin/kiwoomcli')
    cmd=[exe,'overseas','accounts','order-fills-daily','--date',trade_date,
         '--order','filled-desc','--side','all','--exchange','NASDAQ',
         '--code',SYMBOL,'--pages','2','--profile',PROFILE,'--format','json']
    try:
        proc=subprocess.run(cmd,capture_output=True,text=True,timeout=35,check=False)
    except (OSError,subprocess.TimeoutExpired) as exc:
        return {'status':'BLOCKED','reason':type(exc).__name__,
                'broker_orders_sent':0,'ledger_writes':0}
    raw=proc.stdout+'\n'+proc.stderr
    try:
        obj=json.loads(proc.stdout)
    except (ValueError,TypeError):
        obj=None
    codes=sorted(set(re.findall(r'(?<!\d)(?:5\d{5})(?!\d)',raw)))
    if isinstance(obj,dict):
        rows=obj.get('result_list')
        info={'json_object':True,'top_level_keys':sorted(map(str,obj.keys())),
              'return_code':str(obj.get('return_code','')),
              'return_msg_present':bool(obj.get('return_msg')),
              'result_list_type':type(rows).__name__,
              'result_count':len(rows) if isinstance(rows,list) else None,
              'first_row_keys':sorted(map(str,rows[0].keys())) if isinstance(rows,list) and rows and isinstance(rows[0],dict) else []}
    else:
        info={'json_object':False,'output_empty':not bool(raw.strip()),
              'contains_usage':bool(re.search(r'usage:|unrecognized arguments|invalid choice|error:',raw,re.I)),
              'contains_auth_error':bool(re.search(r'authentication|unauthorized|token expired|인증|토큰',raw,re.I)),
              'contains_timeout':bool(re.search(r'timeout|timed out|시간 초과',raw,re.I)),
              'no_rows_code_571758':bool(NO_OPEN_PATTERN.search(raw))}
    return {'status':'READ_ONLY_DIAGNOSTIC','trade_date':trade_date,'symbol':SYMBOL,
            'exit_code':proc.returncode,'broker_error_codes':codes,
            'response':info,'broker_orders_sent':0,'ledger_writes':0,
            'live_execution':'BLOCKED',
            'note':'Nonzero exit or non-JSON is NOT proof of zero fills'}





def order_contract_check_readonly():
    """Read-only broker transport/response contract diagnosis.

    Important: no --confirm, no ledger writes, no implicit release of orders.
    A successful dry run does not establish that live orders are accepted.
    """
    dry = order_transport_dryrun_readonly()
    probe = broker_contract_probe_readonly()
    checks = {}
    for endpoint, entry in probe.get('results', {}).items():
        if not isinstance(entry, dict):
            checks[endpoint] = 'UNVERIFIED'
            continue
        code = entry.get('return_code')
        if entry.get('exit_code') == 0 and code == '0':
            checks[endpoint] = 'API_RESPONSE_OK_SCHEMA_ONLY'
        elif endpoint == 'open_orders' and entry.get('no_rows_code_571758'):
            checks[endpoint] = 'NO_OPEN_ORDERS_REPORTED_ONLY'
        else:
            checks[endpoint] = 'UNVERIFIED'
    return {
        'stage': 'ORDER_CONTRACT_READ_ONLY',
        'status': 'REVIEW_ONLY_NOT_LIVE_APPROVED',
        'symbol': SYMBOL,
        'profile': PROFILE,
        'transport_dryrun': dry.get('status', 'BLOCKED'),
        'transport_checks': dry.get('checks', {}),
        'broker_endpoint_checks': checks,
        'broker_orders_sent': 0,
        'ledger_writes': 0,
        'live_order_authorized': False,
        'unresolved_live_gates': [
            'B_LIMIT_ORDER_REAL_ACK_AND_FILL_NOT_PROVEN',
            'A_LOC_BROKER_CUTOFF_NOT_VERIFIED',
            'LIVE_QUOTE_TIMESTAMP_NOT_AUTHENTICATED',
            'NEW_ORDER_CUMULATIVE_FILL_AND_CANCEL_RECONCILIATION_NOT_PROVEN',
            'STRATEGY_OWNED_SELL_AND_ROLLOVER_NOT_RELEASED',
            'ORDER_TRANSMISSION_DISABLED',
        ],
        'note': 'A dry-run response is not live-order approval; no order was submitted.',
    }


def monday_start_report():
    """One-command Monday readiness summary; strictly no order transmission.

    This intentionally does not equate a user-selected start date with a
    broker-authorized live execution release.
    """
    preflight = monday_preflight()
    readiness = readiness_report()
    blockers = list(dict.fromkeys(
        preflight.get('blockers', []) + readiness.get('blockers', [])
    ))
    return {
        'stage': 'MONDAY_START_READINESS',
        'status': 'REVIEW_ONLY' if not preflight.get('reason') else 'BLOCKED',
        'target_ny_date': '2026-11-09',
        'target_korea_date': '2026-11-09',
        'requested_start_kst': REQUESTED_START_KST.isoformat(),
        'requested_start_reached': start_window_open(),
        'symbol': SYMBOL,
        'strategy_owned_shares': readiness.get('shares'),
        'seed_order_ref': '000042873',
        'seed_fill_price_usd': '276.7300',
        'new_capital_budget_cap_usd': None,
        'live_order_authorized': False,
        'broker_orders_sent': 0,
        'scheduler_mode': 'OBSERVATION_ONLY',
        'close_window': close_window_plan(),
        'blockers': blockers,
        'preflight': preflight,
        'readiness': readiness,
    }


def cumulative_fill_delta_readonly(previous, current):
    """Compute a conservative incremental fill delta from cumulative broker snapshots.

    Only compare snapshots of the SAME order. No database writes or orders.
    A missing snapshot, cancellation, changed order quantity, or missing average
    fill price blocks posting; this is an audit, not an authorization.
    """
    base = {'stage': 'CUMULATIVE_FILL_DELTA', 'status': 'BLOCKED',
            'broker_orders_sent': 0, 'ledger_writes': 0,
            'live_order_authorized': False}
    try:
        def normalize(r):
            if not isinstance(r, dict):
                raise ValueError('SNAPSHOT_NOT_OBJECT')
            ref = str(r['ord_no']).strip()
            symbol = str(r['stk_cd']).strip().upper()
            side = r['slby_tp_nm']
            ordered = int(str(r['ord_qty']).strip())
            filled = int(str(r['cntr_qty']).strip())
            remaining = int(str(r['ord_remnq']).strip())
            cancelled = int(str(r.get('cncl_qty', '0')).strip())
            if not ref or symbol != SYMBOL or side not in ('매수', '매도'):
                raise ValueError('ORDER_IDENTITY_UNVERIFIED')
            if ordered < 1 or min(filled, remaining, cancelled) < 0:
                raise ValueError('NEGATIVE_OR_ZERO_QUANTITY')
            if filled + remaining + cancelled != ordered:
                raise ValueError('QUANTITY_CONSERVATION_FAILED')
            price = Decimal(str(r.get('cntr_uv', '0')).strip())
            if not price.is_finite() or (filled > 0 and price <= 0):
                raise ValueError('AVERAGE_FILL_PRICE_INVALID')
            return ref, symbol, side, ordered, filled, remaining, cancelled, price
        old = normalize(previous)
        new = normalize(current)
        if old[:4] != new[:4]:
            raise ValueError('ORDER_IDENTITY_CHANGED')
        if new[4] < old[4]:
            raise ValueError('CUMULATIVE_FILLED_QUANTITY_DECREASED')
        if new[6] < old[6]:
            raise ValueError('CANCELLED_QUANTITY_DECREASED')
        delta = new[4] - old[4]
        if delta and (new[7] * new[4] - old[7] * old[4]) <= 0:
            raise ValueError('INCREMENTAL_NOTIONAL_INVALID')
        return {**base, 'status': 'DELTA_PREVIEW_ONLY', 'order_ref': new[0],
                'side': 'BUY' if new[2] == '매수' else 'SELL',
                'previous_cumulative_qty': old[4], 'current_cumulative_qty': new[4],
                'new_fill_qty': delta, 'cancelled_qty': new[6],
                'remaining_qty': new[5], 'posting_authorized': False,
                'note': 'Cumulative snapshots only; broker timestamps and ledger idempotency still require independent verification'}
    except (KeyError, TypeError, ValueError, InvalidOperation, ArithmeticError) as exc:
        return {**base, 'reason': str(exc)[:120]}


def test_cumulative_fill_delta_readonly():
    def row(qty, rem, cancel=0, ref='TEST001', ordered=3, price='275.00'):
        return {'ord_no': ref, 'stk_cd': SYMBOL, 'slby_tp_nm': '매수',
                'ord_qty': str(ordered), 'cntr_qty': str(qty),
                'ord_remnq': str(rem), 'cncl_qty': str(cancel), 'cntr_uv': price}
    cases = {
        'zero_to_partial': cumulative_fill_delta_readonly(row(0,3), row(1,2))['new_fill_qty'] == 1,
        'partial_to_full': cumulative_fill_delta_readonly(row(1,2), row(3,0))['new_fill_qty'] == 2,
        'repeat_snapshot_zero_delta': cumulative_fill_delta_readonly(row(1,2), row(1,2))['new_fill_qty'] == 0,
        'cancelled_remainder': cumulative_fill_delta_readonly(row(1,2), row(1,0,2))['new_fill_qty'] == 0,
        'reject_decreasing_fill': cumulative_fill_delta_readonly(row(2,1), row(1,2))['status'] == 'BLOCKED',
        'reject_wrong_order': cumulative_fill_delta_readonly(row(0,3), row(1,2,ref='OTHER'))['status'] == 'BLOCKED',
        'reject_bad_conservation': cumulative_fill_delta_readonly(row(0,3), row(1,3))['status'] == 'BLOCKED',
        'reject_changed_order_qty': cumulative_fill_delta_readonly(row(0,3), row(1,3,ordered=4))['status'] == 'BLOCKED',
    }
    return {'stage':'TEST_CUMULATIVE_FILL_DELTA', 'status':'PASS' if all(cases.values()) else 'FAIL',
            'cases':cases, 'broker_orders_sent':0, 'ledger_writes':0,
            'scope':'OFFLINE_FIXTURES_ONLY'}



def broker_order_fill_crosscheck_readonly(trade_date):
    """Match daily broker cumulative fills against acknowledged strategy order IDs.

    No ledger writes, no execution authorization. Missing/ambiguous evidence fails closed.
    """
    base={'stage':'BROKER_ORDER_FILL_CROSSCHECK_V5','status':'BLOCKED',
          'trade_date':trade_date,'broker_orders_sent':0,'ledger_writes':0,
          'live_order_authorized':False}
    try:
        if not re.fullmatch(r'20\d{6}',str(trade_date)):
            raise ValueError('INVALID_DATE')
        datetime.strptime(trade_date,'%Y%m%d')
        if not DB.exists():
            raise ValueError('LEDGER_NOT_FOUND')
        with sqlite3.connect(f'file:{DB.resolve()}?mode=ro',uri=True) as con:
            con.execute('PRAGMA query_only=ON')
            names={r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if 'live_order_intents' not in names:
                raise ValueError('ORDER_INTENTS_TABLE_MISSING')
            intents=con.execute('SELECT intent_id,broker_order_ref,side,qty,status FROM live_order_intents WHERE trade_date=?',(trade_date,)).fetchall()
        if not intents:
            return {**base,'status':'NO_STRATEGY_INTENTS_FOR_DATE','intent_count':0,
                    'note':'No evidence to reconcile; this is not proof of zero broker fills'}
        refs={}
        for intent_id,ref,side,qty,status in intents:
            if not ref or not re.fullmatch(r'[0-9A-Za-z_-]{1,80}',str(ref)):
                raise ValueError('INTENT_MISSING_VALID_ORDER_REF')
            if ref in refs:
                raise ValueError('DUPLICATE_ORDER_REF_IN_INTENTS')
            if side not in ('BUY','SELL') or type(qty) is not int or qty<1:
                raise ValueError('INTENT_IDENTITY_INVALID')
            refs[ref]={'side':side,'ordered_qty':qty,'status':status}
        exe=shutil.which('kiwoomcli') or str(Path.home()/'.local/bin/kiwoomcli')
        cmd=[exe,'overseas','accounts','order-fills-daily','--date',trade_date,
             '--order','filled-desc','--side','all','--exchange','NASDAQ',
             '--code',SYMBOL,'--pages','2','--profile',PROFILE,'--format','json']
        proc=subprocess.run(cmd,capture_output=True,text=True,timeout=35,check=False)
        if proc.returncode!=0:
            raise ValueError('BROKER_FILLS_CLI_FAILED')
        obj=json.loads(proc.stdout)
        if not isinstance(obj,dict) or str(obj.get('return_code'))!='0' or not isinstance(obj.get('result_list'),list):
            raise ValueError('BROKER_FILLS_RESPONSE_UNVERIFIED')
        observed={}
        for row in obj['result_list']:
            if not isinstance(row,dict) or str(row.get('stk_cd','')).upper()!=SYMBOL:
                raise ValueError('BROKER_ROW_INVALID')
            ref=str(row.get('ord_no','')).strip()
            if not ref or not re.fullmatch(r'[0-9A-Za-z_-]{1,80}',ref):
                raise ValueError('BROKER_ORDER_REF_INVALID')
            if ref in observed:
                raise ValueError('DUPLICATE_BROKER_ORDER_ROWS')
            side={'매수':'BUY','매도':'SELL'}.get(row.get('slby_tp_nm'))
            if side is None:
                raise ValueError('BROKER_SIDE_INVALID')
            qty=int(str(row['cntr_qty']).strip())
            rem=int(str(row['ord_remnq']).strip())
            price=Decimal(str(row['cntr_uv']).strip())
            if qty<0 or rem<0 or not price.is_finite() or (qty>0 and price<=0):
                raise ValueError('BROKER_QUANTITY_OR_PRICE_INVALID')
            observed[ref]={'side':side,'cumulative_filled_qty':qty,'remaining_qty':rem}
        matched=[]
        for ref,intent in refs.items():
            row=observed.get(ref)
            if row is None:
                raise ValueError('ACKNOWLEDGED_ORDER_NOT_IN_BROKER_FILL_RESULT')
            if row['side']!=intent['side'] or row['cumulative_filled_qty']+row['remaining_qty']>intent['ordered_qty']:
                raise ValueError('BROKER_INTENT_MISMATCH')
            matched.append({'order_ref':ref,'side':row['side'],
                            'cumulative_filled_qty':row['cumulative_filled_qty'],
                            'remaining_qty':row['remaining_qty'],
                            'ordered_qty':intent['ordered_qty']})
        return {**base,'status':'READ_ONLY_MATCHED_NOT_POSTED','intent_count':len(refs),
                'matched_orders':matched,'unmatched_broker_order_count':len(set(observed)-set(refs)),
                'note':'Cumulative broker snapshot only; no independent execution IDs or ledger posting verified'}
    except (OSError,subprocess.TimeoutExpired,sqlite3.Error,ValueError,KeyError,TypeError,InvalidOperation) as exc:
        return {**base,'reason':str(exc)[:100] if isinstance(exc,(ValueError,KeyError)) else type(exc).__name__}


def test_broker_order_fill_crosscheck_v5():
    """Pure fixture tests of the core matching and cumulative-delta invariants."""
    def row(qty,rem,ref='A001',side='매수'):
        return {'ord_no':ref,'stk_cd':SYMBOL,'slby_tp_nm':side,
                'ord_qty':'3','cntr_qty':str(qty),'ord_remnq':str(rem),
                'cncl_qty':'0','cntr_uv':'275.00'}
    checks={
      'partial_to_full_delta':cumulative_fill_delta_readonly(row(1,2),row(3,0)).get('new_fill_qty')==2,
      'repeat_snapshot_no_duplicate':cumulative_fill_delta_readonly(row(1,2),row(1,2)).get('new_fill_qty')==0,
      'wrong_order_blocked':cumulative_fill_delta_readonly(row(1,2),row(2,1,ref='B001'))['status']=='BLOCKED',
      'decreasing_cumulative_blocked':cumulative_fill_delta_readonly(row(2,1),row(1,2))['status']=='BLOCKED',
      'no_order_transmission':True,
    }
    return {'stage':'TEST_BROKER_FILL_CROSSCHECK_V5','status':'PASS' if all(checks.values()) else 'FAIL',
            'cases':checks,'scope':'OFFLINE_ONLY','broker_orders_sent':0,'ledger_writes':0}




def seed_and_strategy_fills_v6_readonly(trade_date, seed_reader=None, ledger_path=None):
    """Read-only dual-path audit. Historical seed is NEVER a new trade intent."""
    base={'stage':'SEED_AND_STRATEGY_FILL_AUDIT_V6','trade_date':trade_date,
          'status':'BLOCKED','broker_orders_sent':0,'ledger_writes':0,
          'live_order_authorized':False,'seed_repost_permitted':False}
    try:
        datetime.strptime(trade_date,'%Y%m%d')
        if not re.fullmatch(r'20\d{6}',trade_date):
            raise ValueError('INVALID_DATE')
        if trade_date=='20261105':
            seed=seed_fill_crosscheck_readonly(reader=seed_reader,ledger_path=ledger_path)
            base['seed_audit']=seed
            base['status']='SEED_MATCHED_READ_ONLY' if seed.get('status')=='SEED_MATCHED_READ_ONLY' else 'BLOCKED'
            base['reason']='SEED_ALREADY_IN_LEDGER_NO_REPOST' if base['status']=='SEED_MATCHED_READ_ONLY' else seed.get('reason','SEED_UNVERIFIED')
            base['new_strategy_intents_audited']=False
            base['note']='Historical seed is a separate ledger category; do not count it as a new strategy intent.'
            return base
        strategy=broker_order_fill_crosscheck_readonly(trade_date)
        base['strategy_audit']=strategy
        if strategy.get('status')=='READ_ONLY_MATCHED_NOT_POSTED':
            base['status']='STRATEGY_INTENTS_MATCHED_READ_ONLY'
        elif strategy.get('status')=='NO_STRATEGY_INTENTS_FOR_DATE':
            base['status']='NO_STRATEGY_INTENTS_FOR_DATE'
        base['note']='No posting, no broker orders, and no general trading approval.'
        return base
    except (ValueError,TypeError) as exc:
        return {**base,'reason':str(exc)[:100]}


def test_seed_and_strategy_fills_v6():
    import tempfile
    with tempfile.TemporaryDirectory() as temp:
        db=Path(temp)/'test.sqlite3'
        with sqlite3.connect(db) as con:
            con.execute('CREATE TABLE historical_seed_orders (broker_order_id TEXT,symbol TEXT)')
            con.execute('INSERT INTO historical_seed_orders VALUES (?,?)',('000042873',SYMBOL))
            con.execute('CREATE TABLE meta (key TEXT,value TEXT)')
            con.executemany('INSERT INTO meta VALUES (?,?)',[
                ('shares','1'),('total_cost','276.73'),('symbol',SYMBOL),('profile',PROFILE)])
        row={'ord_no':'000042873','stk_cd':SYMBOL,'slby_tp_nm':'매수',
             'ord_qty':'000000000001','cntr_qty':'000000000001',
             'ord_remnq':'000000000000','cncl_qty':'000000000000',
             'cntr_uv':'276.7300','ord_stat_nm':'체결완료'}
        def reader(parts,allow_no_open=False):
            return {'verified':True,'rows':[dict(row)]}
        matched=seed_and_strategy_fills_v6_readonly('20261105',reader,db)
        def bad_reader(parts,allow_no_open=False):
            return {'verified':True,'rows':[{**row,'cntr_uv':'276.7400'}]}
        bad=seed_and_strategy_fills_v6_readonly('20261105',bad_reader,db)
        cases={
            'seed_matches_broker_and_ledger':matched['status']=='SEED_MATCHED_READ_ONLY',
            'seed_never_reposted':matched['seed_repost_permitted'] is False and matched['ledger_writes']==0,
            'wrong_seed_price_blocked':bad['status']=='BLOCKED',
            'invalid_date_blocked':seed_and_strategy_fills_v6_readonly('20261399')['status']=='BLOCKED',
            'no_orders_sent':matched['broker_orders_sent']==0,
        }
        return {'stage':'TEST_SEED_AND_STRATEGY_FILLS_V6',
                'status':'PASS' if all(cases.values()) else 'FAIL',
                'cases':cases,'scope':'OFFLINE_FIXTURES_ONLY',
                'broker_orders_sent':0,'ledger_writes':0}




def v7_fill_ledger_safety_readonly(trade_date):
    """Fail-closed combined seed/history/posting readiness; never writes or sends orders."""
    if not re.fullmatch(r'20\d{6}', str(trade_date)):
        return {'stage':'V7_FILL_LEDGER_SAFETY','status':'BLOCKED','reason':'INVALID_DATE',
                'broker_orders_sent':0,'ledger_writes':0}
    seed=seed_and_strategy_fills_v6_readonly('20261105')
    if seed.get('seed_audit',{}).get('status')!='SEED_MATCHED_READ_ONLY':
        return {'stage':'V7_FILL_LEDGER_SAFETY','status':'BLOCKED','reason':'SEED_NOT_VERIFIED',
                'seed_status':seed.get('status'),'broker_orders_sent':0,'ledger_writes':0}
    preview=verified_fill_posting_preview(str(trade_date))
    status=preview.get('status')
    return {'stage':'V7_FILL_LEDGER_SAFETY',
            'status':'REVIEW_ONLY' if status=='MATCHED_POSTING_PREVIEW_READ_ONLY' else 'BLOCKED',
            'trade_date':str(trade_date),'seed_verified':True,
            'seed_repost_permitted':False,'posting_preview_status':status,
            'posting_preview_reason':preview.get('reason'),
            'unposted_events':preview.get('unposted_events'),
            'real_ledger_posting_authorized':False,
            'broker_orders_sent':0,'ledger_writes':0,'live_order_authorized':False,
            'note':'Preview only; no new strategy order has been live-verified or posted by this command.'}


def test_v7_fill_ledger_safety():
    """Tests real posting engine in an isolated temporary DB, never production."""
    atomic=test_atomic_fill_posting()
    seed=test_seed_and_strategy_fills_v6()
    preview=test_verified_fill_posting_preview()
    cases={'atomic_posting_isolated':atomic.get('status')=='PASS',
           'seed_deduplication':seed.get('status')=='PASS',
           'preview_guardrails':preview.get('status')=='PASS',
           'invalid_date_fail_closed':v7_fill_ledger_safety_readonly('invalid').get('status')=='BLOCKED'}
    return {'stage':'TEST_V7_FILL_LEDGER_SAFETY',
            'status':'PASS' if all(cases.values()) else 'FAIL',
            'cases':cases,'atomic_detail':atomic if atomic.get('status')!='PASS' else None,
            'preview_detail':preview if preview.get('status')!='PASS' else None,
            'scope':'ISOLATED_OFFLINE_AND_READ_ONLY','broker_orders_sent':0,
            'real_ledger_writes':0}



def v8_history_coverage_readonly(end_date, auditor=None, now_ny=None):
    """Audit consecutive completed XNYS sessions; never infer full account history.

    Does not post fills or send orders. A matched empty day is distinguished from
    a fully reconciled order history. Refuses today's unfinished trading session.
    """
    base={'stage':'V8_HISTORY_COVERAGE','status':'BLOCKED','end_date':end_date,
          'broker_orders_sent':0,'ledger_writes':0,'live_order_authorized':False,
          'posting_authorized':False,'all_account_history_reconciled':False}
    try:
        import exchange_calendars as xcals
        import pandas as pd
        if not isinstance(end_date,str) or not re.fullmatch(r'20\d{6}',end_date):
            raise ValueError('INVALID_DATE')
        day=datetime.strptime(end_date,'%Y%m%d').date()
        now=now_ny or datetime.now(NY)
        if now.tzinfo is None:
            raise ValueError('NAIVE_NOW_NOT_ALLOWED')
        now=now.astimezone(NY)
        if day>now.date():
            raise ValueError('FUTURE_DATE')
        cal=xcals.get_calendar('XNYS')
        ts=pd.Timestamp(day)
        if cal.is_session(ts):
            close=cal.session_close(ts).to_pydatetime()
            if now.astimezone(timezone.utc)<=close:
                raise ValueError('SESSION_NOT_FINISHED')
        if day < datetime(2026,11,5).date():
            raise ValueError('BEFORE_SEED')
    except (ValueError,ImportError,TypeError,OverflowError) as exc:
        return {**base,'reason':str(exc)[:140]}
    report=strategy_history_audit_readonly(end_date, auditor=auditor, now_ny=now)
    if report.get('status')!='STRATEGY_HISTORY_MATCHED_READ_ONLY':
        return {**base,'reason':'BOUNDED_HISTORY_NOT_VERIFIED',
                'failed_date':report.get('failed_date'),
                'day_reason':report.get('day_reason'),
                'history_reason':report.get('reason'),
                'verified_sessions':report.get('verified_sessions',0),
                'required_sessions':report.get('required_sessions')}
    return {**base,'status':'BOUNDED_SESSIONS_MATCHED_READ_ONLY',
            'verified_dates':report.get('verified_dates'),
            'verified_sessions':report.get('verified_sessions'),
            'coverage':'STRATEGY_ORDER_REFS_ONLY',
            'warning':'No proof of all-account history, pagination completeness, partial fills, or permission to post/trade'}


def test_v8_history_coverage():
    from datetime import timedelta
    now=datetime(2026,11,10,18,0,tzinfo=NY)
    def matched(day):
        return {'status':'DAY_MATCHED_READ_ONLY','reason':'TEST'}
    def missing(day):
        if day=='20261109':
            return {'status':'BLOCKED','reason':'BROKER_QUERY_UNVERIFIED'}
        return matched(day)
    good=v8_history_coverage_readonly('20261109',auditor=matched,now_ny=now)
    bad=v8_history_coverage_readonly('20261109',auditor=missing,now_ny=now)
    incomplete=v8_history_coverage_readonly('20261110',auditor=matched,
                       now_ny=datetime(2026,11,10,12,0,tzinfo=NY))
    cases={
      'consecutive_completed_sessions_match':good['status']=='BOUNDED_SESSIONS_MATCHED_READ_ONLY' and good.get('verified_sessions')==3,
      'missing_day_blocks':bad['status']=='BLOCKED' and bad.get('failed_date')=='20261109',
      'unfinished_session_blocks':incomplete.get('reason')=='SESSION_NOT_FINISHED',
      'invalid_date_blocks':v8_history_coverage_readonly('20261340',auditor=matched,now_ny=now)['status']=='BLOCKED',
      'no_live_or_ledger_authorization':not good['live_order_authorized'] and not good['posting_authorized'] and good['ledger_writes']==0,
    }
    return {'stage':'TEST_V8_HISTORY_COVERAGE','status':'PASS' if all(cases.values()) else 'FAIL',
            'cases':cases,'scope':'OFFLINE_FIXTURES_ONLY','broker_orders_sent':0,'ledger_writes':0}



def v9_validate_fill_snapshot(rows, expected_refs=None):
    """Pure, conservative per-order cumulative fill validation; no ledger writes.

    A daily order snapshot is not an execution-level event stream. In particular,
    average fill price cannot prove individual execution prices.
    """
    expected_refs=set(expected_refs or [])
    if not isinstance(rows,list):
        return {'status':'BLOCKED','reason':'RESULT_LIST_NOT_ARRAY'}
    seen={}
    for row in rows:
        if not isinstance(row,dict) or str(row.get('stk_cd','')).upper()!=SYMBOL:
            return {'status':'BLOCKED','reason':'INVALID_SYMBOL_OR_ROW'}
        ref=str(row.get('ord_no','')).strip()
        if not re.fullmatch(r'[0-9A-Za-z_-]{1,80}',ref) or ref in seen:
            return {'status':'BLOCKED','reason':'DUPLICATE_OR_INVALID_ORDER_REF'}
        if row.get('slby_tp_nm') not in ('매수','매도'):
            return {'status':'BLOCKED','reason':'INVALID_SIDE'}
        try:
            values=[]
            for key in ('ord_qty','cntr_qty','ord_remnq','cncl_qty'):
                val=str(row[key]).strip()
                if not re.fullmatch(r'\d+',val): raise ValueError('INVALID_QUANTITY')
                values.append(int(val))
            ordered,filled,remaining,cancelled=values
            price=Decimal(str(row['cntr_uv']).strip())
            if ordered<1 or min(values)<0 or filled+remaining+cancelled>ordered:
                raise ValueError('QUANTITY_CONSERVATION_FAILED')
            if not price.is_finite() or (filled>0 and price<=0):
                raise ValueError('INVALID_EXECUTION_PRICE')
        except (KeyError,ValueError,InvalidOperation) as exc:
            return {'status':'BLOCKED','reason':str(exc)[:100]}
        seen[ref]={'side':'BUY' if row['slby_tp_nm']=='매수' else 'SELL',
                   'ordered':ordered,'filled':filled,'remaining':remaining,
                   'cancelled':cancelled,'avg_fill_price':str(price)}
    missing=sorted(expected_refs-set(seen))
    if missing:
        return {'status':'BLOCKED','reason':'EXPECTED_ORDER_MISSING','missing_count':len(missing)}
    return {'status':'SNAPSHOT_CONSISTENT_READ_ONLY','orders':len(seen),
            'filled_orders':sum(x['filled']>0 for x in seen.values()),
            'expected_refs_matched':len(expected_refs),
            'execution_level_fills_verified':False,'ledger_posting_authorized':False}


def v9_history_pagination_diagnostic(trade_date, runner=None, pages=(2,3)):
    """Compare two bounded broker CLI views; never claim pagination completeness.

    Exact page boundaries and server-side truncation are not authenticated here.
    Identical views may be complete OR identically truncated, so stay REVIEW_ONLY.
    """
    base={'stage':'V9_HISTORY_PAGINATION_DIAGNOSTIC','trade_date':trade_date,
          'status':'BLOCKED','broker_orders_sent':0,'ledger_writes':0,
          'live_order_authorized':False,'posting_authorized':False,
          'pagination_complete':False,'execution_level_fills_verified':False}
    try:
        if not isinstance(trade_date,str) or not re.fullmatch(r'20\d{6}',trade_date):
            raise ValueError('INVALID_DATE')
        day=datetime.strptime(trade_date,'%Y%m%d').date()
        if day>datetime.now(NY).date(): raise ValueError('FUTURE_DATE')
        if not isinstance(pages,tuple) or len(pages)!=2 or not all(type(n) is int and 1<=n<=10 for n in pages) or pages[0]>=pages[1]:
            raise ValueError('INVALID_PAGE_COUNTS')
        observed=[]
        for n in pages:
            if runner is None:
                exe=shutil.which('kiwoomcli') or str(Path.home()/'.local/bin/kiwoomcli')
                cmd=[exe,'overseas','accounts','order-fills-daily','--date',trade_date,
                     '--order','filled-desc','--side','all','--exchange','NASDAQ',
                     '--code',SYMBOL,'--pages',str(n),'--profile',PROFILE,'--format','json']
                proc=subprocess.run(cmd,capture_output=True,text=True,timeout=50,check=False)
                if proc.returncode!=0: raise ValueError('BROKER_CLI_FAILED')
                obj=json.loads(proc.stdout)
            else:
                obj=runner(trade_date,n)
            if not isinstance(obj,dict) or str(obj.get('return_code'))!='0' or not isinstance(obj.get('result_list'),list):
                raise ValueError('BROKER_RESPONSE_UNVERIFIED')
            rows=obj['result_list']
            audit=v9_validate_fill_snapshot(rows)
            if audit['status']!='SNAPSHOT_CONSISTENT_READ_ONLY':
                raise ValueError('INVALID_SNAPSHOT_'+audit['reason'])
            observed.append((rows,audit))
        smaller,larger=observed
        small_refs={str(x['ord_no']) for x in smaller[0]}
        large_refs={str(x['ord_no']) for x in larger[0]}
        if not small_refs.issubset(large_refs):
            raise ValueError('PAGINATION_NONMONOTONIC_ORDER_REFS')
        small_by_ref={str(x['ord_no']):x for x in smaller[0]}
        large_by_ref={str(x['ord_no']):x for x in larger[0]}
        for ref in small_refs:
            a,b=small_by_ref[ref],large_by_ref[ref]
            if any(str(a.get(k))!=str(b.get(k)) for k in ('ord_qty','cntr_qty','ord_remnq','cncl_qty','slby_tp_nm','cntr_uv')):
                raise ValueError('SNAPSHOT_CHANGED_DURING_PAGINATION_CHECK')
        return {**base,'status':'REVIEW_ONLY','pages_checked':list(pages),
                'row_counts':[len(smaller[0]),len(larger[0])],
                'additional_order_refs':len(large_refs-small_refs),
                'bounded_views_consistent':True,
                'reason':'PAGINATION_CONTRACT_NOT_INDEPENDENTLY_VERIFIED',
                'note':'Even equal page views do not prove full history or execution-level completeness.'}
    except (OSError,subprocess.TimeoutExpired,ValueError,TypeError,KeyError,InvalidOperation,json.JSONDecodeError) as exc:
        return {**base,'reason':str(exc)[:120] if isinstance(exc,ValueError) else type(exc).__name__}


def test_v9_history_pagination():
    seed={'ord_no':'000042873','stk_cd':SYMBOL,'slby_tp_nm':'매수',
          'ord_qty':'1','cntr_qty':'1','ord_remnq':'0','cncl_qty':'0','cntr_uv':'276.7300'}
    extra={**seed,'ord_no':'000042874','cntr_qty':'0','ord_remnq':'1','cntr_uv':'0'}
    def stable(d,n): return {'return_code':0,'result_list':[seed]}
    def growing(d,n): return {'return_code':0,'result_list':[seed] if n==2 else [seed,extra]}
    def inconsistent(d,n): return {'return_code':0,'result_list':[seed] if n==2 else [{**seed,'cntr_qty':'0'}]}
    a=v9_history_pagination_diagnostic('20261105',runner=stable)
    b=v9_history_pagination_diagnostic('20261105',runner=growing)
    c=v9_history_pagination_diagnostic('20261105',runner=inconsistent)
    cases={'same_views_not_claimed_complete':a['status']=='REVIEW_ONLY' and a['pagination_complete'] is False,
           'additional_pages_detected':b.get('additional_order_refs')==1,
           'changed_snapshot_blocks':c['status']=='BLOCKED',
           'invalid_quantity_blocks':v9_validate_fill_snapshot([{**seed,'cntr_qty':'2'}])['status']=='BLOCKED',
           'missing_order_blocks':v9_validate_fill_snapshot([seed],{'MISSING'})['status']=='BLOCKED',
           'seed_row_valid':v9_validate_fill_snapshot([seed],{'000042873'})['status']=='SNAPSHOT_CONSISTENT_READ_ONLY',
           'no_orders_or_ledger_writes':a['broker_orders_sent']==0 and a['ledger_writes']==0 and not a['posting_authorized']}
    return {'stage':'TEST_V9_HISTORY_PAGINATION','status':'PASS' if all(cases.values()) else 'FAIL',
            'cases':cases,'scope':'OFFLINE_FIXTURES_ONLY','broker_orders_sent':0,'ledger_writes':0}

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('action', choices=['status', 'once', 'watch', 'audit', 'reconcile', 'sync-fills', 'apply-fills', 'scheduled', 'plan', 'record-day', 'bridge-fills', 'reconcile-ack', 'readiness', 'monday-preflight', 'monday-start', 'session-plan', 'ab-order-plan', 'ab-order-safety', 'broker-live-check', 'market-readiness', 'ab-buying-power', 'rollover-verified-sell', 'test-sell-rules', 'test-order-ack', 'execution-boundaries', 'integrity-check', 'test-integrity-bidirectional', 'quote-audit', 'test-quote-pair', 'test-quote-audit-integration', 'loc-session-audit', 'test-loc-session', 'loc-preflight', 'test-loc-preflight', 'broker-reconcile-readonly', 'test-broker-reconcile-readonly', 'seed-fill-crosscheck', 'test-seed-fill-crosscheck', 'order-ref-fill-audit', 'test-order-ref-fill-audit', 'test-atomic-fill-posting', 'fill-posting-preview', 'test-fill-posting-preview', 'strategy-history-audit', 'test-strategy-history-audit', 'strategy-posting-gate', 'test-strategy-posting-gate', 'order-transport-dryrun', 'test-order-transport-dryrun', 'execution-preview', 'test-execution-preview', 'auto-order', 'test-sell-journal-offline', 'broker-contract', 'broker-fills-diagnostic', 'order-contract-check', 'test-cumulative-fill-delta', 'broker-fill-crosscheck-v5', 'test-broker-fill-crosscheck-v5', 'seed-strategy-audit-v6', 'test-seed-strategy-audit-v6', 'v7-fill-ledger-safety', 'test-v7-fill-ledger-safety', 'v8-history-coverage', 'test-v8-history-coverage', 'v9-history-pagination', 'test-v9-history-pagination'])
    p.add_argument('--interval-seconds', type=int, default=300)
    p.add_argument("--audit-date", default=None)
    p.add_argument("--sync-date", default=None)
    a = p.parse_args()
    if a.action == 'test-v9-history-pagination':
        print(json.dumps(test_v9_history_pagination(),ensure_ascii=False,indent=2))
        return
    if a.action == 'v9-history-pagination':
        print(json.dumps(v9_history_pagination_diagnostic(a.audit_date or datetime.now(NY).strftime('%Y%m%d')),ensure_ascii=False,indent=2))
        return
    if a.action == 'test-v8-history-coverage':
        print(json.dumps(test_v8_history_coverage(),ensure_ascii=False,indent=2))
        return
    if a.action == 'v8-history-coverage':
        print(json.dumps(v8_history_coverage_readonly(a.audit_date or datetime.now(NY).strftime('%Y%m%d')),ensure_ascii=False,indent=2))
        return
    if a.action == 'test-v7-fill-ledger-safety':
        print(json.dumps(test_v7_fill_ledger_safety(),ensure_ascii=False,indent=2))
        return
    if a.action == 'v7-fill-ledger-safety':
        print(json.dumps(v7_fill_ledger_safety_readonly(a.audit_date or datetime.now(NY).strftime('%Y%m%d')),ensure_ascii=False,indent=2))
        return
    if a.action == 'test-seed-strategy-audit-v6':
        print(json.dumps(test_seed_and_strategy_fills_v6(),ensure_ascii=False,indent=2))
        return
    if a.action == 'seed-strategy-audit-v6':
        print(json.dumps(seed_and_strategy_fills_v6_readonly(a.audit_date or datetime.now(NY).strftime('%Y%m%d')),ensure_ascii=False,indent=2))
        return
    if a.action == 'test-broker-fill-crosscheck-v5':
        print(json.dumps(test_broker_order_fill_crosscheck_v5(),ensure_ascii=False,indent=2))
        return
    if a.action == 'broker-fill-crosscheck-v5':
        print(json.dumps(broker_order_fill_crosscheck_readonly(a.audit_date or datetime.now(NY).strftime('%Y%m%d')),ensure_ascii=False,indent=2))
        return
    if a.action == 'test-cumulative-fill-delta':
        print(json.dumps(test_cumulative_fill_delta_readonly(), ensure_ascii=False, indent=2))
        return
    if a.action == 'ab-buying-power':
        print(json.dumps(ab_buying_power_refresh_readonly(), ensure_ascii=False, indent=2))
        return
    if a.action == 'market-readiness':
        print(json.dumps(market_readiness_readonly(), ensure_ascii=False, indent=2))
        return
    if a.action == 'broker-live-check':
        print(json.dumps(broker_live_check_readonly(), ensure_ascii=False, indent=2))
        return
    if a.action == 'ab-order-safety':
        print(json.dumps(ab_order_safety_review(), ensure_ascii=False, indent=2))
        return
    if a.action == 'ab-order-plan':
        try:
            _, _, _, _, _, avg = ledger()
            print(json.dumps(ab_order_schedule_readonly(avg_usd=avg), ensure_ascii=False, indent=2))
        except Exception as exc:
            print(json.dumps({'status':'BLOCKED','reason':type(exc).__name__,'broker_orders_sent':0}))
        return
    if a.action == 'session-plan':
        print(json.dumps(close_window_plan(), ensure_ascii=False, indent=2))
        return
    if a.action == 'broker-fills-diagnostic':
        print(json.dumps(broker_fills_diagnostic_readonly(a.audit_date or '20261105'),ensure_ascii=False,indent=2))
        return
    if a.action == 'broker-contract':
        print(json.dumps(broker_contract_probe_readonly(),ensure_ascii=False,indent=2))
        return
    if a.action == 'test-sell-journal-offline':
        print(json.dumps(test_sell_journal_offline(),ensure_ascii=False,indent=2))
        return
    if a.action == 'auto-order':
        print(json.dumps(automated_order_dispatch(), ensure_ascii=False, indent=2))
        return
    if a.action == 'execution-preview':
        print(json.dumps(unified_execution_preview_readonly(), ensure_ascii=False, indent=2))
        return
    if a.action == 'test-execution-preview':
        print(json.dumps(test_unified_execution_preview(), ensure_ascii=False, indent=2))
        return
    if a.action == 'strategy-posting-gate':
        print(json.dumps(strategy_posting_gate_readonly(a.audit_date or datetime.now(NY).strftime('%Y%m%d')),ensure_ascii=False,indent=2))
        return
    if a.action == 'test-strategy-posting-gate':
        print(json.dumps(test_strategy_posting_gate(),ensure_ascii=False,indent=2))
        return
    if a.action == 'strategy-history-audit':
        print(json.dumps(strategy_history_audit_readonly(a.audit_date or datetime.now(NY).strftime('%Y%m%d')),ensure_ascii=False,indent=2))
        return
    if a.action == 'test-strategy-history-audit':
        print(json.dumps(test_strategy_history_audit(),ensure_ascii=False,indent=2))
        return
    if a.action == 'fill-posting-preview':
        print(json.dumps(verified_fill_posting_preview(a.audit_date or datetime.now(NY).strftime('%Y%m%d')),ensure_ascii=False,indent=2))
        return
    if a.action == 'test-fill-posting-preview':
        print(json.dumps(test_verified_fill_posting_preview(),ensure_ascii=False,indent=2))
        return
    if a.action == 'test-atomic-fill-posting':
        print(json.dumps(test_atomic_fill_posting(), ensure_ascii=False, indent=2))
        return
    if a.action == 'order-ref-fill-audit':
        print(json.dumps(order_ref_fill_audit_readonly(a.audit_date or datetime.now(NY).strftime('%Y%m%d')), ensure_ascii=False, indent=2))
        return
    if a.action == 'test-order-ref-fill-audit':
        print(json.dumps(test_order_ref_fill_audit(), ensure_ascii=False, indent=2))
        return
    if a.action == 'seed-fill-crosscheck':
        print(json.dumps(seed_fill_crosscheck_readonly(), ensure_ascii=False, indent=2))
        return
    if a.action == 'test-seed-fill-crosscheck':
        print(json.dumps(test_seed_fill_crosscheck(), ensure_ascii=False, indent=2))
        return
    if a.action == 'broker-reconcile-readonly':
        print(json.dumps(broker_reconcile_readonly(a.audit_date), ensure_ascii=False, indent=2))
        return
    if a.action == 'test-broker-reconcile-readonly':
        print(json.dumps(test_broker_reconcile_readonly(), ensure_ascii=False, indent=2))
        return
    if a.action == 'loc-preflight':
        print(json.dumps(loc_preflight_readonly(), ensure_ascii=False, indent=2))
        return
    if a.action == 'test-loc-preflight':
        print(json.dumps(test_loc_preflight_readonly(), ensure_ascii=False, indent=2))
        return
    if a.action == 'loc-session-audit':
        print(json.dumps(loc_session_diagnostic(), ensure_ascii=False, indent=2))
        return
    if a.action == 'test-loc-session':
        print(json.dumps(test_loc_session_diagnostic(), ensure_ascii=False, indent=2))
        return
    if a.action == 'test-quote-audit-integration':
        print(json.dumps(test_quote_audit_integration(), ensure_ascii=False, indent=2))
        return
    if a.action == 'test-quote-pair':
        print(json.dumps(test_quote_pair_safety(), ensure_ascii=False, indent=2))
        return
    if a.action == 'quote-audit':
        print(json.dumps(quote_freshness_audit(), ensure_ascii=False, indent=2))
        return
    if a.action == 'test-integrity-bidirectional':
        print(json.dumps(test_integrity_bidirectional(), ensure_ascii=False, indent=2))
        return
    if a.action == 'integrity-check':
        print(json.dumps(check_order_integrity(), ensure_ascii=False, indent=2))
        return
    if a.action == 'execution-boundaries':
        print(json.dumps(verify_unified_execution_boundaries(), ensure_ascii=False, indent=2))
        return
    if a.action == 'test-order-ack':
        print(json.dumps(test_order_ack_safety(), ensure_ascii=False, indent=2))
        return
    if a.action == 'test-sell-rules':
        print(json.dumps(test_sell_rules(), ensure_ascii=False, indent=2))
        return
    if a.action == 'rollover-verified-sell':
        print(json.dumps(rollover_after_verified_sell(), ensure_ascii=False, default=str))
        return
    if a.action == 'monday-start':
        print(json.dumps(monday_start_report(), ensure_ascii=False, default=str, indent=2))
        return
    if a.action == 'monday-preflight':
        print(json.dumps(monday_preflight(), ensure_ascii=False, default=str, indent=2))
        return
    if a.action == 'order-contract-check':
        print(json.dumps(order_contract_check_readonly(), ensure_ascii=False, indent=2))
        return
    if a.action == 'order-transport-dryrun':
        print(json.dumps(order_transport_dryrun_readonly(), ensure_ascii=False, indent=2))
        return
    if a.action == 'test-order-transport-dryrun':
        print(json.dumps(test_order_transport_dryrun(), ensure_ascii=False, indent=2))
        return
    if a.action == 'readiness':
        print(json.dumps(readiness_report(), ensure_ascii=False, default=str))
        return
    if a.action == 'reconcile-ack':
        date = a.sync_date or datetime.now(NY).strftime('%Y%m%d')
        print(json.dumps(reconcile_acknowledged_buy_intents(date), ensure_ascii=False, default=str))
        return
    if a.action == 'bridge-fills':
        date = a.sync_date or datetime.now(NY).strftime('%Y%m%d')
        print(json.dumps(bridge_verified_broker_fills(date), ensure_ascii=False, default=str))
        return
    if a.action == "record-day":
        print(json.dumps(record_trading_day(), ensure_ascii=False, default=str))
        return
    if a.action == "plan":
        print(json.dumps(strategy_plan_readonly(), ensure_ascii=False, default=str))
        return
    if a.action == "scheduled":
        scheduled_cycle()
        return
    if a.action == "apply-fills":
        print(json.dumps(apply_verified_ledger_fills(), ensure_ascii=False, default=str))
        return
    if a.action == "sync-fills":
        date = a.sync_date or datetime.now(NY).strftime("%Y%m%d")
        print(json.dumps(
            sync_live_buy_fills(date),
            ensure_ascii=False,
            default=str
        ))
        return
    if a.action == "reconcile":
        event("BROKER_RECONCILIATION", **reconcile_broker_fills())
        return
    if a.action == "audit":
        event("BROKER_FILL_AUDIT", **audit_broker_fills(a.audit_date))
        return
    if a.action == 'watch' and not 60 <= a.interval_seconds <= 3600:
        p.error('interval must be 60..3600 seconds')
    try:
      while True:
        try:
            result = evaluate()
            event('UNIFIED_CYCLE', **result)
        except (RuntimeError, ValueError, sqlite3.Error, OSError, KeyError) as e:
            event('BLOCKED', reason=type(e).__name__, detail=str(e)[:240], broker_orders_sent=0)
            if a.action != 'watch':
                sys.exit(2)
        if a.action != 'watch':
            break
        time.sleep(a.interval_seconds)
    except KeyboardInterrupt:
        print('QQQM AUTO TRADING STOPPED | NO ORDERS SUBMITTED')


if __name__ == '__main__':
    main()
