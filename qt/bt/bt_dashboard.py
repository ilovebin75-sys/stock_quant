"""대시보드용 백테스트 (2025 / 2026 / 2025~2026) — 한 번 계산해서 파일로 저장하고, 대시보드가 그 파일을 읽어 보여 준다.

실행 (서버, 읽기 전용 — 주문 없음, 설정·장부 안 건드림):
  cd ~/stock_quant && PATH=$HOME/.local/bin:$PATH ~/.local/share/uv/tools/kwcli/bin/python -m qt.bt.bt_dashboard
  옵션: --only bin|k2   --no-download (받아 둔 일봉만 사용)   --ids qld_pro,qid_pro (일부 전략만)
        --auto : 설정(또는 전략 코드)이 바뀐 전략만 골라 다시 계산 (cron 용, 바뀐 게 없으면 바로 끝남)
                 롱숏은 쌍 전체, NQ60 은 그룹 전체를 같이 다시 계산. 일봉은 받아 둔 것을 쓰고, 캐시가 없는 새 종목만 받는다.
결과: ~/stock_quant/bt_dashboard_results/bt_dashboard.json   (일봉 캐시: bt_dashboard_results/daily/)

방식
  - 지금 설정(qt_config.json / qt_config_k2.json)의 파라미터로 실제 전략 클래스(plan_orders)를 그대로 불러,
    과거 일봉을 하루씩 넣어 주문 계획 -> 일봉 범위로 체결을 판정한다. 기간마다 보유 0주에서 시작.
  - 하루 순서: 09:35·09:50 계획(시가 기준, 지정가는 그날 고가/저가로 체결 판정) -> 장중 익절(고가가 목표가에 닿으면 목표가 체결)
    -> 15:35 계획(종가 기준, LOC 매수·청산/전환 매도는 종가 체결).
  - 롱숏: 롱·숏 각각 같은 방식으로 돌려 합친다. 신호 = 신호 종목 일봉 EMA (그날 종가를 15:30 현재가로 가정).
    '롱 우선 시작'은 기간 시작일부터 적용. 숏 일봉이 없는 기간(인버스 상장 전)은 숏 매수 없음.
  - NQ60 그룹: 기존 qt.bt.bt_nq60_live 엔진(그룹 하루 2종목 등)을 그대로 사용.
  - 수수료 0.25%(매수·매도), 환율은 전략 설정값(없으면 1400). 현금은 충분하다고 가정(현금 부족으로 못 나가는 주문 없음).
    배당·세금 미반영. 분할/병합은 일봉 갭으로 찾아 과거 가격을 보정.
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time as _time
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path

ROOT = Path.home() / "stock_quant"
sys.path.insert(0, str(ROOT))
from qt.core.common import NY, CENT  # noqa: E402
from qt.core.indicators import compute_trend  # noqa: E402
from qt.core.types import Ctx  # noqa: E402
from qt.strategies import load_strategy  # noqa: E402

D = Decimal
RES = ROOT / "bt_dashboard_results"
CACHE = RES / "daily"
OUT = RES / "bt_dashboard.json"
FEE = D("0.0025")
PERIODS = {"2025": (date(2025, 1, 1), date(2025, 12, 31)), "2026": (date(2026, 1, 1), date(2026, 12, 31)),
           "2025~2026": (date(2025, 1, 1), date(2026, 12, 31))}
CONFIGS = {"bin": ROOT / "qt_config.json", "k2": ROOT / "qt_config_k2.json"}
WINDOW = 320                                    # 지표 계산에 쓰는 이전 봉 수 (200일선 + EMA 수렴 여유)


# ----------------------------------------------------------------------------- 일봉
def _num(v):
    return D(str(v).replace(",", "").strip().lstrip("+-"))


def download(sym, ex, profile, pages=10):
    """일봉 -> 캐시. [12-08] 야후 먼저(분할 반영 가격), 야후가 안 되면 키움(읽기 전용).
    키움 조회 한도(초당 5건, 넘으면 429·연결 끊김 104)를 실행기와 같이 쓰므로 백테스트는 키움을 되도록 부르지 않는다."""
    CACHE.mkdir(parents=True, exist_ok=True)
    fp = CACHE / f"{sym.lower()}_daily.json"
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?range=5y&interval=1d"
    r = subprocess.run(["curl", "-fsSL", "--http1.1", "--max-time", "20", "-A", "Mozilla/5.0", url], capture_output=True)
    if r.returncode == 0:
        try:
            res = json.loads(r.stdout)["chart"]["result"][0]
            q, ts = res["indicators"]["quote"][0], res.get("timestamp") or []
            rows = []
            for i, t in enumerate(ts):
                vals = [q[k][i] for k in ("open", "high", "low", "close")]
                if None in vals or vals[3] <= 0:
                    continue
                rows.append({"dt": datetime.fromtimestamp(t, NY).strftime("%Y%m%d"), "open_pric": f"{vals[0]:.4f}",
                             "high_pric": f"{vals[1]:.4f}", "low_pric": f"{vals[2]:.4f}", "cur_prc": f"{vals[3]:.4f}"})
            if rows:
                fp.write_text(json.dumps({"result_list": rows, "_source": "야후"}))
                return "야후"
        except Exception:
            pass
    _time.sleep(0.5)
    exe = shutil.which("kiwoomcli")
    if exe:
        for exch in [ex] + [x for x in ("NASDAQ", "NYSE", "AMEX") if x != ex]:
            r = subprocess.run([exe, "overseas", "candles", "stock-daily", "--exchange", exch, "--code", sym,
                                "--adjusted", "raw", "--fx-applied", "no", "--pages", str(pages),
                                "--profile", profile, "--format", "json"], capture_output=True, text=True, timeout=180)
            _time.sleep(1.0)
            try:
                p = json.loads(r.stdout)
                if p.get("result_list"):
                    p["_source"] = "키움"
                    fp.write_text(json.dumps(p))
                    return "키움"
            except ValueError:
                pass
    return None


def load_bars(sym):
    """캐시 일봉 -> 분할 보정된 [{d,o,h,l,c}] (오래된 순)."""
    fp = CACHE / f"{sym.lower()}_daily.json"
    if not fp.exists():
        return None, None
    raw = json.loads(fp.read_text())
    bars = {}
    for r in raw.get("result_list", []):
        try:
            d = datetime.strptime(str(r["dt"]).strip(), "%Y%m%d").date()
            o, h, l, c = (_num(r[k]) for k in ("open_pric", "high_pric", "low_pric", "cur_prc"))
        except Exception:
            continue
        if c > 0 and o > 0:
            bars[d] = {"d": d, "o": o, "h": h, "l": l, "c": c}
    out = [bars[k] for k in sorted(bars)]
    splits = []
    for i in range(1, len(out)):                                         # 분할/병합: 시가/전일종가 갭이 0.6 미만 또는 1.6 초과
        r = out[i]["o"] / out[i - 1]["c"]
        if r < D("0.6") or r > D("1.6"):
            m = D(round(float(r))) if r > 1 else D(1) / D(round(1 / float(r)))
            splits.append((out[i]["d"].isoformat(), float(m)))
            for j in range(i):
                for k in ("o", "h", "l", "c"):
                    out[j][k] = out[j][k] * m
    return out, {"source": raw.get("_source", "키움"), "splits": splits, "first": out[0]["d"].isoformat() if out else None,
                 "last": out[-1]["d"].isoformat() if out else None}


def as_rows(bars):
    return [{"dt": b["d"].strftime("%Y%m%d"), "open_pric": str(b["o"]), "high_pric": str(b["h"]), "low_pric": str(b["l"]),
             "cur_prc": str(b["c"])} for b in bars]


def load_vix():
    p = ROOT / "qt/bt/vix_daily.csv"
    out = {}
    try:
        for line in p.read_text().splitlines()[1:]:
            d, v = line.split(",")[:2]
            out[date.fromisoformat(d)] = float(v)
    except Exception:
        pass
    return out


# ----------------------------------------------------------------------------- 지표 캐시 (같은 종목·같은 날은 한 번만 계산)
_TREND = {}
_SIGBASE = {}


def trend_cached(key, rows, i, d):
    """같은 종목·같은 날 지표는 한 번만 계산. 메모리를 아끼려고 종목마다 '마지막 하루'만 들고 있는다."""
    hit = _TREND.get(key)
    if hit and hit[0] == i:
        return hit[1]
    t = compute_trend(rows[max(0, i - WINDOW):i], d, max_stale_days=10)
    _TREND[key] = (i, t)
    return t


def signal_fast(key, rows, j, d, price, fast, slow, bull_since, want_hlc):
    """qt.core.indicators.compute_ema_signal 과 같은 계산을 빠르게: 완결 봉 EMA 는 날짜마다 한 번만, 현재가만 바꿔 끼운다."""
    if price is None or price <= 0:
        return None
    k = (key, j, fast, slow, bull_since)
    base = _SIGBASE.get(k)
    if base is None:
        win = rows[max(0, j - WINDOW):j]
        closes = [_num(r["cur_prc"]) for r in win]
        days = [datetime.strptime(r["dt"], "%Y%m%d").date() for r in win]
        if len(closes) < max(30, slow * 3) or (d - days[-1]).days > 10:
            base = False
        else:
            af, as_ = D(2) / (fast + 1), D(2) / (slow + 1)
            ef = es = closes[0]
            seen = False
            for i2, c in enumerate(closes):
                if i2:
                    ef, es = af * c + (1 - af) * ef, as_ * c + (1 - as_) * es
                if bull_since is not None and days[i2] >= bull_since and ef > es:
                    seen = True
            base = (ef, es, seen, days[-1], len(closes))
        _SIGBASE[k] = base
    if base is False:
        return None
    ef0, es0, seen, last, n = base
    af, as_ = D(2) / (fast + 1), D(2) / (slow + 1)
    ef, es = af * price + (1 - af) * ef0, as_ * price + (1 - as_) * es0
    out = {"ema_fast": ef, "ema_slow": es, "signal_price": price, "last_date": last.isoformat(), "bars": n + 1}
    if bull_since is not None:
        out["bull_seen_since"] = seen or (d >= bull_since and ef > es)
    if want_hlc:
        tt = trend_cached(key, rows, j, d)
        out["hlc"] = None if tt is None else tt.get("hlc")
    return out


# ----------------------------------------------------------------------------- 시뮬레이션 (전략 하나)
def simulate(st, sc, bars, start, end, sig=None, vix=None, long_started_from=None, key=None, sig_key=None, init_shares=0):
    """st: 전략 객체, bars: 이 종목 일봉, sig: (신호 종목 일봉, rows) — 롱숏용. 기간(start~end) 동안 보유 0주에서 시작."""
    p = sc.get("params", {}) or {}
    if hasattr(st, "history_start"):                                    # [12-09] 운용 시작일 대신 기간 시작일부터 (SCHD 회차 계산이 이 날짜부터 셈)
        st.history_start = start.strftime("%Y%m%d")
    fx = D(str(p.get("fx_krw_per_usd", "1400")))
    max_notional = D(str(sc["max_order_notional_usd"])) if sc.get("max_order_notional_usd") else None
    max_total = (D(str(sc["max_total_invested_krw"])) / fx) if sc.get("max_total_invested_krw") else None
    rows_all = as_rows(bars)
    idx = {b["d"]: i for i, b in enumerate(bars)}
    sig_bars, sig_rows = (sig or (None, None))
    sig_idx = {b["d"]: i for i, b in enumerate(sig_bars)} if sig_bars else {}
    if getattr(st, "long_first_from", None) is not None:
        st.long_first_from = start                                       # 롱 우선 시작: 기간 시작일부터
    shares, cost = 0, D(0)
    realized, fees = D(0), D(0)
    hist, series, monthly = [], [], {}
    counts = {"buy": 0, "sell": 0, "tp": 0, "exit": 0, "stop": 0, "psell": 0}
    cycle_len = getattr(st, "cycle_len", None) or 40
    cycle_day, sells_in_cycle, ever_bought = 1, 0, False
    cyc_slots, exit_done = set(), False                                  # [12-11] 현재 사이클에서 체결된 매도 슬롯 / 청산(X) 체결 여부 (실매매 엔진과 같은 규칙)
    in_mkt, peak_cost, first_buy, skipped = 0, D(0), None, 0
    days = [b for b in bars if start <= b["d"] <= end]
    prev_d = None
    if init_shares and days:                                             # 초기 보유: 첫날 시가에 들고 시작 (그 금액도 투입으로 셈)
        shares, cost = int(init_shares), days[0]["o"] * int(init_shares)
        ever_bought = True
    vix_sorted = sorted(vix.items()) if vix else []

    def vix_hist_before(dd):
        import bisect
        k = bisect.bisect_left(vix_sorted, (dd, -1.0))
        return [(x.isoformat(), D(str(v))) for x, v in vix_sorted[max(0, k - 300):k]]
    for b in days:
        d, o, h, l, c = b["d"], b["o"], b["h"], b["l"], b["c"]
        i = idx[d]
        today = d.strftime("%Y%m%d")
        existing, filled = set(), set()
        sold_today = False
        tp_sold_today = False                                            # 청산(X)·부분매도(P1~P3)가 아닌 매도(익절 등)
        sold_slots_today = set()

        def trend_at(price_sig):
            if sig_bars:
                j = sig_idx.get(d)
                if j is None:
                    return None
                return signal_fast(sig_key, sig_rows, j, d, price_sig, st.ema_fast, st.ema_slow,
                                   getattr(st, "long_first_from", None), getattr(st, "wants_signal_hlc", False))
            return trend_cached(key, rows_all, i, d)

        def ctx_at(tm, price, trend):
            avg = (cost / shares).quantize(CENT) if shares else D(0)
            v_now, v_hist = None, None
            if vix:
                v = vix.get(d)
                v_now = {"value": v, "time": datetime.combine(d, tm, tzinfo=NY), "source": "bt"} if v else None
                v_hist = vix_hist_before(d)
            return Ctx(now_ny=datetime.combine(d, tm, tzinfo=NY), session_open=datetime.combine(d, time(9, 30), tzinfo=NY),
                       session_close=datetime.combine(d, time(16, 0), tzinfo=NY), cycle_no=1, cycle_day=cycle_day,
                       shares=shares, avg_cost=avg, ask=price, bid=price, last_price=price,
                       existing_slots_today=set(existing), trend=(dict(trend, today_open=o) if trend else trend), filled_slots_today=set(filled),
                       ever_bought=ever_bought, filled_sells_this_cycle=sells_in_cycle, history_rows=list(hist),
                       cycle_sold_slots=set(cyc_slots) | set(sold_slots_today), exit_done_before_today=exit_done,
                       vix=v_hist, vix_now=v_now, prev_session=prev_d.isoformat() if prev_d else None,
                       long_started=(long_started_from is None or (long_started_from != "never" and d >= long_started_from)))

        def plans_at(tm, price, trend):
            try:
                return st.plan_orders(ctx_at(tm, price, trend))
            except Exception:
                return []                                               # 전략이 막으면(Blocked) 그 시각 주문 없음

        def do_buy(px, q, slot):
            nonlocal shares, cost, fees, ever_bought, first_buy, skipped
            amt = px * q
            if max_notional is not None and amt > max_notional:
                skipped += 1
                return
            if max_total is not None and cost + amt > max_total:
                skipped += 1
                return
            fee = amt * FEE
            shares += q; cost += amt + fee; fees += fee
            counts["buy"] += 1; filled.add(slot)
            first_buy = first_buy or d
            hist.append({"trading_day": today, "slot": slot, "side": "BUY", "qty": q, "filled_qty": q, "state": "FILLED",
                         "fill_price": str(px), "created_utc": f"{d.isoformat()}T20:00:00+00:00"})

        def do_sell(px, q, slot):
            nonlocal shares, cost, realized, fees, sold_today, tp_sold_today
            q = min(q, shares)
            if q <= 0:
                return
            avg = cost / shares
            fee = px * q * FEE
            realized += px * q - fee - avg * q; fees += fee
            shares -= q; cost = avg * shares
            sold_today = True; filled.add(slot); sold_slots_today.add(slot)
            if slot not in ("X", "P1", "P2", "P3"):
                tp_sold_today = True
            counts["sell"] += 1
            if slot == "S":
                counts["tp"] += 1
            elif slot == "X":
                counts["exit"] += 1
            elif slot in ("P1", "P2", "P3"):
                counts["psell"] += 1
            elif slot == "L":
                counts["stop"] += 1
            hist.append({"trading_day": today, "slot": slot, "side": "SELL", "qty": q, "filled_qty": q, "state": "FILLED",
                         "fill_price": str(px), "created_utc": f"{d.isoformat()}T20:00:00+00:00"})

        sig_o = sig_c = None
        if sig_bars and d in sig_idx:
            sb = sig_bars[sig_idx[d]]
            sig_o, sig_c = sb["o"], sb["c"]
        # 장 초반 (시가 기준 계획 -> 그날 범위로 체결)
        for tm in (time(9, 35), time(9, 50)):
            tr = trend_at(sig_o if sig_bars else None) if sig_bars else trend_at(None)
            for pl in plans_at(tm, o, tr):
                if pl.slot in existing or pl.qty <= 0:
                    continue
                existing.add(pl.slot)
                if pl.side == "SELL":
                    if o >= pl.price:
                        do_sell(o, pl.qty, pl.slot)
                    elif h >= pl.price:
                        do_sell(pl.price, pl.qty, pl.slot)
                elif pl.order_type == "LOC":
                    existing.discard(pl.slot)                           # LOC 는 마감 때 다시 계획
                else:
                    if o <= pl.price:
                        do_buy(o, pl.qty, pl.slot)
                    elif l <= pl.price:
                        do_buy(pl.price, pl.qty, pl.slot)
        # 장중 익절: 고가 시점에 매도 계획이 생기면 목표가에 체결
        if shares and "S" not in existing:
            tr = trend_at((sig_bars[sig_idx[d]]["h"] if sig_bars and d in sig_idx else None)) if sig_bars else trend_at(None)
            for pl in plans_at(time(12, 0), h, tr):
                if pl.side == "SELL" and pl.slot == "S" and pl.slot not in existing and h >= pl.price:
                    existing.add("S")
                    do_sell(max(pl.price, o), pl.qty, "S")
        # 마감 (종가 기준)
        tr = trend_at(sig_c) if sig_bars else trend_at(None)
        for pl in plans_at(time(15, 35), c, tr):
            if pl.slot in existing or pl.qty <= 0:
                continue
            existing.add(pl.slot)
            if pl.side == "BUY":
                ever_bought = True
                if c <= pl.price:
                    do_buy(c, pl.qty, pl.slot)
            else:
                if c >= pl.price or pl.order_type in ("MARKET", "LOC"):
                    do_sell(c, pl.qty, pl.slot)
        # 하루 끝
        if shares:
            in_mkt += 1
        peak_cost = max(peak_cost, cost)
        pnl = realized + c * shares - cost
        series.append((d, pnl, cost, c * shares))
        monthly[d.strftime("%Y-%m")] = pnl
        if filled & {"A", "B", "E", "O"} or existing & {"A", "B", "O"}:
            ever_bought = True
        if tp_sold_today:
            sells_in_cycle += 1
        cyc_slots |= sold_slots_today
        if "X" in sold_slots_today:
            exit_done = True
        if not ever_bought:
            cycle_day, sells_in_cycle = 1, 0
            cyc_slots, exit_done = set(), False
        elif sold_today and getattr(st, "tp_resets_cycle", False):
            cycle_day, sells_in_cycle = 1, 0
            cyc_slots, exit_done = set(), False
        else:
            cycle_day = cycle_day % cycle_len + 1
            if cycle_day == 1:
                sells_in_cycle = 0
                cyc_slots, exit_done = set(), False
        prev_d = d
    return {"series": series, "realized": realized, "fees": fees, "counts": counts, "in_market": in_mkt,
            "peak_cost": peak_cost, "first_buy": first_buy, "end_shares": shares, "end_cost": cost,
            "skipped": skipped, "monthly": monthly, "days": len(days)}


def summarize(parts, bh=None):
    """여러 다리(롱·숏)의 결과를 날짜별로 합쳐 지표를 만든다."""
    by = {}
    alld = sorted({d for r in parts for d, *_ in r["series"]})
    for r in parts:                                                      # 다리마다 날짜가 비면 직전 값으로 채운다
        m = {d: (pnl, cost, val) for d, pnl, cost, val in r["series"]}
        last = (D(0), D(0), D(0))
        for d in alld:
            last = m.get(d, last)
            x = by.setdefault(d, [D(0), D(0), D(0)])
            x[0] += last[0]; x[1] += last[1]; x[2] += last[2]
    if not by:
        return None
    days = sorted(by)
    peak_pnl, mdd, peak_cost, worst = D(0), D(0), D(0), None
    for d in days:
        pnl, cost, val = by[d]
        peak_pnl = max(peak_pnl, pnl); mdd = max(mdd, peak_pnl - pnl); peak_cost = max(peak_cost, cost)
        if cost > 0:
            w = (val - cost) / cost
            worst = w if worst is None or w < worst else worst
    pnl = by[days[-1]][0]
    months, prev = [], D(0)
    for m in sorted({d.strftime("%Y-%m") for d in days}):
        last = [d for d in days if d.strftime("%Y-%m") == m][-1]
        months.append({"m": m, "pnl": round(float(by[last][0] - prev), 2)})
        prev = by[last][0]
    c = {k: sum(r["counts"][k] for r in parts) for k in parts[0]["counts"]}
    fb = [r["first_buy"] for r in parts if r["first_buy"]]
    return {"start": days[0].isoformat(), "end": days[-1].isoformat(), "pnl": round(float(pnl), 2),
            "realized": round(float(sum(r["realized"] for r in parts)), 2),
            "unrealized": round(float(by[days[-1]][2] - by[days[-1]][1]), 2),
            "peak_cost": round(float(peak_cost), 2), "ret_pct": round(float(pnl / peak_cost * 100), 2) if peak_cost else None,
            "mdd": round(float(mdd), 2), "worst_unreal_pct": round(float(worst * 100), 2) if worst is not None else None,
            "fees": round(float(sum(r["fees"] for r in parts)), 2), "counts": c,
            "in_market_days": max(r["in_market"] for r in parts), "trading_days": len(days),
            "first_buy": min(fb).isoformat() if fb else None,
            "end_holding": [{"shares": r["end_shares"], "cost": round(float(r["end_cost"]), 2)} for r in parts],
            "skipped_by_cap": sum(r["skipped"] for r in parts), "monthly": months, "bh_pct": bh}


def bh_pct(bars, start, end):
    xs = [b for b in bars if start <= b["d"] <= end]
    return round(float((xs[-1]["c"] / xs[0]["c"] - 1) * 100), 2) if len(xs) > 1 else None


# ----------------------------------------------------------------------------- 실행
def _quiet_now():
    n = datetime.now(NY)
    m = n.hour * 60 + n.minute
    return n.weekday() < 5 and (9 * 60 + 20 <= m < 9 * 60 + 55 or 15 * 60 + 20 <= m < 16 * 60 + 5)


def fingerprint(sc, st):
    """전략 설정(초기 보유·켜짐 제외) + 전략 코드 + 이 백테스트 코드의 해시. 하나라도 바뀌면 다시 계산 대상."""
    d = {k: v for k, v in sc.items() if k not in ("initial_position", "enabled")}
    h = hashlib.sha1(json.dumps(d, sort_keys=True, default=str).encode())
    files = {Path(__file__).resolve()}
    for cls in type(st).__mro__:
        f = getattr(sys.modules.get(cls.__module__), "__file__", None)
        if f and str(ROOT / "qt") in str(Path(f).resolve()):
            files.add(Path(f).resolve())
    for f in sorted(files):
        try:
            h.update(f.read_bytes())
        except OSError:
            pass
    return h.hexdigest()[:16]


def _is_nq60(sc, sid):
    return str(sc.get("module", sid)).endswith("nq60")


def auto_targets(prev):
    """계정별로 다시 계산할 전략 id 집합. 바뀐 게 없으면 빈 dict."""
    out = {}
    for acct, path in CONFIGS.items():
        if not path.exists():
            continue
        S = json.loads(path.read_text())["strategies"]
        pres = prev.get("accounts", {}).get(acct, {})
        pfps = ((prev.get("groups", {}).get(acct, {}) or {}).get("nq60") or {}).get("fps", {})
        objs, changed = {}, set()
        for sid, sc in S.items():
            try:
                st = objs[sid] = load_strategy(sid, {**sc, "initial_position": {"shares": 0, "avg_cost": "0"}})
            except Exception:
                continue
            fp = fingerprint(sc, st)
            if _is_nq60(sc, sid):
                if pfps.get(sid) != fp:
                    changed.add(sid)
            else:
                old = pres.get(sid) or {}
                # 일봉 없음 오류는 6시간마다 한 번만 다시 시도 (상장 전 기간 '-' 는 오류로 보지 않음)
                bad = "error" in old and _time.time() - float(old.get("at") or 0) > 6 * 3600
                if old.get("fp") != fp or bad:
                    changed.add(sid)
        if not changed:
            continue
        sig = {}                                                       # 롱숏 쌍은 같이
        for sid, st in objs.items():
            if getattr(st, "signal_symbol", None) and hasattr(st, "long_side"):
                sig.setdefault(st.signal_symbol, set()).add(sid)
        for g in sig.values():
            if g & changed:
                changed |= g
        nq = {sid for sid in objs if _is_nq60(S[sid], sid)}             # NQ60 은 그룹 전체
        if nq & changed:
            changed |= nq
        out[acct] = changed
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", choices=["bin", "k2"])
    ap.add_argument("--ids", default="")
    ap.add_argument("--no-download", action="store_true")
    ap.add_argument("--auto", action="store_true", help="설정·코드가 바뀐 전략만 다시 계산 (cron 용)")
    ap.add_argument("--force", action="store_true", help="자동매매 주문 시간대에도 키움 일봉을 받는다 (기본: 거부)")
    a = ap.parse_args(argv)
    n = datetime.now(NY)
    m = n.hour * 60 + n.minute
    if n.weekday() < 5 and (9 * 60 + 20 <= m < 9 * 60 + 55 or 15 * 60 + 20 <= m < 16 * 60 + 5) and not (a.no_download or a.force):
        sys.exit("지금은 자동매매 주문 시간대(뉴욕 09:20~09:55, 15:20~16:05)라 키움 일봉을 받지 않습니다. 이 시간이 지나서 다시 실행하세요.")
    t0 = _time.time()
    RES.mkdir(exist_ok=True)
    prev = json.loads(OUT.read_text()) if OUT.exists() else {}
    auto = None
    if a.auto:
        auto = auto_targets(prev)
        if not auto:
            return                                                      # 바뀐 것 없음 (cron 로그를 깨끗하게)
        print(f"[auto {datetime.now().astimezone():%m-%d %H:%M}] 다시 계산: " + ", ".join(f"{k} {sorted(v)}" for k, v in auto.items()), flush=True)
    out = {"generated_kst": datetime.now().astimezone().strftime("%Y-%m-%d %H:%M"), "periods": list(PERIODS),
           "assumptions": ["지금 설정값 그대로, 기간마다 보유 0주에서 시작", "일봉으로 체결 판정 (지정가는 고가/저가, LOC는 종가)",
                           "수수료 0.25%, 현금은 충분하다고 가정, 배당·세금 미반영", "롱 우선 시작은 기간 시작일부터 적용"],
           "accounts": prev.get("accounts", {}), "data": prev.get("data", {}),
           "pairs": prev.get("pairs", {}), "groups": prev.get("groups", {})}   # 일부만 다시 계산해도 나머지 결과는 유지
    only_ids = {x for x in a.ids.split(",") if x}
    vix = load_vix()
    for acct, path in CONFIGS.items():
        if a.only and acct != a.only or not path.exists():
            continue
        if auto is not None and acct not in auto:
            continue
        ids = auto[acct] if auto is not None else only_ids
        cfg = json.loads(path.read_text())
        prof = cfg.get("global", {}).get("profile", "quant_bin")
        S = cfg["strategies"]
        res = out["accounts"].setdefault(acct, {})
        objs = {}
        for sid, sc in S.items():
            if ids and sid not in ids:
                continue
            try:
                objs[sid] = load_strategy(sid, {**sc, "initial_position": {"shares": 0, "avg_cost": "0"}})
            except Exception as exc:
                res[sid] = {"error": f"전략 불러오기 실패: {exc}"}
        # 필요한 종목 일봉
        need = {}
        for sid, st in objs.items():
            if str(S[sid].get("module", sid)).endswith("nq60"):
                continue
            need[str(S[sid]["symbol"]).upper()] = S[sid].get("exchange", "NASDAQ")
            if getattr(st, "signal_symbol", None):
                need[st.signal_symbol] = getattr(st, "signal_exchange", "NASDAQ")
        if any(str(S[s].get("module", s)).endswith("nq60") for s in objs):
            from qt.bt import bt_nq60_live
            for sym in bt_nq60_live.RANK:
                need.setdefault(sym, "NASDAQ")
        for sym, ex in sorted(need.items()):
            fp = CACHE / f"{sym.lower()}_daily.json"
            fresh = fp.exists() and _time.time() - fp.stat().st_mtime < 18 * 3600
            if auto is not None:                                         # 자동: 캐시가 없는 새 종목만, 주문 시간대 아닐 때
                if not fp.exists() and not _quiet_now():
                    src = download(sym, ex, prof)
                    print(f"  일봉 {sym:6} {src or '실패'}", flush=True)
            elif not a.no_download and not fresh:
                src = download(sym, ex, prof)
                print(f"  일봉 {sym:6} {src or '실패'}", flush=True)
        bars_c = {}

        def bars_of(sym):
            if sym not in bars_c:
                bars_c[sym] = load_bars(sym)
                if bars_c[sym][1]:
                    out["data"][sym] = bars_c[sym][1]
            return bars_c[sym][0]
        # 전략별
        for sid, st in objs.items():
            sc = S[sid]
            if str(sc.get("module", sid)).endswith("nq60"):
                continue
            _SIGBASE.clear(); _TREND.clear()
            sym = str(sc["symbol"]).upper()
            bars = bars_of(sym)
            if not bars:
                res[sid] = {"error": f"{sym} 일봉 없음", "fp": fingerprint(sc, st), "at": _time.time()}
                continue
            sig = None
            if getattr(st, "signal_symbol", None):
                sb = bars_of(st.signal_symbol)
                if not sb:
                    res[sid] = {"error": f"신호 종목 {st.signal_symbol} 일봉 없음", "fp": fingerprint(sc, st), "at": _time.time()}
                    continue
                sig = (sb, as_rows(sb))
            r = {"symbol": sym, "enabled": bool(sc.get("enabled")), "periods": {}, "fp": fingerprint(sc, st)}
            for lab, (s0, e0) in PERIODS.items():
                lsf = None
                wait = sc.get("wait_for_long")
                if wait and wait in res and res[wait].get("periods", {}).get(lab, {}).get("first_buy"):
                    lsf = date.fromisoformat(res[wait]["periods"][lab]["first_buy"])
                elif wait:
                    lsf = "never"
                try:
                    one = simulate(st, sc, bars, s0, e0, sig=sig, vix=vix if hasattr(st, "wants_vix") else None,
                                   long_started_from=lsf, key=sym, sig_key=getattr(st, "signal_symbol", None))
                    sm = summarize([one], bh_pct(sig[0] if sig else bars, s0, e0))
                    r["periods"][lab] = sm or {"error": "기간 안 일봉 없음"}
                    if sm:
                        r["periods"][lab]["_raw"] = one
                except Exception as exc:
                    r["periods"][lab] = {"error": f"{type(exc).__name__}: {exc}"}
            res[sid] = r
            print(f"  {acct} {sid:16} " + " | ".join(f"{k} {v.get('pnl', '-')}" for k, v in r["periods"].items()), flush=True)
        # 롱숏 쌍 합계
        pairs = out.setdefault("pairs", {}).setdefault(acct, {})
        groups = {}
        for sid, st in objs.items():
            if getattr(st, "signal_symbol", None) and hasattr(st, "long_side") and sid in res and "periods" in res[sid]:
                groups.setdefault(st.signal_symbol, {})["long" if st.long_side else "short"] = sid
        for sigsym, g in groups.items():
            lid, shid = g.get("long"), g.get("short")
            pr = {"long": lid, "short": shid, "periods": {}}
            for lab in PERIODS:
                legs = [res[x]["periods"][lab].get("_raw") for x in (lid, shid) if x and res[x]["periods"].get(lab, {}).get("_raw")]
                if legs:
                    s0, e0 = PERIODS[lab]
                    pr["periods"][lab] = summarize(legs, bh_pct(bars_of(sigsym), s0, e0))
            pairs[f"{lid}:{shid}"] = pr
        # NQ60 그룹
        if any(str(S[s].get("module", s)).endswith("nq60") for s in objs):
            from qt.bt import bt_nq60, bt_nq60_live
            bt_nq60.ROOT = CACHE
            gr = {"periods": {}, "fps": {s: fingerprint(S[s], objs[s]) for s in objs if _is_nq60(S[s], s)}}
            for lab, (s0, e0) in PERIODS.items():
                try:
                    r = bt_nq60_live.run(s0, e0, 2)
                    gr["periods"][lab] = {"pnl": round(r["pnl"], 2), "peak_cost": round(r["peak"], 2),
                                          "ret_pct": round(r["ret"] * 100, 2), "mdd": round(r["mdd"], 2),
                                          "win_pct": round(r["win"] * 100, 1), "trades": r["trades"], "entries": r["entries"],
                                          "adds": r["adds"], "stops": r["stops"], "skipped_cap": r["skipped_cap"],
                                          "end": str(r["end"]), "missing": r["missing"]}
                except Exception as exc:
                    gr["periods"][lab] = {"error": f"{type(exc).__name__}: {exc}"}
            out.setdefault("groups", {}).setdefault(acct, {})["nq60"] = gr
            print(f"  {acct} NQ60 그룹 " + " | ".join(f"{k} {v.get('pnl', '-')}" for k, v in gr["periods"].items()), flush=True)
        for r in res.values():                                           # 내부용 원자료는 저장하지 않음
            for v in (r.get("periods") or {}).values():
                v.pop("_raw", None)
    tmp = OUT.with_suffix(".tmp")
    tmp.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str))
    os.replace(tmp, OUT)
    print(f"저장: {OUT}  ({_time.time() - t0:.0f}초)")


if __name__ == "__main__":
    main()
