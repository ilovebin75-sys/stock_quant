"""[k2 2026-12-06] NVDA 롱숏전략 백테스트: 현재 규칙 vs 새 매수 조건 + 익절 1.15 (주문 없음).
공통: 신호 = NVDA 완결 일봉 + 오늘 현재가(종가 근사)로 계산한 EMA10/EMA20 (엔진 compute_ema_signal 과 같음), 전환 = EMA10>EMA20 이 바뀌면 반대쪽 보유 전량 매도(종가 근사),
      매수 = 장 마감 30분 전 LOC @ 매도호가x1.10 -> 종가 체결 근사, 수수료 0.25%.
      롱 수량 = 35만원 안 최대 NVDA 주수, 숏(NVDD) 수량 = NVDA 1주 가격 안 최대 NVDD 주수 (k2 nvda_pro/nvdd_pro 설정과 같음).
현재  : 상승(EMA10>EMA20)이면 매일 NVDA 매수, 하락/중립이면 매일 NVDD 매수, 익절 없음(tp_enabled=false).
새 규칙: 롱은 현재가 > EMA10 > EMA20 일 때만, 숏은 현재가 < EMA10 <= EMA20 일 때만 매수 (현재가 = 그날 종가로 근사).
익절  : 평단 x1.15 에 그 종목 보유 전량 매도 (장중 고가가 닿으면 체결, 시가가 더 높으면 시가). 익절한 날은 그 종목 매수 없음.
사용: python3 -m qt.bt.bt_nvda_ls_filter   (먼저 python3 qt/bt/dl_daily.py NVDA NASDAQ NVDD NASDAQ)"""
from qt.bt.bt_pro_real import adjust
from qt.bt.bt_pro_pause_approx import load_kiwoom

FEE, FX, BUDGET = 0.0025, 1400.0, 350000.0
SAME_DAY_EMA = True
EF, ES = 10, 20          # EMA 빠름/느림 (PLTR 은 12/30)   # [2026-12-06] 엔진 compute_ema_signal 과 같게: 오늘 현재가를 EMA 에 포함


def ema_prev(closes, n):
    """closes[i] 까지의 EMA 리스트."""
    a, out, e = 2 / (n + 1), [], None
    for x in closes:
        e = x if e is None else a * x + (1 - a) * e
        out.append(e)
    return out


def run(L, S, start, end, filt, tp):
    s_by = {d: (o, h, l, c) for d, o, h, l, c in S}
    lc = [r[4] for r in L]
    e10, e20 = ema_prev(lc, EF), ema_prev(lc, ES)
    pos = {"L": [0, 0.0], "S": [0, 0.0]}            # 수량, 원가
    real, peak, worst, rows = 0.0, 0.0, 0.0, []
    cnt = {"L_buy": 0, "S_buy": 0, "flip": 0, "L_tp": 0, "S_tp": 0, "skip": 0}
    for i in range(ES + 1, len(L)):
        d, o, h, l, c = L[i]
        if d < start or d > end or d not in s_by:
            continue
        so, sh_, sl, sc = s_by[d]
        f, s = (e10[i], e20[i]) if SAME_DAY_EMA else (e10[i - 1], e20[i - 1])   # 실매매: 완결 봉 + 현재가(오늘 종가 근사)로 계산
        bull = f > s
        bars = {"L": (o, h, l, c), "S": (so, sh_, sl, sc)}
        done = set()
        if tp:                                         # 익절 (장중)
            for k in ("L", "S"):
                q, cost = pos[k]
                if q >= 1:
                    tgt = cost / q * tp
                    bo, bh = bars[k][0], bars[k][1]
                    if bh >= tgt:
                        px = max(tgt, bo)
                        real += px * q * (1 - FEE) - cost; pos[k] = [0, 0.0]; done.add(k); cnt[k + "_tp"] += 1
        sell_k = "S" if bull else "L"                  # 전환: 반대쪽 전량 매도 (마감 30분 전 -> 종가 근사)
        q, cost = pos[sell_k]
        if q >= 1:
            real += bars[sell_k][3] * q * (1 - FEE) - cost; pos[sell_k] = [0, 0.0]; cnt["flip"] += 1
        buy_k = "L" if bull else "S"
        ok = True
        if filt:
            ok = (c > f > s) if bull else (c < f <= s)
        if buy_k in done:
            ok = False
        if ok and c * FX <= BUDGET:                    # NVDA 1주 > 35만원이면 정지 (nvdd_pro pause_budget 과 같음)
            px = bars[buy_k][3]
            q = int(BUDGET // (c * 1.10 * FX)) if buy_k == "L" else int(c // (sc * 1.10))
            if q >= 1:
                pos[buy_k][0] += q; pos[buy_k][1] += px * q * (1 + FEE); cnt[buy_k + "_buy"] += 1
        elif not ok:
            cnt["skip"] += 1
        inv = pos["L"][1] + pos["S"][1]
        val = pos["L"][0] * c + pos["S"][0] * sc
        peak = max(peak, inv)
        if inv:
            worst = min(worst, (val - inv) / inv)
        rows.append(real + val - inv)
    pnl = rows[-1] if rows else 0.0
    pk, mdd = float("-inf"), 0.0
    for p in rows:
        pk = max(pk, p); mdd = max(mdd, pk - p)
    return dict(pnl=pnl, peak=peak, ret=pnl / peak if peak else 0.0, mdd=mdd, worst=worst, real=real, cnt=cnt,
                end_L=pos["L"][0], end_S=pos["S"][0])


VARIANTS = (("현재(필터X, 익절X)", False, None), ("현재+익절1.15", False, 1.15),
            ("새 조건(필터만)", True, None), ("새 조건+익절1.15 (요청안)", True, 1.15))

if __name__ == "__main__":
    L, k1 = adjust(load_kiwoom("NVDA")); S, k2 = adjust(load_kiwoom("NVDD"))
    print("분할 보정", k1, k2, "| NVDA", L[0][0], "~", L[-1][0], "| NVDD", S[0][0], "~", S[-1][0])
    for lab, a, b in (("2025", "20250101", "20251231"), ("2026", "20260101", "20261231"), ("25+26", "20250101", "20261231")):
        print("==", lab)
        for name, filt, tp in VARIANTS:
            r = run(L, S, a, b, filt, tp)
            print(f"{name:24s} 손익 {r['pnl']*FX:12,.0f}원 최대투입 {r['peak']*FX:12,.0f}원 수익률 {r['ret']*100:6.1f}% "
                  f"MDD {r['mdd']*FX:11,.0f}원 최악평가 {r['worst']*100:6.1f}% {r['cnt']} 끝보유 NVDA{r['end_L']} NVDD{r['end_S']}")
