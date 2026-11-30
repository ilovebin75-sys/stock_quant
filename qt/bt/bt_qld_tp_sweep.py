"""QLD(k2) 익절 배수 비교 백테스트. 실제 qt.k2.strategies.qld 규칙 + qt.backtest.simulate 사용.
지표(RSI/MACD)는 데이터 처음(2022-11)부터 계산하고, 매매는 시작일부터만 허용한다(워밍업).
사용: python -m qt.bt.bt_qld_tp_sweep [--fee 0.0025] [--cap 850]"""
import argparse, json
from datetime import date
from decimal import Decimal as D
from pathlib import Path

from qt.backtest import load_bars, simulate
from qt.strategies import load_strategy

MULTS = ["1.10", "1.12", "1.15", "1.20", "1.25", "1.30", "1.35"]
PERIODS = [("2025", date(2025, 1, 1), date(2025, 12, 31)),
           ("2026", date(2026, 1, 1), date(2026, 12, 31)),
           ("2025~2026", date(2025, 1, 1), date(2026, 12, 31))]


SPLITS = [(date(2025, 11, 20), D(2))]          # QLD 2:1 액면분할 (키움 원본 일봉은 미보정)


def adjust_splits(bars):
    """분할일 이전 봉의 가격을 분할 비율로 나눠 수정주가로 맞춘다."""
    out = []
    for b in bars:
        k = D(1)
        for d, r in SPLITS:
            if b["d"] < d:
                k *= r
        out.append({**b, **{f: b[f] / k for f in ("o", "h", "l", "c")}} if k != 1 else b)
    return out


class Gate:
    """시작일 전에는 주문 없음(지표만 계산). 나머지는 원래 전략 그대로. S 주문 낸 횟수도 센다."""
    def __init__(self, st, start):
        self.st, self.start, self.s_orders = st, start, 0
        self.cycle_len, self.tp_resets_cycle = st.cycle_len, st.tp_resets_cycle

    def plan_orders(self, ctx):
        if ctx.now_ny.date() < self.start:
            return []
        plans = self.st.plan_orders(ctx)
        if ctx.now_ny.hour < 12 and any(p.slot == "S" for p in plans):
            self.s_orders += 1
        return plans


def run(cfg_sc, mult, start, end, bars, fee, cap):
    sc = json.loads(json.dumps(cfg_sc))
    sc["params"]["tp_multiplier"] = mult
    sc["initial_position"] = {"shares": 0, "avg_cost": 0}
    g = Gate(load_strategy("qld", sc), start)
    bs = [b for b in bars if b["d"] <= end]
    r = simulate(bs, g, init_shares=0, fee_rate=D(fee), max_notional=cap)
    rows = [x for x in r["rows"] if x["date"] >= start]
    bh0, bh1 = next(b for b in bs if b["d"] >= start)["c"], bs[-1]["c"]
    return {"mult": mult, "buy_A": r["counts"]["A"], "buy_B": r["counts"]["B"],
            "s_orders": g.s_orders, "tp_fills": r["counts"]["S"],
            "peak_in": r["peak_invested"], "peak_cost": r["peak_cost"], "peak_shares": r["peak_shares"],
            "pnl": r["total_pnl"], "realized": r["realized"],
            "ret": r["return_on_peak_invested"], "xirr": r["xirr"],
            "final_shares": r["final_shares"], "final_avg": r["final_avg"], "final_close": r["final_close"],
            "worst": min(((x["value"] - x["cost"]) / x["cost"] for x in rows if x["cost"] > 0), default=D(0)),
            "first_buy": r["first_buy"], "end": bs[-1]["d"], "bh": bh1 / bh0 - 1}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=str(Path(__file__).resolve().parents[1] / "qld_daily.json"))
    ap.add_argument("--config", default=str(Path.home() / "stock_quant/qt_config_k2.json"))
    ap.add_argument("--fee", default="0.0025")
    ap.add_argument("--cap", default="850")
    a = ap.parse_args()
    bars = adjust_splits(load_bars(a.data))
    sc = json.loads(Path(a.config).expanduser().read_text())["strategies"]["qld"]
    out = {}
    for name, s, e in PERIODS:
        out[name] = [run(sc, m, s, e, bars, a.fee, D(a.cap)) for m in MULTS]
    print(json.dumps(out, default=str, ensure_ascii=False))


if __name__ == "__main__":
    main()
