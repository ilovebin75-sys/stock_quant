#!/usr/bin/env python3
"""STEP60 offline hypothetical price-change buy-only simulation. NEVER sends orders."""
import argparse, json, hashlib, itertools, math
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

SYMS=('TSLA','NVDA','QQQ')
TARGET={'TSLA':0.257,'NVDA':0.293,'QQQ':0.450}
BASE_SHARES={'TSLA':1,'NVDA':3,'QQQ':1}
BASE_CASH=Decimal('1293.69')
FEE=Decimal('0.001')
MAX_WEIGHT=0.45
OUT=Path('step23_kiwoom_results/step60_paper_price_change_simulation.json')

def money(x):
    return x.quantize(Decimal('0.01'),rounding=ROUND_HALF_UP)

def main():
    ap=argparse.ArgumentParser(description='OFFLINE paper-only simulation; no broker API or orders')
    ap.add_argument('action',choices=['simulate'])
    for s in SYMS: ap.add_argument('--'+s.lower(),required=True,type=Decimal)
    ap.add_argument('--new-cash',type=Decimal,default=Decimal('0'))
    ap.add_argument('--assume-step58-paper-filled',action='store_true',required=True)
    a=ap.parse_args()
    prices={s:getattr(a,s.lower()) for s in SYMS}
    if any(not v.is_finite() or v<=0 for v in prices.values()): ap.error('All prices must be finite positive USD values')
    if not a.new_cash.is_finite() or a.new_cash<0: ap.error('--new-cash must be nonnegative')
    cash=BASE_CASH+a.new_cash
    if cash>Decimal('1000000'): ap.error('simulation cash safety limit exceeded')
    # Model target weights over invested equity only, not including uninvested cash.
    def score(shares):
        gross=sum(prices[s]*shares[s] for s in SYMS)
        if gross<=0:return float('inf')
        return sum((float(prices[s]*shares[s]/gross)-TARGET[s])**2 for s in SYMS)
    baseline_score=score(BASE_SHARES)
    best=None
    # Exhaustive search with explicit bounded runtime; reject huge search spaces.
    ranges=[range(int(cash/prices[s])+1) for s in SYMS]
    combinations=math.prod(len(r) for r in ranges)
    if combinations>2_000_000: ap.error('too many candidate combinations; reduce cash or use larger prices')
    for nums in itertools.product(*ranges):
        added=dict(zip(SYMS,nums))
        gross_add=sum(prices[s]*added[s] for s in SYMS)
        cost=money(gross_add+money(gross_add*FEE))
        if cost>cash:continue
        holdings={s:BASE_SHARES[s]+added[s] for s in SYMS}
        invested=sum(prices[s]*holdings[s] for s in SYMS)
        weights={s:float(prices[s]*holdings[s]/invested) for s in SYMS}
        if any(w>MAX_WEIGHT+1e-10 for w in weights.values()):continue
        err=score(holdings)
        # Only improve target fit; never force buys for utilization alone.
        if err>=baseline_score-1e-12 and any(nums):continue
        candidate=(err,-float(gross_add),nums,cost,holdings,weights)
        if best is None or candidate[:3]<best[:3]:best=candidate
    if best is None:
        added={s:0 for s in SYMS}; holdings=BASE_SHARES.copy(); cost=Decimal('0'); weights={s:float(prices[s]*holdings[s]/sum(prices[t]*holdings[t] for t in SYMS)) for s in SYMS}; reason='NO_FEASIBLE_IMPROVING_BUY'
    else:
        _,_,nums,cost,holdings,weights=best
        added=dict(zip(SYMS,nums)); reason='IMPROVES_TARGET_FIT' if any(nums) else 'HOLD_CASH_NO_IMPROVEMENT'
    result={'status':'PAPER_ONLY_BLOCKED','assumption':'STEP58_HYPOTHETICAL_FILLED_NOT_BROKER_HOLDINGS',
        'prices_usd_reference_only':{s:str(prices[s]) for s in SYMS},
        'quote_freshness':'UNVERIFIED_USER_INPUT','broker_reconciliation':'UNVERIFIED',
        'target_weights':TARGET,'max_invested_weight':MAX_WEIGHT,
        'starting_paper_shares':BASE_SHARES,'starting_paper_cash_usd':str(BASE_CASH),
        'new_hypothetical_cash_usd':str(a.new_cash),'additional_paper_buy_shares':added,
        'post_paper_shares':holdings,'estimated_additional_cost_usd':str(cost),
        'paper_cash_carried_usd':str(money(cash-cost)),
        'post_paper_invested_weights_pct':{s:round(weights[s]*100,2) for s in SYMS},
        'decision':reason,'no_broker_orders_sent':True,
        'note':'Price changes can cause existing hypothetical holdings to breach 45%; buy-only simulation will not sell them.'}
    OUT.parent.mkdir(parents=True,exist_ok=True)
    OUT.write_text(json.dumps(result,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
    print('STEP60: PAPER_ONLY_BLOCKED (OFFLINE PRICE CHANGE SIMULATION)')
    print('Hypothetical starting shares:',BASE_SHARES)
    print('Additional hypothetical buy shares:',added)
    print('Post-paper shares:',holdings)
    print('Estimated additional cost (USD):',cost)
    print('Cash carried forward (USD):',money(cash-cost))
    print('Post-paper invested weights (%):',result['post_paper_invested_weights_pct'])
    print('Decision:',reason)
    print('Quote freshness: UNVERIFIED; broker reconciliation: UNVERIFIED')
    print('Status:',OUT)
    print('Execution NOT approved; NO broker orders sent.')

if __name__=='__main__': main()
