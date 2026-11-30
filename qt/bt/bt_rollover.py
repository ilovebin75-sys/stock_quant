"""사이클 만료 후 재시작 조건(rollover_gate)까지 반영한 백테스트. qt.backtest.simulate 를 복사해 대기 로직만 더한다(원본은 그대로).
  대기: 사이클 만료 다음 날(1회차)에 전략의 _rollover_wait=True 로 두고, A 가 체결되는 날까지 1회차에 머문다.
사용: python -m qt.bt.bt_rollover --strategy qld"""
import argparse, inspect, json
from datetime import date
from decimal import Decimal as D
from pathlib import Path

import qt.backtest as B
from qt.strategies import load_strategy
from qt.bt.bt_qld_tp_sweep import Gate
from qt.bt.bt_tp_sweep import adjust_splits, PERIODS

src = inspect.getsource(B.simulate)
for old, new in [
    ("max_notional=None, max_total_cost=None):", "max_notional=None, max_total_cost=None, rollover=False):"),
    ("    st = strategy or default_strategy()\n", "    st = strategy or default_strategy()\n    wait = False\n    inner = getattr(st, 'st', st)\n"),
    ("        # 장 초반: S, B", "        inner._rollover_wait = wait\n        a_before = counts['A']\n        # 장 초반: S, B"),
    ("            cycle_day = cycle_day % cycle_len + 1                       # 익절해도 초기화 없음, 사이클 길이 다음날 = 새 1회차\n",
     "            if rollover and wait:\n"
     "                if counts['A'] > a_before:\n"
     "                    wait, cycle_day = False, 2                          # 조건 충족으로 A 체결 -> 내일 2회차\n"
     "            else:\n"
     "                cycle_day = cycle_day % cycle_len + 1\n"
     "                if rollover and cycle_day == 1:\n"
     "                    wait = True                                         # 만료 다음 날: 추세/조건 확인 대기\n"
     "                    sells_in_cycle = 0\n"
     "                    cycle_day = -1 if strict else 1\n"),
    ("            if cycle_day == 1:\n                sells_in_cycle = 0", "            if cycle_day == -1:\n                cycle_day = 1\n            elif cycle_day == 1 and not (strict and wait):\n                sells_in_cycle = 0"),
    ("rollover=False):", "rollover=False, strict=False):"),
]:
    assert src.count(old) == 1, old
    src = src.replace(old, new)
ns = dict(vars(B))
exec(compile(src, "simulate_rollover", "exec"), ns)
simulate_rollover = ns["simulate"]


class WGate(Gate):
    def __init__(self, st, start):
        super().__init__(st, start); self.wait_days = 0

    def plan_orders(self, ctx):
        if ctx.now_ny.date() >= self.start and ctx.now_ny.hour >= 12 and getattr(self.st, "_rollover_wait", False):
            self.wait_days += 1
        return super().plan_orders(ctx)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--strategy", default="qld")
    ap.add_argument("--config", default=str(Path.home() / "stock_quant/qt_config_k2.json"))
    ap.add_argument("--fee", default="0.0025")
    a = ap.parse_args()
    cfg = json.loads(Path(a.config).expanduser().read_text())["strategies"][a.strategy]
    bars, _ = adjust_splits(B.load_bars(Path(B.__file__).resolve().parent / f"{a.strategy}_daily.json"))
    cap = D(str(cfg["max_order_notional_usd"])) if cfg.get("max_order_notional_usd") else None
    fx = D(str(cfg["params"].get("fx_krw_per_usd", "1400")))
    tot = D(str(cfg["max_total_invested_krw"])) / fx if cfg.get("max_total_invested_krw") else None
    out = {}
    for name, s, e in PERIODS:
        for label, roll, strict in (("old", False, False), ("new", True, False), ("strict", True, True)):
            sc = json.loads(json.dumps(cfg)); sc["initial_position"] = {"shares": 0, "avg_cost": 0}
            g = WGate(load_strategy(a.strategy, sc), s)
            bs = [b for b in bars if b["d"] <= e]
            r = simulate_rollover(bs, g, init_shares=0, fee_rate=D(a.fee), max_notional=cap, max_total_cost=tot, rollover=roll, strict=strict)
            rows = [x for x in r["rows"] if x["date"] >= s]
            out.setdefault(name, {})[label] = {
                "A": r["counts"]["A"], "B": r["counts"]["B"], "s_orders": g.s_orders, "tp": r["counts"]["S"],
                "wait_days": g.wait_days, "peak_in": r["peak_invested"], "pnl": r["total_pnl"], "realized": r["realized"],
                "ret": r["return_on_peak_invested"], "final_shares": r["final_shares"],
                "worst": min(((x["value"] - x["cost"]) / x["cost"] for x in rows if x["cost"] > 0), default=D(0)),
                "first_buy": r["first_buy"]}
    print(json.dumps(out, default=str, ensure_ascii=False))


if __name__ == "__main__":
    main()
