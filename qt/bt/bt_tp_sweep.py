"""k2 전략 익절 배수 비교 백테스트 (qld / tqqq 공용). 실제 qt.k2 전략 + qt.backtest.simulate.
액면분할(시가/전일종가 갭)은 자동으로 찾아 이전 가격을 보정. 지표는 데이터 처음부터, 매매는 시작일부터.
사용: python -m qt.bt.bt_tp_sweep --strategy tqqq --mults 1.10,1.12,1.15,1.20"""
import argparse, json
from datetime import date
from decimal import Decimal as D
from pathlib import Path

from qt.backtest import load_bars, simulate
from qt.strategies import load_strategy
from qt.bt.bt_qld_tp_sweep import Gate

PERIODS = [("2025", date(2025, 1, 1), date(2025, 12, 31)), ("2026", date(2026, 1, 1), date(2026, 12, 31)),
           ("2025~2026", date(2025, 1, 1), date(2026, 12, 31))]


def adjust_splits(bars):
    splits = []
    for x, y in zip(bars, bars[1:]):
        r = y["o"] / x["c"]
        if r < D("0.75") or r > D("1.3"):
            splits.append((y["d"], D(round(1 / float(r))) if r < 1 else D(1) / D(round(float(r)))))
    out = []
    for b in bars:
        k = D(1)
        for d, m in splits:
            if b["d"] < d:
                k *= m
        out.append({**b, **{f: b[f] / k for f in "ohlc"}} if k != 1 else b)
    return out, splits


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--strategy", default="tqqq")
    ap.add_argument("--mults", default="1.10,1.12,1.15,1.20")
    ap.add_argument("--config", default=str(Path.home() / "stock_quant/qt_config_k2.json"))
    ap.add_argument("--fee", default="0.0025")
    a = ap.parse_args()
    cfg = json.loads(Path(a.config).expanduser().read_text())["strategies"][a.strategy]
    bars, splits = adjust_splits(load_bars(Path(__file__).resolve().parents[1] / f"{a.strategy}_daily.json"))
    cap = D(str(cfg.get("max_order_notional_usd"))) if cfg.get("max_order_notional_usd") else None
    fx = D(str(cfg["params"].get("fx_krw_per_usd", "1400")))
    tot = D(str(cfg["max_total_invested_krw"])) / fx if cfg.get("max_total_invested_krw") else None
    out = {"splits": [str(s) for s in splits]}
    for name, s, e in PERIODS:
        rs = []
        for m in a.mults.split(","):
            sc = json.loads(json.dumps(cfg)); sc["params"]["tp_multiplier"] = m
            sc["initial_position"] = {"shares": 0, "avg_cost": 0}
            g = Gate(load_strategy(a.strategy, sc), s)
            bs = [b for b in bars if b["d"] <= e]
            r = simulate(bs, g, init_shares=0, fee_rate=D(a.fee), max_notional=cap, max_total_cost=tot)
            rows = [x for x in r["rows"] if x["date"] >= s]
            rs.append({"mult": m, "A": r["counts"]["A"], "B": r["counts"]["B"], "s_orders": g.s_orders, "tp": r["counts"]["S"],
                       "peak_in": r["peak_invested"], "peak_shares": r["peak_shares"], "pnl": r["total_pnl"], "realized": r["realized"],
                       "ret": r["return_on_peak_invested"], "xirr": r["xirr"], "final_shares": r["final_shares"],
                       "worst": min(((x["value"] - x["cost"]) / x["cost"] for x in rows if x["cost"] > 0), default=D(0)),
                       "first_buy": r["first_buy"], "end": bs[-1]["d"],
                       "bh": bs[-1]["c"] / next(b for b in bs if b["d"] >= s)["c"] - 1})
        out[name] = rs
    print(json.dumps(out, default=str, ensure_ascii=False))


if __name__ == "__main__":
    main()
