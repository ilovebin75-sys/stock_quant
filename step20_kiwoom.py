#!/usr/bin/env python3
"""STEP20 Kiwoom REST API readiness: read-only CLI authentication and strategy targets.
No order submission, no credentials saved or logged.
"""
import argparse
import csv
import json
import math
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

TICKERS = ('TSLA', 'NVDA', 'QQQ')
OUT = Path('step20_kiwoom_results')

def load_prices():
    import pandas as pd
    data = {}
    for symbol in TICKERS:
        path = Path('data') / f'{symbol}.csv'
        if not path.exists():
            raise FileNotFoundError(f'{path} 없음. 기존 주가 CSV를 확인하세요.')
        frame = pd.read_csv(path)
        if 'Date' not in frame or 'Close' not in frame:
            raise ValueError(f'{path}: Date, Close 열 필요')
        frame['Date'] = pd.to_datetime(frame['Date'], utc=True, errors='coerce').dt.tz_convert(None).dt.normalize()
        frame['Close'] = pd.to_numeric(frame['Close'], errors='coerce')
        frame = frame.dropna(subset=['Date', 'Close']).sort_values('Date')
        if frame['Date'].duplicated().any() or (frame['Close'] <= 0).any():
            raise ValueError(f'{path}: 중복 날짜 또는 비정상 가격')
        data[symbol] = frame.set_index('Date')['Close']
    prices = pd.concat(data, axis=1, join='inner').dropna().sort_index()
    if len(prices) < 62:
        raise ValueError('공통 거래일 데이터가 62일 미만입니다.')
    return prices

def capped_weights(raw, cap=0.45):
    import numpy as np
    arr = np.asarray(raw, dtype=float)
    if not np.isfinite(arr).all() or (arr < 0).any() or arr.sum() <= 0:
        raise ValueError('비중 계산 실패')
    alloc = np.zeros(len(arr))
    free = np.ones(len(arr), dtype=bool)
    remaining = 1.0
    while free.any():
        idx = np.flatnonzero(free)
        candidate = remaining * arr[idx] / arr[idx].sum()
        over = candidate > cap + 1e-12
        if not over.any():
            alloc[idx] = candidate
            break
        alloc[idx[over]] = cap
        remaining -= cap * over.sum()
        free[idx[over]] = False
    if abs(alloc.sum() - 1) > 1e-8:
        raise AssertionError('비중 합계가 100%가 아닙니다.')
    return alloc

def build_target(strategy):
    import numpy as np
    import pandas as pd
    prices = load_prices()
    last_date = prices.index[-1]
    # 60 daily returns = 61 closing prices; latest available date used for signal only.
    sigma = prices.pct_change().iloc[-60:].std(ddof=1)
    if strategy == 'EQUAL':
        weights = np.repeat(1/3, 3)
    else:
        if sigma.isna().any() or (sigma <= 0).any():
            raise ValueError('변동성 데이터 오류')
        inverse = 1 / sigma.to_numpy()
        weights = inverse / inverse.sum()
        if strategy == 'VOL_CAP45':
            weights = capped_weights(weights)
    rows = [dict(Ticker=t, Reference_Close=float(prices.iloc[-1][t]),
                 Target_Weight=float(w), Target_Weight_Pct=float(w*100),
                 Signal_Date=last_date.strftime('%Y-%m-%d'))
            for t,w in zip(TICKERS, weights)]
    # Do not generate orders based on stale price files.
    age_days = (datetime.now(timezone.utc).date() - last_date.date()).days
    return rows, age_days

def auth_status(profile):
    binary = shutil.which('kiwoomcli')
    if not binary:
        return dict(status='NOT_INSTALLED', detail='공식 kwcli 설치 필요: uv tool install kwcli')
    cmd = [binary, 'auth', 'status']
    if profile:
        cmd += ['--profile', profile]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return dict(status='ERROR', detail=str(exc))
    # Avoid recording or printing CLI output: may contain account metadata.
    return dict(status='CLI_OK' if proc.returncode == 0 else 'CLI_ERROR',
                exit_code=proc.returncode,
                detail='CLI 인증 상태 명령 종료. 상세 내용은 터미널에서 직접 확인하세요.')

def main():
    parser = argparse.ArgumentParser(description='STEP 20: Kiwoom API preparation, no orders')
    parser.add_argument('--strategy', choices=['EQUAL', 'INV_VOL', 'VOL_CAP45'], default='VOL_CAP45')
    parser.add_argument('--profile', default='', help='kiwoomcli 프로필 별칭 (선택)')
    parser.add_argument('--skip-auth', action='store_true', help='API 인증 점검 없이 전략만 계산')
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    rows, age = build_target(args.strategy)
    auth = {'status': 'SKIPPED'} if args.skip_auth else auth_status(args.profile)
    with (OUT / 'target_weights.csv').open('w', newline='', encoding='utf-8-sig') as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    status = {
        'broker': 'KIWOOM', 'strategy': args.strategy,
        'signal_date': rows[0]['Signal_Date'], 'data_age_calendar_days': age,
        'data_warning': 'STALE_OR_FUTURE' if age > 7 or age < 0 else 'CHECK_MARKET_CALENDAR',
        'authentication': auth,
        'orders_enabled': False,
        'live_orders_submitted': 0,
        'next_steps': ['공식 키움 CLI 인증 및 미국주식 조회 확인',
                       '공식 미국주식 계좌 조회 명세 확인',
                       'STEP 16/18 백테스트 차이 검증',
                       '실제 주문 전 주문 한도/중복 방지/긴급 정지 기능 구현']
    }
    (OUT / 'readiness.json').write_text(json.dumps(status, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'전략: {args.strategy} | 신호 기준일: {rows[0]["Signal_Date"]} | 데이터 경과일: {age}')
    for row in rows:
        print(f'  {row["Ticker"]:4s}  {row["Target_Weight_Pct"]:6.2f}%  close={row["Reference_Close"]:.2f}')
    print(f'키움 인증 점검: {auth["status"]}')
    if age > 7 or age < 0:
        print('주의: 데이터 최신성 이상. 주문에 사용하지 마세요.')
    print('실제 주문 전송: 비활성화')
    print(f'결과: {OUT.resolve()}')

if __name__ == '__main__':
    main()
