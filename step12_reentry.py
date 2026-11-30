"""STEP 12 — fixed-rule re-entry research (NOT an out-of-sample test).
Run in ~/stock_quant: python step12_reentry.py
Requires continuous_backtest.py and data/{TSLA,NVDA,QQQ}.csv.
No real orders; fractional shares, 0.1% each-side fee, 0% cash yield.
"""
from pathlib import Path
import numpy as np
import pandas as pd
from continuous_backtest import (TICKERS, INITIAL, CORE, START, END,
                                 load, simulate, stats)

OUT = Path("step12_results")

def build_signals(raw, ticker):
    c = raw.Close
    ma20 = c.rolling(20).mean()
    ma50 = c.rolling(50).mean()
    ma200 = c.rolling(200).mean()
    valid = ma200.notna()
    # D_CORE: the STEP 9 baseline, identical signal definition.
    long_trend = (c > ma200) & (ma50 > ma200)
    # Candidate 1: faster re-entry on a 20-day trend recovery,
    # only when price is already above its 200-day moving average.
    fast = long_trend | ((c > ma20) & (ma20 > ma50) & (c > ma200))
    # Candidate 2: maintain full exposure when price > MA200.
    # This reduces defensive exits, not a forecast of future performance.
    simple = c > ma200
    core = CORE[ticker]
    weights = {
        "BUY_HOLD": pd.Series(1., index=c.index),
        "D_CORE": core + (1-core)*long_trend.astype(float),
        "D_FAST": core + (1-core)*fast.astype(float),
        "D_MA200": core + (1-core)*simple.astype(float),
    }
    return weights, valid

def diagnostics(sim, name, ticker):
    weights = sim.Stock_Weight
    low = weights < .99
    starts = low & ~low.shift(fill_value=False)
    ends = ~low & low.shift(fill_value=False)
    # Last partial episode is excluded from closed-episode duration.
    episode_lengths = []
    start = None
    for idx, (date, is_low) in enumerate(low.items()):
        if is_low and start is None:
            start = idx
        if not is_low and start is not None:
            episode_lengths.append(idx-start)
            start = None
    return {
        "Ticker":ticker, "Strategy":name,
        "Underweight_Episodes":int(starts.sum()),
        "Closed_Episodes":len(episode_lengths),
        "Avg_Closed_Days":float(np.mean(episode_lengths)) if episode_lengths else np.nan,
        "Max_Closed_Days":max(episode_lengths) if episode_lengths else np.nan,
        "Days_Underweight":int(low.sum()),
        "Average_Weight_Pct":round(weights.mean()*100, 2),
        "Trade_Days":int((sim.Traded_USD > 1e-8).sum()),
        "Total_Fees_USD":round(float(sim.Fee_USD.sum()),2),
    }

def main():
    OUT.mkdir(parents=True, exist_ok=True)
    rows, episodes = [], []
    for ticker in TICKERS:
        raw = load(ticker)
        targets, valid = build_signals(raw, ticker)
        dates = raw.index[valid & (raw.index >= pd.Timestamp(START)) &
                          (raw.index <= pd.Timestamp(END))]
        if len(dates) < 30:
            raise ValueError(f"{ticker}: insufficient evaluation dates")
        period = raw.loc[dates]
        for name, signal in targets.items():
            sim = simulate(period, signal.loc[dates])
            sim.to_csv(OUT/f"{ticker}_{name}_daily.csv", encoding="utf-8-sig")
            rows.append(stats(sim, INITIAL, ticker, name, "FULL"))
            episodes.append(diagnostics(sim, name, ticker))
    summary = pd.DataFrame(rows)
    summary.to_csv(OUT/"strategy_summary.csv", index=False, encoding="utf-8-sig")
    diagnostics_df = pd.DataFrame(episodes)
    diagnostics_df.to_csv(OUT/"reentry_comparison.csv", index=False, encoding="utf-8-sig")
    baseline = summary[summary.Strategy == "BUY_HOLD"][
        ["Ticker","Total_Return_Pct","MDD_Pct"]].rename(columns={
        "Total_Return_Pct":"BH_Return_Pct","MDD_Pct":"BH_MDD_Pct"})
    compared = summary.merge(baseline, on="Ticker",validate="many_to_one")
    compared["Excess_Return_Pp"] = (compared.Total_Return_Pct-compared.BH_Return_Pct).round(3)
    compared["MDD_Improvement_Pp"] = (compared.MDD_Pct-compared.BH_MDD_Pct).round(3)
    compared["Pass_Both"] = (compared.Excess_Return_Pp > 0) & (compared.MDD_Improvement_Pp > 0)
    compared.to_csv(OUT/"vs_buyhold.csv", index=False, encoding="utf-8-sig")
    print("\n=== STEP 12: exploratory in-sample comparison ===")
    print(compared[["Ticker","Strategy","Total_Return_Pct","MDD_Pct",
                    "Excess_Return_Pp","MDD_Improvement_Pp","Fees_USD",
                    "Pass_Both"]].to_string(index=False))
    print("\n=== Exposure and re-entry ===")
    print(diagnostics_df[["Ticker","Strategy","Average_Weight_Pct",
                          "Days_Underweight","Avg_Closed_Days",
                          "Trade_Days"]].to_string(index=False))
    print(f"\nFiles saved in {OUT.resolve()}")
    print("CAUTION: 2023-2026 has already been examined; no blind validation.")
    print("Signals are computed at close t and executed at close t+1; this")
    print("is a simplified execution assumption, not a live-order simulation.")

if __name__ == "__main__":
    main()
