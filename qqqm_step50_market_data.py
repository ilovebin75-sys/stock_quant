#!/usr/bin/env python3
"""STEP50: Calculate QQQM completed-session EMA20/60 from independently sourced CSV.

No brokerage order calls, no broker quote verification, no ledger writes.
CSV must be verified QQQM daily closing prices, columns date,close.
"""
import argparse
import csv
import json
import math
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path


def read_closes(path):
    if not path.is_file():
        raise ValueError(f'CSV not found: {path}')
    with path.open(encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames or not {'date','close'} <= set(reader.fieldnames):
            raise ValueError('CSV header must include date,close (lowercase)')
        rows=[]
        for i,r in enumerate(reader,2):
            try:
                d=date.fromisoformat((r.get('date') or '').strip())
                p=Decimal((r.get('close') or '').strip())
            except (ValueError,InvalidOperation) as e:
                raise ValueError(f'Invalid row {i}: {e}') from e
            if not p.is_finite() or p <= 0:
                raise ValueError(f'Invalid positive closing price at row {i}')
            if d.weekday() >= 5:
                raise ValueError(f'Weekend date at row {i}; verify trading session dates')
            if rows and d <= rows[-1][0]:
                raise ValueError(f'Dates must be strictly increasing, no duplicates: row {i}')
            rows.append((d,p))
    if len(rows) < 60:
        raise ValueError(f'At least 60 verified completed sessions required; got {len(rows)}')
    return rows


def ema(values, n):
    # SMA seed for first n completed sessions; then standard EMA recursion.
    k=Decimal(2)/Decimal(n+1)
    v=sum(values[:n],Decimal(0))/Decimal(n)
    for price in values[n:]:
        v=(price-v)*k+v
    return v


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--csv',type=Path,required=True,help='Verified QQQM daily close CSV with date,close')
    p.add_argument('--as-of',required=True,help='US market local date YYYY-MM-DD for strategy evaluation')
    p.add_argument('--output',type=Path,help='Optional JSON EMA evidence output (never an order authorization)')
    a=p.parse_args()
    try:
        asof=date.fromisoformat(a.as_of)
        rows=read_closes(a.csv)
        if rows[-1][0] >= asof:
            raise ValueError('CSV must end before as-of date; prior COMPLETED session only')
        if (asof-rows[-1][0]).days > 5:
            raise ValueError('Last close is >5 calendar days old; refuse stale data')
        values=[x[1] for x in rows]
        result={
            'symbol':'QQQM','as_of_us_market_date':asof.isoformat(),
            'last_completed_session':rows[-1][0].isoformat(),
            'completed_sessions':len(rows),
            'prior_completed_close':str(values[-1]),
            'prior_completed_ema20':str(ema(values,20).quantize(Decimal('0.000001'))),
            'prior_completed_ema60':str(ema(values,60).quantize(Decimal('0.000001'))),
            'bullish_ema_filter':bool(values[-1]>ema(values,60) and ema(values,20)>ema(values,60)),
            'source':'USER_SUPPLIED_CSV_UNVERIFIED',
            'broker_quote_verified':False,'exchange_calendar_verified':False,
            'execution':'BLOCKED','orders_sent':0,
        }
        print(json.dumps(result,ensure_ascii=False,indent=2))
        if a.output:
            if a.output.exists():
                raise ValueError('Output already exists; refusing overwrite')
            a.output.parent.mkdir(parents=True,exist_ok=True)
            a.output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
            print('EVIDENCE SAVED:',a.output)
    except (ValueError,OSError) as e:
        p.exit(2,f'BLOCKED: {e}\nZERO ORDERS SENT\n')

if __name__=='__main__':
    main()
