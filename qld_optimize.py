#!/usr/bin/env python3
"""Research-only 25-combination QLD optimization; requires local qld_daily.csv and qld_backtest.py."""
import argparse, pathlib, subprocess, sys, tempfile
import pandas as pd

p=argparse.ArgumentParser()
p.add_argument('--csv',default='qld_daily.csv')
p.add_argument('--base',default='qld_backtest.py')
p.add_argument('--out',default='qld_optimization')
a=p.parse_args()
base=pathlib.Path(a.base); data=pathlib.Path(a.csv).resolve(); out=pathlib.Path(a.out).resolve()
if not base.is_file() or not data.is_file():
    sys.exit('필요한 파일이 없습니다: qld_backtest.py 및 qld_daily.csv를 확인하세요.')
src=base.read_text(encoding='utf-8')
checks=['limit=avg_usd-2','if profit>=.15:','def buy(date,kind,usd_price,krw_budget)','if profit>=-.10:']
for check in checks:
    if check not in src: sys.exit(f'기존 코드 구조가 달라 안전하게 수정할 수 없습니다: {check}')
out.mkdir(parents=True,exist_ok=True)
results=[]
with tempfile.TemporaryDirectory() as tmp:
    script=pathlib.Path(tmp)/'run_variant.py'
    for tp in (10,12,15,20,25):
        for gap in (1,2,3,4,5):
            code=src.replace('limit=avg_usd-2',f'limit=avg_usd-{gap}')
            code=code.replace('if profit>=.15:',f'if profit>={tp/100:.8f}:')
            code=code.replace("'TP_15_PCT'",f"'TP_{tp}_PCT'")
            code=code.replace("'TP_15'",f"'TP_{tp}'")
            code=code.replace("(c.reason=='TP_15')",f"(c.reason=='TP_{tp}')")
            # Keep the original report names; parameter labels are stored separately.
            script.write_text(code,encoding='utf-8')
            dest=out/f'tp{tp}_gap{gap}'
            r=subprocess.run([sys.executable,str(script),'--csv',str(data),'--out',str(dest)],capture_output=True,text=True)
            if r.returncode:
                sys.exit(f'실패: TP {tp}%, gap ${gap}\n{r.stderr}\n{r.stdout}')
            s=pd.read_csv(dest/'summary.csv',index_col=0)['value']
            e=pd.read_csv(dest/'equity.csv')
            cashmin=float(e.cash_krw.min())
            results.append(dict(tp_pct=tp,b_gap_usd=gap,final_equity_krw=int(float(s['final_equity_krw'])),cagr_pct=float(s['cagr_pct']),mdd_pct=float(s['mdd_pct']),total_return_pct=float(s['total_return_pct']),tp_cycles=int(float(s['take_profit_cycles'])),hold_cycles=int(float(s['hold_cycles'])),min_cash_krw=int(cashmin),trades=int(float(s['trades']))))
            print(f'TP {tp:2d}% / B -${gap}: CAGR {float(s["cagr_pct"]):6.3f}%, MDD {float(s["mdd_pct"]):7.3f}%',flush=True)
res=pd.DataFrame(results)
res['return_to_drawdown']=res.cagr_pct/res.mdd_pct.abs().replace(0,float('nan'))
res.sort_values(['cagr_pct','mdd_pct'],ascending=[False,False]).to_csv(out/'optimization_results.csv',index=False,encoding='utf-8-sig')
print('\n기존 조건:',res[(res.tp_pct==15)&(res.b_gap_usd==2)].to_string(index=False))
print('\nCAGR 상위 5개:')
print(res.nlargest(5,'cagr_pct')[['tp_pct','b_gap_usd','cagr_pct','mdd_pct','final_equity_krw','min_cash_krw']].to_string(index=False))
print('\n위험대비수익 상위 5개:')
print(res.nlargest(5,'return_to_drawdown')[['tp_pct','b_gap_usd','cagr_pct','mdd_pct','return_to_drawdown']].to_string(index=False))
print('\n결과:',out/'optimization_results.csv')
