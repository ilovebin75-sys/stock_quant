import csv
import re
import time
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
import requests

BASE = 'https://m.stock.naver.com'
S = requests.Session()
S.headers.update({'User-Agent': 'Mozilla/5.0', 'Referer': BASE+'/', 'Accept': 'application/json'})
FIELDS = {'Open':'openPrice','High':'highPrice','Low':'lowPrice','Close':'closePrice','Volume':'accumulatedTradingVolume'}

def get(path, **params):
    r = S.get(BASE + path, params=params, timeout=25)
    r.raise_for_status()
    return r.json()

def resolve(query):
    data = get('/front-api/search/autoComplete', query=query, target='stock')
    items = data.get('result', {}).get('items', [])
    choices = []
    for item in items:
        url = item.get('url','') or ''
        match = re.search(r'/(domestic/stock|worldstock/(?:stock|etf))/([^/?#]+)', url)
        if match:
            market, code = match.groups()
            entry = (market, code, str(item.get('name') or item.get('stockName') or code))
            if entry not in choices: choices.append(entry)
    if not choices:
        raise ValueError('검색 결과 없음. 네이버 종목 상세 주소의 종목코드로 다시 시도하세요.')
    for i, (market, code, name) in enumerate(choices[:20], 1):
        print(f'{i}. {name} ({code})')
    n = int(input('종목 선택 번호: '))
    if not 1 <= n <= min(20,len(choices)): raise ValueError('잘못된 선택 번호')
    return choices[n-1]

def parse_day(s):
    return datetime.strptime(s.replace('-',''), '%Y%m%d').date()

def number(v):
    d = Decimal(str(v).replace(',','').strip())
    if not d.is_finite() or d < 0: raise ValueError('잘못된 가격/거래량')
    return format(d,'f')

def fetch(market, code, start, end):
    paths = [f'/api/stock/{code}/price'] if market.startswith('domestic') else [f'/api/stock/{code}/price', f'/api/worldstock/stock/{code}/price']
    rows = {}; previous = None
    for page in range(1,5001):
        if page == 1:
            for path in paths:
                try:
                    batch = get(path,pageSize=60,page=page)
                    if not isinstance(batch,list) or not batch or not all(k in batch[0] for k in ['localTradedAt',*FIELDS.values()]): raise ValueError('응답 구조 불일치')
                    break
                except (requests.RequestException,ValueError,TypeError,KeyError) as e:
                    last = e
            else: raise RuntimeError(f'시세 조회 실패: {last}')
        else:
            batch = get(path,pageSize=60,page=page)
        if not isinstance(batch,list): raise ValueError('시세 응답 형식 변경')
        if not batch:
            print('서버 제공 데이터 마지막 페이지 도달: 상장일 또는 조회 한도 확인 필요')
            break
        dates = [date.fromisoformat(str(x['localTradedAt'])[:10]) for x in batch]
        oldest = min(dates)
        if previous is not None and oldest >= previous: raise RuntimeError('페이지 진행 중단: 중복 응답으로 저장하지 않습니다.')
        previous = oldest
        for d,x in zip(dates,batch):
            if start <= d <= end:
                row = {'Date':d.isoformat(), **{k:number(x[v]) for k,v in FIELDS.items()}}
                if d in rows and rows[d] != row: raise ValueError('중복 날짜 값 불일치')
                rows[d] = row
        print(f'수집 중: {page}페이지 / {len(rows)}건 / {oldest}')
        if oldest <= start: break
        time.sleep(1)
    else: raise RuntimeError('최대 조회 페이지 초과')
    return [rows[d] for d in sorted(rows)]

def main():
    print('=== 네이버 증권 일별 주가 CSV ===')
    q = input('종목명 또는 티커: ').strip()
    if not q: raise ValueError('종목을 입력하세요.')
    start = parse_day(input('시작일 [2020-01-01]: ').strip() or '2020-01-01')
    end = parse_day(input('종료일 [오늘]: ').strip() or date.today().isoformat())
    if start > end or end > date.today(): raise ValueError('조회 기간 오류')
    market,code,name = resolve(q)
    rows = fetch(market,code,start,end)
    if not rows: raise ValueError('해당 기간 데이터 없음')
    folder = Path.home()/'stock_quant'/'naver_data'; folder.mkdir(parents=True,exist_ok=True)
    safe = re.sub(r'[^A-Za-z0-9._-]','_',code)
    path = folder/f'{safe}_{start}_{end}.csv'
    if path.exists() and input('기존 파일 덮어쓰기? (y/N): ').lower() != 'y': return
    with path.open('w',encoding='utf-8-sig',newline='') as f:
        w = csv.DictWriter(f,fieldnames=['Date',*FIELDS]); w.writeheader(); w.writerows(rows)
    print(f'저장 완료: {path}\n{len(rows)}건 / 실제 기간 {rows[0]["Date"]} ~ {rows[-1]["Date"]}')
    print('주의: 수정주가 여부, 정규장 기준 및 거래일 누락은 네이버 화면과 비교 확인하세요.')

if __name__ == '__main__':
    try: main()
    except (Exception,KeyboardInterrupt) as e:
        print(f'실패: {e}'); raise SystemExit(1)
