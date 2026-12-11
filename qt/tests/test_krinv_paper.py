"""KR 인버스 모의 테스트: 신호·체결 계산과 대시보드 저널 요약 (주문 없음)."""
import json
from datetime import date, datetime, timedelta

from qt.krinv import paper
from qt import dashboard

KST = paper.KST
P = {"r15_threshold_pct": -0.4, "window_start_kst": "09:00", "window_end_kst": "14:30", "require_plus_open": True,
     "take1_pct": 5.0, "take1_ratio": 0.5, "take2_pct": 10.0, "stop_pct": -2.0, "fee_pct_each_side": 0.015}
D = date(2026, 12, 4)


def t(h, m):
    return datetime(2026, 12, 4, h, m, tzinfo=KST)


def qqq_drop():
    q = {t(8, 30) + timedelta(minutes=i): 500.0 for i in range(120)}   # 08:30~10:29 평평
    q[t(10, 0)] = 497.5                                                  # 15분 전 500 → −0.5%
    return q


def bars(path):
    return [(t(10, 1) + timedelta(minutes=i), px, hi, lo, px) for i, (px, hi, lo) in enumerate(path)]


def test_signal_and_takes():
    st, sv = paper.find_signal(paper.r15_series(qqq_drop()), D, P)
    assert st == t(10, 0) and round(sv, 2) == -0.5
    sim = paper.simulate(bars([(100, 100, 100), (104, 105, 103), (109, 110, 108)]), st, 109, P)
    assert sim["entry_px"] == 100 and [l["why"] for l in sim["legs"]] == ["익절1", "익절2"]
    assert sim["ret_pct"] == round(0.5 * 5 + 0.5 * 10 - 0.03, 2)


def test_stop_minus2_first():
    sim = paper.simulate(bars([(100, 100, 100), (99, 106, 98)]), t(10, 0), 99, P)   # 같은 봉 손절·익절 → 손절
    assert sim["stop_px"] == 98 and sim["legs"][0]["why"] == "손절" and sim["ret_pct"] == round(-2 - 0.03, 2)


def test_minus_open_no_trade():
    rec = paper.evaluate(D, 100, 99.5, qqq_drop(), bars([(100, 100, 100)]), 100, P)
    assert rec["signal"] is False and "플러스" in rec["note"]


def test_dashboard_paper_summary(tmp_path):
    j = tmp_path / "paper.jsonl"
    j.write_text("\n".join(json.dumps(r) for r in [
        {"date": "2026-12-14", "signal": True, "ret_pct": 5.0},
        {"date": "2026-12-15", "signal": False, "note": "x"},
        {"date": "2026-12-16", "signal": True, "ret_pct": -2.0}]) + "\n", encoding="utf-8")
    r = dashboard.kr_inverse_paper({"paper": {"journal": str(j), "start": "2026-12-14"}})
    assert r["days"] == 3 and r["trades"] == 2 and r["win_pct"] == 50
    assert r["compound_pct"] == round((1.05 * 0.98 - 1) * 100, 2) and r["rows"][0]["date"] == "2026-12-16"
    assert dashboard.kr_inverse_paper({"paper": {"journal": str(tmp_path / "none.jsonl")}})["rows"] == []


def test_config_stop_is_minus2():
    cfg = json.loads(dashboard.KRINV_FILE.read_text(encoding="utf-8"))
    assert cfg["params"]["stop_pct"] == -2.0
    assert any("−2%" in r[1] for r in cfg["rules"] if r[0] == "손절")
