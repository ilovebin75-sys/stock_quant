#!/usr/bin/env python3
"""Compare QQQM L, N20/N30/N50, BUY_HOLD. Research only; no broker orders."""
import argparse
from pathlib import Path
import pandas as pd
from qqqm_ema_h_compare import load_prices, run as run_legacy
from qqqm_bull_lm_compare import run_variant

TRADE_COLUMNS = ['Date','Rule','Side','Qty','Close','SharesAfter','CashAfter']


def run_n(df, name, capital, start, end, fee, slip):
    core_fraction = {'N20': .20, 'N30': .30, 'N50': .50}[name]
    cash = float(capital)
    shares = 0
    below_days = 0
    exited_this_bear_regime = False
    trades, daily = [], []
    rows = df.loc[start:end]
    if rows.empty:
        raise ValueError('No price data in requested period')
    for dt, r in rows.iterrows():
        price = float(r.close)
        below = price < float(r.e200)
        below_days = below_days + 1 if below else 0
        if not below:
            exited_this_bear_regime = False
        bull = price > float(r.e200) and float(r.e20) > float(r.e60)
        side, rule, qty = 'HOLD', 'NONE', 0
        # Once per EMA200-below regime, trim to the retained core allocation.
        if shares > 0 and below_days >= 3 and not exited_this_bear_regime:
            qty = int(shares * (1 - core_fraction))
            exited_this_bear_regime = True
            if qty:
                side, rule = 'SELL', f'EMA200_3DAY_KEEP_{int(core_fraction*100)}PCT'
        elif bull:
            qty = int((cash + 1e-9) // (price * (1 + fee + slip)))
            if qty:
                side, rule = 'BUY', 'BULL_ENTRY' if shares == 0 else 'BULL_ADD'
        if qty > 0:
            if side == 'BUY':
                cash -= qty * price * (1 + fee + slip)
                shares += qty
            elif side == 'SELL':
                cash += qty * price * (1 - fee - slip)
                shares -= qty
            trades.append({'Date': dt.date().isoformat(), 'Rule': rule, 'Side': side,
                           'Qty': qty, 'Close': price, 'SharesAfter': shares,
                           'CashAfter': round(cash, 4)})
        equity = cash + shares * price
        daily.append({'Date': dt.date().isoformat(), 'Close': price, 'Equity': equity,
                      'Cash': cash, 'Shares': shares, 'Rule': rule,
                      'Executed': int(qty > 0),
                      'InvestedPct': 100 * shares * price / equity if equity else 0})
    d = pd.DataFrame(daily)
    eq = d.Equity
    summary = {'Strategy': name, 'InitialCapital': capital,
               'FinalEquity': round(float(eq.iloc[-1]), 2),
               'PnL': round(float(eq.iloc[-1] - capital), 2),
               'ReturnPct': round(100 * (float(eq.iloc[-1]) / capital - 1), 2),
               'MDDPct': round(100 * float((eq / eq.cummax() - 1).min()), 2),
               'Buys': sum(t['Side'] == 'BUY' for t in trades),
               'Sells': sum(t['Side'] == 'SELL' for t in trades),
               'RejectedBuys': 0, 'EndingShares': shares,
               'EndingCash': round(cash, 2),
               'AverageInvestedPct': round(float(d.InvestedPct.mean()), 2)}
    yearly, previous = [], capital
    for year, g in d.groupby(pd.to_datetime(d.Date).dt.year):
        v = float(g.Equity.iloc[-1])
        yearly.append({'Strategy': name, 'Year': year,
                       'StartEquity': round(previous, 2), 'EndEquity': round(v, 2),
                       'YearReturnPct': round(100 * (v / previous - 1), 2)})
        previous = v
    return d, pd.DataFrame(trades, columns=TRADE_COLUMNS), summary, yearly


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--csv', help='Historical QQQM CSV with Date,Close columns')
    parser.add_argument('--start', default='2021-08-02')
    parser.add_argument('--end', default='2026-11-05')
    parser.add_argument('--capital', type=float, default=31476.98)
    parser.add_argument('--fee', type=float, default=.0007)
    parser.add_argument('--slippage', type=float, default=.0005)
    parser.add_argument('--out', default='qqqm_bull_n_results')
    args = parser.parse_args()
    if args.capital <= 0 or args.fee < 0 or args.slippage < 0:
        parser.error('Capital must be positive and trading costs nonnegative')
    df = load_prices(args.csv, args.end)
    if len(df.loc[df.index < pd.Timestamp(args.start)]) < 200:
        raise ValueError('Need at least 200 trading days before start for EMA warm-up')
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    summaries, years, curves = [], [], None
    for name in ('L', 'N20', 'N30', 'N50', 'BUY_HOLD'):
        if name == 'L':
            d, t, s, y = run_variant(df, name, args.capital, args.start, args.end, args.fee, args.slippage)
        elif name == 'BUY_HOLD':
            d, t, s, y = run_legacy(df, name, args.capital, args.start, args.end, args.fee, args.slippage)
            d['InvestedPct'] = 100 * d.Shares * d.Close / d.Equity
            s['AverageInvestedPct'] = round(float(d.InvestedPct.mean()), 2)
        else:
            d, t, s, y = run_n(df, name, args.capital, args.start, args.end, args.fee, args.slippage)
        summaries.append(s)
        years.extend(y)
        d.to_csv(out / f'daily_{name}.csv', index=False)
        t.to_csv(out / f'trades_{name}.csv', index=False)
        c = d[['Date', 'Equity']].rename(columns={'Equity': name})
        curves = c if curves is None else curves.merge(c, on='Date')
    pd.DataFrame(summaries).to_csv(out / 'comparison.csv', index=False)
    pd.DataFrame(years).to_csv(out / 'yearly.csv', index=False)
    curves.to_csv(out / 'equity_curves.csv', index=False)
    try:
        import matplotlib.pyplot as plt
        fig, ax = plt.subplots(figsize=(11, 6))
        for name in ('L', 'N20', 'N30', 'N50', 'BUY_HOLD'):
            ax.plot(pd.to_datetime(curves.Date), 100 * (curves[name] / args.capital - 1), label=name)
        ax.set(title='QQQM Core Holdings Strategy Comparison', xlabel='Date', ylabel='Cumulative return (%)')
        ax.legend()
        ax.grid(alpha=.25)
        fig.tight_layout()
        fig.savefig(out / 'comparison.png', dpi=150)
        plt.close(fig)
    except ImportError:
        print('matplotlib not installed; chart skipped')
    print(pd.DataFrame(summaries).to_string(index=False))
    print('\nSaved:', out.resolve())
    print('RESEARCH ONLY. Same-day close signal/fill is optimistic; no live orders.')


if __name__ == '__main__':
    main()
