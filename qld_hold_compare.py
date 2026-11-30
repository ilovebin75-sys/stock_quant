#!/usr/bin/env python3
"""Compare QLD day-40 exit vs unconditional hold. Research only; never sends orders."""
import argparse, pathlib, subprocess, sys, tempfile
import pandas as pd
p=argparse.ArgumentParser()
p.add_argument('--csv',default='qld_daily.csv')
p.add_argument('--base',default='qld_backtest.py')
p.add_argument('--out',default='qld_hold_comparison')
a=p.parse_args()
base=pathlib.Path(a.base)
data=pathlib.Path(a.csv).resolve()
out=pathlib.Path(a.out).resolve()
if not base.is_file() or not data.is_file(): sys.exit('qld_backtest.py / qld_daily.csv 파일을 확인하세요.')
src=base.read_text(encoding='utf-8')
checks=['limit=avg_usd-2','if profit>=.15:',"if profit>=-.10:","sell(date,'DAY40_EXIT',shares,close)","reason='DAY40_HOLD'"]
for s in checks:
 if s not in src: sys.exit('기준 코드가 예상과 다릅니다: '+s)
out.mkdir(parents=True,exist_ok=True)
rows=[]
with tempfile.TemporaryDirectory() as tmp:
 script=pathlib.Path(tmp)/'strategy.py'
 for tp in [15,20]:
  for hold in [False,True]:
   code=src.replace('if profit>=.15:',f'if profit>={tp/100:.8f}:')
   code=code.replace("'TP_15_PCT'",f"'TP_{tp}_PCT'").replace("'TP_15'",f"'TP_{tp}'").replace("(c.reason=='TP_15')",f"(c.reason=='TP_{tp}')")
   if hold:
    original="""    if profit>=-.10:
     sell(date,'DAY40_EXIT',shares,close)
     reason='DAY40_EXIT'
    else:reason='DAY40_HOLD'"""
    replacement="""    reason='DAY40_HOLD_ALL'"""
    if original not in code: sys.exit('40회차 분기 구조가 예상과 달라 중단했습니다.')
    code=code.replace(original,replacement)
    code=code.replace("(c.reason=='DAY40_HOLD')","(c.reason=='DAY40_HOLD_ALL')")
   script.write_text(code,encoding='utf-8')
   label=f'tp{tp}_'+('hold_all' if hold else 'original_exit')
   dest=out/label
   r=subprocess.run([sys.executable,str(script),'--csv',str(data),'--out',str(dest)],capture_output=True,text=True)
   if r.returncode: sys.exit(f'{label} 실행 실패:\n{r.stdout}\n{r.stderr}')
   s=pd.read_csv(dest/'summary.csv',index_col=0)['value']
   e=pd.read_csv(dest/'equity.csv')
   t=pd.read_csv(dest/'trades.csv')
   c=pd.read_csv(dest/'cycles.csv')
   row=dict(strategy=label,tp_pct=tp,day40_rule='HOLD_ALL' if hold else 'EXIT_IF_GE_MINUS10',final_equity_krw=int(float(s['final_equity_krw'])),cagr_pct=float(s['cagr_pct']),mdd_pct=float(s['mdd_pct']),total_return_pct=float(s['total_return_pct']),min_cash_krw=int(e.cash_krw.min()),ending_shares=int(float(s['ending_shares'])),tp_cycles=int((c.reason==f'TP_{tp}').sum()),day40_exit_cycles=int((c.reason=='DAY40_EXIT').sum()),day40_hold_cycles=int(c.reason.astype(str).str.startswith('DAY40_HOLD').sum()),trades=len(t))
   rows.append(row)
   print(f"{label}: final={row['final_equity_krw']:,} CAGR={row['cagr_pct']:.3f}% MDD={row['mdd_pct']:.3f}% min_cash={row['min_cash_krw']:,}",flush=True)
res=pd.DataFrame(rows)
res.to_csv(out/'comparison.csv',index=False,encoding='utf-8-sig')
print('\nSaved:',out/'comparison.csv')
