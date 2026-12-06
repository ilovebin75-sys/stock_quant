"""익절 배수(tp_multiplier)만 바꿔 비교하는 백테스트 (읽기 전용 — 주문 없음, 설정 안 바꿈).

기본: bin 의 spcx_qld 설정 그대로에서 tp_multiplier 만 1.15 / 1.20 / 1.25 / 1.30 으로 바꿔
  같은 기간 · 같은 초기 보유(기본 0주) · 같은 1회 매수 금액(bin: A·B 각각 $250 안)으로 비교한다.
  기간: 전체(일봉 처음~끝) + 앞 절반 + 뒤 절반 (거래일 수로 반씩, 각 기간은 따로 0주에서 시작).

실행 (서버, ~/stock_quant 에서):
  ~/.local/share/uv/tools/kwcli/bin/python -m qt.bt.bt_tp_compare
  옵션: --acct k2 (k2 설정 기준)  --id spcx_qld  --tps 1.15,1.20,1.25,1.30  --init-shares 140
        --budget-usd 250 (1회 매수 금액을 직접 지정: max_buy_usd 로 통일)  --start 20260701 --end 20261204
일봉: bt_dashboard 캐시(bt_dashboard_results/daily/). 없으면 키움에서 받는다(주문 시간대에는 거부).
결과: 화면 표 + bt_dashboard_results/tp_compare_<acct>_<id>.json
체결·수수료 가정은 qt.bt.bt_dashboard 와 같다 (일봉 체결 판정, 수수료 0.25%, 현금 충분, 0주 시작).
"""
import argparse
import json
import sys
from datetime import date, datetime
from pathlib import Path

ROOT = Path.home() / "stock_quant"
sys.path.insert(0, str(ROOT))
from qt.bt.bt_dashboard import CACHE, CONFIGS, RES, NY, download, load_bars, simulate, summarize, bh_pct  # noqa: E402
from qt.strategies import load_strategy  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--acct", default="bin", choices=list(CONFIGS))
    ap.add_argument("--id", default="spcx_qld")
    ap.add_argument("--tps", default="1.15,1.20,1.25,1.30")
    ap.add_argument("--init-shares", type=int, default=0)
    ap.add_argument("--budget-usd", default=None, help="1회 매수 금액(A·B 각각, $). 주면 max_buy_usd 로 통일하고 order_budget_krw 는 뺀다")
    ap.add_argument("--start", default=None)
    ap.add_argument("--end", default=None)
    a = ap.parse_args(argv)
    cfg = json.loads(CONFIGS[a.acct].read_text())
    sc0 = cfg["strategies"][a.id]
    sym = str(sc0["symbol"]).upper()
    if not (CACHE / f"{sym.lower()}_daily.json").exists():
        n = datetime.now(NY); m = n.hour * 60 + n.minute
        if n.weekday() < 5 and (9 * 60 + 20 <= m < 9 * 60 + 55 or 15 * 60 + 20 <= m < 16 * 60 + 5):
            sys.exit("일봉 캐시가 없고 지금은 주문 시간대라 키움에서 받지 않습니다. 나중에 다시 실행하세요.")
        download(sym, sc0.get("exchange", "NASDAQ"), cfg.get("global", {}).get("profile", "quant_bin"))
    bars, info = load_bars(sym)
    if not bars:
        sys.exit(f"{sym} 일봉 없음")
    d0 = datetime.strptime(a.start, "%Y%m%d").date() if a.start else bars[0]["d"]
    d1 = datetime.strptime(a.end, "%Y%m%d").date() if a.end else bars[-1]["d"]
    days = [b["d"] for b in bars if d0 <= b["d"] <= d1]
    mid = len(days) // 2
    periods = {"전체": (days[0], days[-1]), "앞 절반": (days[0], days[mid - 1]), "뒤 절반": (days[mid], days[-1])}
    tps = [x.strip() for x in a.tps.split(",") if x.strip()]
    out = {"acct": a.acct, "id": a.id, "symbol": sym, "init_shares": a.init_shares, "data": info,
           "generated_kst": datetime.now().astimezone().strftime("%Y-%m-%d %H:%M"), "results": {}}
    print(f"[{a.acct} {a.id}] {sym} 일봉 {info['first']}~{info['last']} ({info['source']})  초기 보유 {a.init_shares}주")
    p0 = dict(sc0.get("params", {}))
    if a.budget_usd:
        p0["max_buy_usd"] = str(a.budget_usd); p0.pop("order_budget_krw", None)
    amt = (f"A·B 각각 ${p0['max_buy_usd']} 안" if p0.get("max_buy_usd") else
           f"A·B 각각 ₩{int(float(p0['order_budget_krw'])):,} 안" if p0.get("order_budget_krw") else
           f"A {p0.get('a_qty', 5)}주 · B {p0.get('b_qty', p0.get('a_qty', 5))}주")
    print(f"1회 매수 금액 {amt} · 1건 한도 ${sc0.get('max_order_notional_usd', '-')} · 사이클 {sc0.get('cycle_len', '기본')}회")
    for lab, (s0, e0) in periods.items():
        print(f"\n== {lab}: {s0} ~ {e0} ({sum(1 for d in days if s0 <= d <= e0)}거래일)  같은 기간 그냥 보유 {bh_pct(bars, s0, e0)}%")
        print(f"{'익절배수':>8} {'총손익$':>10} {'수익률%':>8} {'최대투입$':>10} {'실현$':>9} {'평가$':>9} {'MDD$':>8} "
              f"{'매수':>5} {'익절':>4} {'청산':>4} {'기간말보유':>9}")
        for tp in tps:
            p = dict(p0); p["tp_multiplier"] = tp
            sc = {**sc0, "params": p, "initial_position": {"shares": 0, "avg_cost": "0"}}
            st = load_strategy(a.id, sc)
            r = summarize([simulate(st, sc, bars, s0, e0, key=f"{sym}:{tp}", init_shares=a.init_shares)], bh_pct(bars, s0, e0))
            out["results"].setdefault(lab, {})[tp] = r
            c = r["counts"]
            print(f"{tp:>8} {r['pnl']:>10,.0f} {r['ret_pct'] if r['ret_pct'] is not None else 0:>8.1f} {r['peak_cost']:>10,.0f} "
                  f"{r['realized']:>9,.0f} {r['unrealized']:>9,.0f} {r['mdd']:>8,.0f} {c['buy']:>5} {c['tp']:>4} {c['exit']:>4} "
                  f"{r['end_holding'][0]['shares']:>8}주")
    fp = RES / f"tp_compare_{a.acct}_{a.id}.json"
    fp.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str))
    print(f"\n저장: {fp}")
    print("가정: 일봉으로 체결 판정(지정가는 고가/저가, LOC는 종가) · 수수료 0.25% · 현금 충분 · 각 기간은 따로 시작 · 배당·세금 미반영")


if __name__ == "__main__":
    main()
