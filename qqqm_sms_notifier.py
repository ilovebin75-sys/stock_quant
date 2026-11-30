#!/usr/bin/env python3
"""QQQM confirmed-fill SMS notifier. READS broker fills; NEVER places trades.

Twilio SMS requires an enabled sender and recipient supported by your account.
First run `init` to mark existing fills as seen, then `poll` for new fills.
For delivery uncertainty, rows remain 'attempted' and are NOT automatically retried.
"""
import argparse
import base64
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo

DB = Path('qqqm_state/sms_notifications.sqlite3')

def parse_positive(raw):
    v = Decimal(str(raw).strip())
    if not v.is_finite() or v <= 0:
        raise ValueError('nonpositive or nonfinite numeric field')
    return v

def dates_to_check(days):
    ny = dt.datetime.now(ZoneInfo('America/New_York')).date()
    return [(ny - dt.timedelta(days=i)).strftime('%Y%m%d') for i in range(days - 1, -1, -1)]

def fetch(day, profile, timeout):
    exe = shutil.which('kiwoomcli')
    if not exe:
        raise RuntimeError('kiwoomcli missing from PATH')
    cmd = [exe, 'overseas', 'accounts', 'order-fills-daily', '--date', day,
           '--order', 'filled-desc', '--side', 'all', '--profile', profile, '--format', 'json']
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if p.returncode:
        # Known no-fills response applies ONLY to this specific daily fills endpoint/date.
        no_fills = re.search(r'\[2000\].*571758\s*:\s*해당\s*계좌의\s*체결내역이\s*없습니다\.', p.stderr or '', re.S)
        if p.returncode == 1 and no_fills:
            return []
        raise RuntimeError(f'broker query failed on {day}, exit={p.returncode}')
    try:
        data = json.loads(p.stdout)
    except json.JSONDecodeError as e:
        raise RuntimeError(f'non-JSON broker response on {day}') from e
    if not isinstance(data, dict) or str(data.get('return_code')) != '0':
        raise RuntimeError(f'broker response not verified on {day}')
    rows = data.get('result_list')
    if not isinstance(rows, list):
        raise RuntimeError(f'unknown broker result shape on {day}')
    return rows

def normalized_fills(rows, day):
    out = []
    for r in rows:
        if not isinstance(r, dict) or str(r.get('stk_cd', '')).strip().upper() != 'QQQM':
            continue
        side = str(r.get('slby_tp_nm', '')).strip()
        status = str(r.get('ord_stat_nm', '')).strip()
        if side not in ('매수', '매도'):
            raise RuntimeError('unknown QQQM fill side; refusing notifications')
        if '체결' not in status:
            continue
        try:
            qty = parse_positive(r.get('cntr_qty', ''))
            price = parse_positive(r.get('cntr_uv', ''))
        except (InvalidOperation, ValueError, TypeError) as e:
            raise RuntimeError('invalid QQQM fill quantity/price') from e
        if qty != qty.to_integral_value():
            raise RuntimeError('fractional QQQM quantity unexpectedly returned')
        order = str(r.get('ord_no', '')).strip()
        time = str(r.get('cntr_time', '')).strip()
        if not order or not time:
            raise RuntimeError('missing order number or fill time: cannot safely deduplicate')
        # Use returned order identity plus fill properties. Cross-day duplicate
        # rows with identical details collapse; separate partial fills with
        # identical time/qty/price may still be indistinguishable (fail-safe).
        fingerprint = '\x1f'.join([order, side, str(qty), str(price), time])
        key = hashlib.sha256(fingerprint.encode()).hexdigest()
        out.append((key, day, side, int(qty), str(price), time))
    return out

def database(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    conn.execute('PRAGMA journal_mode=WAL')
    conn.execute('''CREATE TABLE IF NOT EXISTS fills (
        fill_key TEXT PRIMARY KEY, first_seen_day TEXT NOT NULL,
        side TEXT NOT NULL, qty INTEGER NOT NULL, price TEXT NOT NULL,
        fill_time TEXT NOT NULL, sms_status TEXT NOT NULL,
        provider_sid TEXT, updated_utc TEXT NOT NULL)''')
    conn.commit()
    return conn

def stamp():
    return dt.datetime.now(dt.timezone.utc).isoformat()

def send_twilio(side, qty, price, time):
    sid = os.environ.get('TWILIO_ACCOUNT_SID', '')
    token = os.environ.get('TWILIO_AUTH_TOKEN', '')
    sender = os.environ.get('TWILIO_FROM', '')
    recipient = os.environ.get('SMS_TO', '')
    if not (sid.startswith('AC') and token and sender and recipient):
        raise RuntimeError('SMS environment variables missing or invalid')
    msg = (f'[QQQM] {side} 체결\n수량: {qty}주\n'
           f'체결가: ${price}\n체결시간(거래사 응답): {time}\n'
           '실제 체결 확인 알림')
    url = f'https://api.twilio.com/2010-04-01/Accounts/{urllib.parse.quote(sid, safe="")}/Messages.json'
    body = urllib.parse.urlencode({'To': recipient, 'From': sender, 'Body': msg}).encode()
    auth = base64.b64encode(f'{sid}:{token}'.encode()).decode()
    req = urllib.request.Request(url, data=body, headers={
        'Authorization': 'Basic ' + auth,
        'Content-Type': 'application/x-www-form-urlencoded',
    }, method='POST')
    with urllib.request.urlopen(req, timeout=15) as response:
        result = json.load(response)
    provider_sid = str(result.get('sid', ''))
    if not provider_sid.startswith('SM'):
        raise RuntimeError('Twilio did not return a message SID')
    return provider_sid

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('action', choices=['init', 'poll', 'status'])
    p.add_argument('--profile', default='quant_bin')
    p.add_argument('--days', type=int, default=5)
    p.add_argument('--db', type=Path, default=DB)
    p.add_argument('--timeout', type=int, default=30)
    p.add_argument('--confirm-real-read', action='store_true')
    p.add_argument('--send-sms', action='store_true', help='Explicitly allow SMS sending; NEVER allows orders')
    args = p.parse_args()
    if args.profile != 'quant_bin' or not (1 <= args.days <= 7) or not (5 <= args.timeout <= 60):
        p.error('invalid profile, days, or timeout')
    if args.action != 'status' and not args.confirm_real_read:
        p.error('real account READ permission requires --confirm-real-read')
    if args.action != 'poll' and args.send_sms:
        p.error('--send-sms only valid with poll')
    if args.action == 'poll' and args.send_sms and not all(os.environ.get(k) for k in
          ('TWILIO_ACCOUNT_SID', 'TWILIO_AUTH_TOKEN', 'TWILIO_FROM', 'SMS_TO')):
        p.error('SMS credentials missing')
    with database(args.db) as conn:
        if args.action == 'status':
            print('QQQM SMS | NO TRADING CAPABILITY')
            for status, n in conn.execute('SELECT sms_status, COUNT(*) FROM fills GROUP BY sms_status'):
                print(status, n)
            return 0
        initialized = conn.execute("SELECT COUNT(*) FROM fills WHERE sms_status='baseline'").fetchone()[0]
        total = conn.execute('SELECT COUNT(*) FROM fills').fetchone()[0]
        if args.action == 'poll' and total == 0:
            print('BLOCKED: run init first to suppress historical fill notifications')
            return 2
        all_fills = {}
        for day in dates_to_check(args.days):
            try:
                rows = fetch(day, args.profile, args.timeout)
                fills = normalized_fills(rows, day)
            except (RuntimeError, subprocess.TimeoutExpired) as e:
                print('BLOCKED:', str(e), '| no SMS sent; no orders sent')
                return 2
            for f in fills:
                all_fills.setdefault(f[0], f)
        if args.action == 'init':
            for key, day, side, qty, price, time in all_fills.values():
                conn.execute('INSERT OR IGNORE INTO fills VALUES (?,?,?,?,?,?,?,?,?)',
                             (key, day, side, qty, price, time, 'baseline', None, stamp()))
            conn.commit()
            print(f'BASELINE COMPLETE: {len(all_fills)} unique QQQM fill signatures scanned; NO SMS SENT')
            print('WARNING: historical fills outside --days are not included')
            return 0
        new = 0
        sent = 0
        for key, day, side, qty, price, time in all_fills.values():
            cur = conn.execute('INSERT OR IGNORE INTO fills VALUES (?,?,?,?,?,?,?,?,?)',
                               (key, day, side, qty, price, time, 'pending', None, stamp()))
            conn.commit()
            if cur.rowcount:
                new += 1
            row = conn.execute('SELECT sms_status FROM fills WHERE fill_key=?', (key,)).fetchone()
            if row[0] != 'pending':
                continue
            if not args.send_sms:
                print(f'PENDING SMS: {side} {qty} share(s) @ ${price} (no SMS sent)')
                continue
            # Commit BEFORE external request: ambiguous failures must not be retried blindly.
            conn.execute('UPDATE fills SET sms_status=?,updated_utc=? WHERE fill_key=? AND sms_status=?',
                         ('attempted', stamp(), key, 'pending'))
            conn.commit()
            try:
                provider_sid = send_twilio(side, qty, price, time)
            except (RuntimeError, urllib.error.URLError, TimeoutError, ValueError) as e:
                print('SMS ATTEMPT UNCERTAIN/FAILED: inspect Twilio dashboard; no automatic retry')
                return 2
            conn.execute('UPDATE fills SET sms_status=?,provider_sid=?,updated_utc=? WHERE fill_key=?',
                         ('submitted', provider_sid, stamp(), key))
            conn.commit()
            sent += 1
            print(f'SMS SUBMITTED: {side} {qty} share(s) @ ${price} (delivery not yet confirmed)')
        print(f'QQQM SMS POLL: new={new} submitted={sent} | NO ORDERS SENT')
    return 0

if __name__ == '__main__':
    sys.exit(main())
