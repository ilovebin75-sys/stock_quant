"""STEP 11: Accounting, fee replay, and underweight/re-entry diagnostics.
Run: python step11_audit.py from stock_quant (after STEP 9).
Uses continuous_results/{ticker}_{strategy}_daily.csv; no live orders.
"""
from pathlib import Path
import numpy as np
import pandas as pd

SOURCE = Path("continuous_results")
OUT = Path("step11_results")
TICKERS = ("TSLA", "NVDA", "QQQ")
STRATEGIES = ("BUY_HOLD", "B_TREND", "D_CORE", "G_DEFENSE")
INITIAL = 10000.0
FEE_RATE = 0.001
TOL = 1e-5

def load(ticker, strategy):
    path = SOURCE / f"{ticker}_{strategy}_daily.csv"
    if not path.exists():
        raise FileNotFoundError(f"{path} 없음. python continuous_backtest.py 먼저 실행하세요.")
    d = pd.read_csv(path, encoding="utf-8-sig", parse_dates=["Date"]).set_index("Date").sort_index()
    required = ["Close", "Equity", "Cash", "Shares", "Stock_Weight",
                "Target_Weight", "Fee_USD", "Traded_USD"]
    missing = sorted(set(required) - set(d.columns))
    if missing:
        raise ValueError(f"{path}: 누락된 열 {missing}")
    if d.index.has_duplicates or d[required].isna().any().any() or (d.Close <= 0).any():
        raise ValueError(f"{path}: 중복 날짜, 결측치 또는 비정상 가격")
    return d

def replay(d, fee_rate):
    """Exact STEP 9 rebalance math with an independently maintained ledger."""
    cash, shares, last_target = INITIAL, 0., None
    rows = []
    for i, (dt, r) in enumerate(d.iterrows()):
        price = float(r.Close)
        target = float(r.Target_Weight)  # recorded executed target; do not shift again
        if not (0 <= target <= 1):
            raise ValueError("Invalid target")
        before = cash + shares * price
        fee = turnover = 0.
        if last_target is None or abs(target-last_target) > 1e-12:
            gap = target*before - shares*price
            if gap > 1e-10:
                turnover = min(gap/(1+target*fee_rate), cash/(1+fee_rate))
                fee = turnover*fee_rate
                cash -= turnover+fee
                shares += turnover/price
            elif gap < -1e-10:
                turnover = min(-gap/(1-target*fee_rate), shares*price)
                fee = turnover*fee_rate
                cash += turnover-fee
                shares -= turnover/price
            last_target = target
        equity = cash + shares*price
        rows.append(dict(Date=dt, Cash= cash, Shares=shares, Equity=equity,
                         Fee_USD=fee, Traded_USD=turnover))
    return pd.DataFrame(rows).set_index("Date")

def audit_one(ticker, strategy, d):
    market_value = d.Shares*d.Close
    identity = (d.Equity-d.Cash-market_value).abs()
    weights = (d.Stock_Weight-market_value/d.Equity).abs()
    # Day-to-day cash/stock-flow consistency, inferred from shares.
    shares_delta = d.Shares.diff().fillna(d.Shares.iloc[0])
    traded_expected = shares_delta.abs()*d.Close
    fee_expected = traded_expected*FEE_RATE
    cash_expected = -shares_delta*d.Close - d.Fee_USD
    cash_delta = d.Cash.diff().fillna(d.Cash.iloc[0]-INITIAL)
    trade_error = (d.Traded_USD-traded_expected).abs()
    fee_error = (d.Fee_USD-fee_expected).abs()
    cash_error = (cash_delta-cash_expected).abs()
    # Recompute the actual path with and without fees.
    replay_fee = replay(d, FEE_RATE)
    replay_zero = replay(d, 0.)
    replay_err = (replay_fee.Equity-d.Equity).abs()
    final_gap = float(replay_zero.Equity.iloc[-1]-replay_fee.Equity.iloc[-1])
    # Fee-free performance can be worse due to fee-induced path differences.
    # Thus signed fee drag is reported, not forcibly clipped to zero.
    errors = [identity.max(), weights.max(), trade_error.max(),
              fee_error.max(), cash_error.max(), replay_err.max()]
    passed = all(float(x) <= TOL for x in errors)
    return dict(Ticker=ticker, Strategy=strategy, Rows=len(d),
                Accounting_OK=passed, Max_Identity_Error_USD=float(identity.max()),
                Max_Weight_Error=float(weights.max()),
                Max_Trade_Error_USD=float(trade_error.max()),
                Max_Fee_Error_USD=float(fee_error.max()),
                Max_Cash_Error_USD=float(cash_error.max()),
                Max_Replay_Error_USD=float(replay_err.max()),
                Paid_Fees_USD=float(d.Fee_USD.sum()),
                Zero_Fee_Final_USD=float(replay_zero.Equity.iloc[-1]),
                Actual_Final_USD=float(d.Equity.iloc[-1]),
                Signed_Fee_Impact_USD=final_gap,
                Signed_Fee_Impact_Pp=final_gap/INITIAL*100)

def episodes(ticker, strategy, d, bh):
    """Group contiguous days when strategy's *post-close* exposure < 99%.
    Price move on day t+1 is attributed to the exposure held after close t.
    Episodes are diagnostic, not counterfactual trading P&L.
    """
    weight = d.Stock_Weight.to_numpy()
    prices = d.Close.to_numpy()
    dates = d.index
    under = weight < .99
    episodes_out = []
    i = 0
    while i < len(d):
        if not under[i]:
            i += 1
            continue
        start = i
        while i+1 < len(d) and under[i+1]:
            i += 1
        end = i
        reentry = end+1 if end+1 < len(d) else None
        # Returns from close at first underweight day to next full-weight close,
        # or to final available close for open episodes.
        end_price_idx = reentry if reentry is not None else end
        ret = (prices[end_price_idx]/prices[start]-1)*100
        segment = d.iloc[start:end+1]
        rows = dict(Ticker=ticker, Strategy=strategy,
            Start=str(dates[start].date()),
            End=str(dates[end].date()),
            Reentry_Date=str(dates[reentry].date()) if reentry is not None else "",
            Closed=bool(reentry is not None),
            Underweight_Days=end-start+1,
            Mean_Weight_Pct=float(segment.Stock_Weight.mean()*100),
            Price_Move_To_Reentry_Pct=float(ret),
            Fees_During_Episode_USD=float(segment.Fee_USD.sum()))
        episodes_out.append(rows)
        i += 1
    return episodes_out

def main():
    OUT.mkdir(parents=True, exist_ok=True)
    checks, eps = [], []
    for ticker in TICKERS:
        bh = load(ticker, "BUY_HOLD")
        for strategy in STRATEGIES:
            d = load(ticker, strategy)
            if not d.index.equals(bh.index) or not np.allclose(d.Close, bh.Close):
                raise ValueError(f"{ticker}/{strategy}: benchmark date/price mismatch")
            checks.append(audit_one(ticker, strategy, d))
            if strategy != "BUY_HOLD":
                eps.extend(episodes(ticker, strategy, d, bh))
    audit = pd.DataFrame(checks)
    episodes_df = pd.DataFrame(eps, columns=[
        "Ticker","Strategy","Start","End","Reentry_Date","Closed",
        "Underweight_Days","Mean_Weight_Pct","Price_Move_To_Reentry_Pct",
        "Fees_During_Episode_USD"])
    audit.to_csv(OUT/"accounting_audit.csv", index=False, encoding="utf-8-sig")
    episodes_df.to_csv(OUT/"reentry_episodes.csv", index=False, encoding="utf-8-sig")
    if not episodes_df.empty:
        summary = (episodes_df.groupby(["Ticker","Strategy"],as_index=False)
            .agg(Episodes=("Underweight_Days","size"),
                 Average_Underweight_Days=("Underweight_Days","mean"),
                 Longest_Underweight_Days=("Underweight_Days","max"),
                 Avg_Price_Move_Pct=("Price_Move_To_Reentry_Pct","mean"),
                 Positive_Price_Move_Share=("Price_Move_To_Reentry_Pct",lambda x:(x>0).mean())))
        summary.to_csv(OUT/"reentry_summary.csv",index=False,encoding="utf-8-sig")
    else:
        pd.DataFrame(columns=["Ticker","Strategy","Episodes"]).to_csv(
            OUT/"reentry_summary.csv",index=False,encoding="utf-8-sig")
    print("\n=== STEP 11 accounting checks ===")
    print(audit[["Ticker","Strategy","Accounting_OK","Max_Replay_Error_USD",
                 "Paid_Fees_USD","Signed_Fee_Impact_USD"]].to_string(index=False))
    print(f"\nSaved: {OUT.resolve()}")
    if not audit.Accounting_OK.all():
        print("WARNING: accounting mismatch detected; review audit errors before strategy changes.")
    print("Note: underweight episodes are descriptive, not proof of causal opportunity cost.")

if __name__ == "__main__":
    main()
