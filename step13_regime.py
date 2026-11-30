"""STEP 13: Market-regime and fee-sensitivity audit.
Run from ~/stock_quant: python step13_regime.py
Requires step12_reentry.py and continuous_backtest.py, plus data/*.csv.
Exploratory only: 2023-2026 data have already been inspected.
"""
from pathlib import Path
import numpy as np
import pandas as pd
import continuous_backtest as cb
from step12_reentry import build_signals

OUT = Path("step13_results")
STRATEGIES = ("BUY_HOLD", "D_CORE", "D_FAST", "D_MA200")
FEE_RATES = (0., .001, .002)
REGIME_LOOKBACK = 63
REGIME_THRESHOLD = .05

def regime_labels(close):
    """Classification uses only prices known BEFORE the evaluated day's return."""
    prior_63d = close.shift(1) / close.shift(REGIME_LOOKBACK + 1) - 1
    labels = pd.Series("SIDEWAYS", index=close.index)
    labels[prior_63d > REGIME_THRESHOLD] = "UP"
    labels[prior_63d < -REGIME_THRESHOLD] = "DOWN"
    labels[prior_63d.isna()] = "UNKNOWN"
    return labels

def safe_simulate(df, target, fee):
    previous = cb.FEE
    try:
        cb.FEE = fee
        return cb.simulate(df, target)
    finally:
        cb.FEE = previous

def daily_returns(sim):
    # Initial $10k equity is the reference for the first day's return.
    return sim.Equity.pct_change().fillna(sim.Equity.iloc[0] / cb.INITIAL - 1)

def compound(x):
    return float((1 + x).prod() - 1) if len(x) else np.nan

def maxdd(eq):
    return float((eq / eq.cummax() - 1).min()) if len(eq) else np.nan

def main():
    OUT.mkdir(exist_ok=True)
    regime_rows, month_rows, quarter_rows, fee_rows, contributions = [], [], [], [], []
    for ticker in cb.TICKERS:
        raw = cb.load(ticker)
        signals, valid = build_signals(raw, ticker)
        dates = raw.index[valid & (raw.index >= pd.Timestamp(cb.START)) &
                          (raw.index <= pd.Timestamp(cb.END))]
        if len(dates) < 64:
            raise ValueError(f"{ticker}: insufficient dates")
        df = raw.loc[dates]
        labels = regime_labels(raw.Close).reindex(dates)
        simulations = {name: safe_simulate(df, signals[name].loc[dates], .001)
                       for name in STRATEGIES}
        bh_ret = daily_returns(simulations["BUY_HOLD"])
        for name, sim in simulations.items():
            ret = daily_returns(sim)
            # Regime totals compound only returns on days with the given
            # prior-market regime, and are NOT a continuous tradable portfolio.
            for regime in ("UP", "DOWN", "SIDEWAYS"):
                mask = labels == regime
                sub = ret[mask]
                base = bh_ret[mask]
                regime_rows.append(dict(Ticker=ticker, Strategy=name, Regime=regime,
                    Days=int(mask.sum()), Strategy_Compounded_Pct=round(compound(sub)*100,3),
                    BH_Compounded_Pct=round(compound(base)*100,3),
                    Excess_Compounded_Pp=round((compound(sub)-compound(base))*100,3),
                    Avg_Weight_Pct=round(float(sim.Stock_Weight[mask].mean()*100),2),
                    Fees_USD=round(float(sim.Fee_USD[mask].sum()),2)))
            for freq, dest in (("M",month_rows), ("Q",quarter_rows)):
                # No account reset: compound the continuous account's daily returns.
                for period, group in ret.groupby(ret.index.to_period(freq)):
                    b = bh_ret.loc[group.index]
                    sreturn = compound(group)
                    breturn = compound(b)
                    dest.append(dict(Ticker=ticker, Strategy=name, Period=str(period),
                        Trading_Days=len(group),
                        Return_Pct=round(sreturn*100,3),
                        BH_Return_Pct=round(breturn*100,3),
                        Excess_Return_Pp=round((sreturn-breturn)*100,3)))
            # Signed daily contribution from lower exposure, using PREVIOUS
            # close exposure, to avoid attributing returns to a future position.
            exposure = sim.Stock_Weight.shift(1).fillna(0)
            price_ret = df.Close.pct_change().fillna(0)
            approximate = (exposure - 1) * price_ret
            contributions.append(dict(Ticker=ticker,Strategy=name,
                Underweight_Days=int((exposure < .99).sum()),
                Positive_Market_Days_Underweight=int(((price_ret>0)&(exposure<.99)).sum()),
                Negative_Market_Days_Underweight=int(((price_ret<0)&(exposure<.99)).sum()),
                Missed_Upside_Arithmetic_Pp=round(float((-approximate[price_ret>0]).sum()*100),3),
                Avoided_Downside_Arithmetic_Pp=round(float(approximate[price_ret<0].sum())*100,3)))
            for fee in FEE_RATES:
                scenario = safe_simulate(df, signals[name].loc[dates], fee)
                eq = scenario.Equity
                fee_rows.append(dict(Ticker=ticker,Strategy=name,Fee_Rate_Pct=fee*100,
                    Final_USD=round(float(eq.iloc[-1]),2),
                    Total_Return_Pct=round((eq.iloc[-1]/cb.INITIAL-1)*100,3),
                    MDD_Pct=round(maxdd(pd.concat([pd.Series([cb.INITIAL]),eq.reset_index(drop=True)]))*100,3),
                    Fees_USD=round(float(scenario.Fee_USD.sum()),2),
                    Trade_Days=int((scenario.Traded_USD>1e-8).sum())))
    for filename, rows in [
        ("regime_summary.csv",regime_rows),
        ("monthly_excess.csv",month_rows),
        ("quarterly_excess.csv",quarter_rows),
        ("fee_sensitivity.csv",fee_rows),
        ("exposure_attribution.csv",contributions),
    ]:
        pd.DataFrame(rows).to_csv(OUT/filename,index=False,encoding="utf-8-sig")
    fee_df=pd.DataFrame(fee_rows)
    print("\n=== STEP 13: fee sensitivity (0.1% each side) ===")
    print(fee_df[np.isclose(fee_df.Fee_Rate_Pct,.1)][
        ["Ticker","Strategy","Total_Return_Pct","MDD_Pct","Fees_USD"]].to_string(index=False))
    print("\nFiles saved in",OUT.resolve())
    print("Regimes use PRIOR 63-trading-day price change, +/-5% thresholds.")
    print("Regime compounded returns are conditional diagnostics, NOT a tradable regime strategy.")
    print("All tested periods are research/in-sample; no unseen holdout is claimed.")

if __name__=="__main__":
    main()
