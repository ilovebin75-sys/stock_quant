"""[k2 2026-11-29] NQ60 후보 찾기 (읽기 전용, 주문 없음). 장 시작 전에 하루 한 번 돈다 (LaunchAgent com.qt.k2.nq60scan).
1) 나스닥100 시가총액 순위를 매일 새로 받는다 (Nasdaq 공개 API -> 실패하면 stockanalysis.com -> 실패하면 마지막으로 받은 목록).
2) 상위 60개(GOOG 는 GOOGL 과 같은 회사라 제외)에서 그날 k2 의 다른 켜진 전략이 쓰는 종목(TSLA·PLTR·SPCX·QLD 등)을 뺀다 = 오늘 대상.
3) 대상인데 설정에 없는 종목은 qt_config_k2.json 에 nq60_<종목> 을 자동으로 추가한다 (기존 nq60 설정을 본떠, 모의 실행 여부도 그대로).
   빠진 종목의 설정은 지우지 않는다 (보유 중이면 손절·청산을 계속하고, 무보유면 러너가 건너뜀).
3-1) 키움 잔고를 한 번 조회해, NQ60 장부에는 없는데 계좌에 있는 종목(손으로 산 종목, 끈 전략이 남긴 종목)은 그날 대상에서 뺀다.
   보유분을 다 정리하면 다음 날부터 대상이 된다. 잔고 조회가 실패하면 그날은 신규 후보 없음(보유 종목 관리는 그대로).
4) 대상 종목마다 키움 일봉(완결 봉)으로 '전날 종가가 EMA20 을 아래->위로 돌파 마감'했는지 보고
   ~/stock_quant/qt_state_k2/nq60/scan_<뉴욕 오늘 YYYYMMDD>.json 에 적는다 (universe = 시가총액 순서, setups = 후보).
사용: ~/.local/share/uv/tools/kwcli/bin/python -m qt.k2.nq60_scan --config ~/stock_quant/qt_config_k2.json
      --universe-only : 순위만 받아 보여 주고 아무것도 쓰지 않음 (확인용)"""
import argparse, copy, json, re, shutil, sys, urllib.request
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from ..core.common import NY
from ..core.indicators import _split_adjust
from .strategies.nq60 import ema_last, scan_path

TOP_N = 60
DROP = {"GOOG"}                      # GOOGL 과 같은 회사
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36",
      "Accept": "application/json, text/html;q=0.9, */*;q=0.8", "Accept-Language": "en-US,en;q=0.9"}


def _get(url, timeout=30):
    """맥의 curl(시스템 인증서 사용)로 받는다. curl 이 없으면 파이썬(certifi 인증서가 있으면 그것)으로."""
    import shutil as _sh, subprocess, ssl
    curl = _sh.which("curl") or ("/usr/bin/curl" if Path("/usr/bin/curl").exists() else None)
    if curl:
        args = [curl, "-sS", "-f", "-L", "--compressed", "-m", str(timeout)]
        for k, v in UA.items():
            args += ["-H", f"{k}: {v}"]
        r = subprocess.run(args + [url], capture_output=True, text=True, timeout=timeout + 10)
        if r.returncode == 0 and r.stdout:
            return r.stdout
        raise RuntimeError(f"curl exit {r.returncode}: {(r.stderr or '').strip()[:120]}")
    try:
        import certifi
        ctx = ssl.create_default_context(cafile=certifi.where())
    except Exception:
        ctx = None
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout, context=ctx) as r:
        return r.read().decode("utf-8", "replace")


def _money(s):
    s = str(s or "").replace(",", "").replace("$", "").strip()
    m = re.fullmatch(r"([\d.]+)\s*([TBMK]?)", s, re.I)
    if not m:
        return None
    v = float(m.group(1)); mult = {"T": 1e12, "B": 1e9, "M": 1e6, "K": 1e3, "": 1}[m.group(2).upper()]
    return v * mult


def parse_nasdaq(text):
    """api.nasdaq.com/api/quote/list-type/nasdaq100 -> [(symbol, market_cap)]."""
    rows = (((json.loads(text) or {}).get("data") or {}).get("data") or {}).get("rows") or []
    out = []
    for r in rows:
        sym, cap = str(r.get("symbol", "")).strip().upper(), _money(r.get("marketCap"))
        if re.fullmatch(r"[A-Z.]{1,6}", sym) and cap:
            out.append((sym, cap))
    return out


def parse_stockanalysis(html):
    """stockanalysis.com/list/nasdaq-100-stocks/ 표 -> [(symbol, market_cap)]."""
    out = []
    for m in re.finditer(r'/stocks/([a-z.]{1,6})/"[^>]*>([A-Z.]{1,6})</a>.*?<td[^>]*>[^<]*</td>\s*<td[^>]*>([\d.,]+\s*[TBM])</td>', html, re.S):
        cap = _money(m.group(3))
        if cap:
            out.append((m.group(2).upper(), cap))
    return out


def ranked(pairs):
    seen, out = set(), []
    for sym, _ in sorted(pairs, key=lambda x: -x[1]):
        if sym in seen or sym in DROP:
            continue
        seen.add(sym); out.append(sym)
    return out


def fetch_ranking(state_dir):
    """시가총액 순위 [종목...]과 출처. 둘 다 실패하면 마지막으로 저장한 목록."""
    for name, url, parse in (("nasdaq.com", "https://api.nasdaq.com/api/quote/list-type/nasdaq100", parse_nasdaq),
                             ("stockanalysis.com", "https://stockanalysis.com/list/nasdaq-100-stocks/", parse_stockanalysis)):
        try:
            body = _get(url)
            r = ranked(parse(body))
            if len(r) >= 90:                      # 나스닥100 거의 전부가 읽혀야 믿는다
                return r, name
            print(f"  {name}: 응답 {len(body)}자, 읽은 종목 {len(r)}개 (90개 미만이라 안 씀)")
        except Exception as exc:
            print(f"  {name}: 실패 {type(exc).__name__}: {str(exc)[:150]}")
    last = sorted(Path(state_dir).glob("ranking_*.json"))
    if last:
        return json.loads(last[-1].read_text())["ranking"], "last_saved:" + last[-1].name
    return None, "none"


def used_by_other_k2(cfg):
    """NQ60 이 아닌 k2 켜진 전략들이 쓰는 종목."""
    return {str(v.get("symbol", "")).upper() for v in cfg["strategies"].values() if v.get("enabled") and v.get("group") != "nq60"}


def universe_of(ranking, cfg, top_n=TOP_N):
    used = used_by_other_k2(cfg)
    top = ranking[:top_n]
    return [s for s in top if s not in used], sorted(s for s in top if s in used)


def ensure_config(cfg, universe, today):
    """대상인데 설정에 없는 종목의 nq60_<종목> 을 기존 nq60 설정을 본떠 추가. 추가한 종목 목록을 돌려준다(cfg 를 바꾼다)."""
    st = cfg["strategies"]
    tmpl = next((v for v in st.values() if v.get("group") == "nq60"), None)
    if tmpl is None:
        return []
    have = {str(v.get("symbol", "")).upper() for k, v in st.items() if v.get("group") == "nq60"}
    added = []
    for sym in universe:
        if sym in have:
            continue
        sid = "nq60_" + sym.lower().replace(".", "_")
        if sid in st:
            continue
        n = copy.deepcopy(tmpl)
        n.update({"symbol": sym, "exchange": "NASDAQ", "history_start": today, "initial_position": {"shares": 0, "avg_cost": 0}})
        n.pop("transfer_in", None)
        st[sid] = n; added.append(sym)
    return added


def held_in_account(io):
    """키움 잔고 {종목: 보유수량(poss_qty)} (0주 제외). 실패하면 None."""
    try:
        out = {}
        for x in io._cli("accounts", "balance").get("result_list", []):
            if isinstance(x, dict) and x.get("stk_cd"):
                q = int(Decimal(str(x.get("poss_qty") or "0").replace(",", "")))
                if q > 0:
                    out[str(x["stk_cd"]).strip().upper()] = q
        return out
    except Exception:
        return None


def nq60_ledger_shares(cfg):
    """NQ60 장부(주문 저널) 기준 종목별 보유 수량. 장부를 못 읽은 종목은 -1."""
    from ..core import journal
    from ..core.engine import ledger_position
    from ..strategies import load_strategy
    db = cfg.get("global", {}).get("journal_path", "~/stock_quant/qt_state_k2/journal.sqlite3")
    out = {}
    for sid, sc in cfg["strategies"].items():
        if sc.get("group") != "nq60":
            continue
        try:
            st = load_strategy(sid, sc)
            out[st.symbol] = ledger_position(st, journal.intents(db, sid), journal.last_rebase(db, sid))["shares"]
        except Exception:
            out[str(sc.get("symbol", "")).upper()] = -1
    return out


def exclude_held(universe, held, ledger):
    """계좌에 있는데 NQ60 장부에는 없는(=NQ60 이 산 게 아닌) 종목을 뺀다. -> (대상, 뺀 종목)."""
    out, ex = [], []
    for s in universe:
        if held.get(s, 0) > 0 and ledger.get(s, 0) <= 0:
            ex.append(s)
        else:
            out.append(s)
    return out, ex


def setup_of(closes):
    """closes: 완결 봉 종가(오래된 순, 분할 보정). 마지막 봉 종가가 EMA20 을 아래->위로 돌파했는지."""
    if len(closes) < 60:
        return None
    return closes[-1] > ema_last(closes, 20) and closes[-2] <= ema_last(closes[:-1], 20)


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--config", default=str(Path.home() / "stock_quant/qt_config_k2.json"))
    p.add_argument("--force", action="store_true", help="오늘 파일이 있어도 다시 만든다")
    p.add_argument("--universe-only", action="store_true", help="순위만 받아 보여 주고 아무것도 쓰지 않음")
    a = p.parse_args(argv)
    cpath = Path(a.config).expanduser()
    cfg = json.loads(cpath.read_text())
    tmpl = next((v for v in cfg["strategies"].values() if v.get("group") == "nq60"), None)
    if tmpl is None:
        print("NQ60 전략이 없음"); return 0
    now = datetime.now(NY); day = now.strftime("%Y%m%d")
    out = scan_path(tmpl.get("params", {}), day); sdir = out.parent
    ranking, src = fetch_ranking(sdir)
    if ranking is None:
        print("시가총액 순위를 받지 못했고 저장된 목록도 없음"); return 1
    uni, excl = universe_of(ranking, cfg)
    print(day, "순위 출처", src, "| 대상", len(uni), "| 다른 k2 전략 종목이라 제외", excl)
    print("대상(시가총액 순):", " ".join(uni))
    if a.universe_only:
        return 0
    from ..core.broker import KiwoomIO, XnysSession
    from ..strategies import load_strategy
    try:
        if not XnysSession().info(now, now.date().isoformat())["is_session"]:
            print(day, "휴장일: 후보 파일 만들지 않음"); return 0
    except Exception as exc:
        print("거래일 확인 실패:", exc); return 1
    if out.exists() and not a.force:
        print("이미 있음:", out); return 0
    sdir.mkdir(parents=True, exist_ok=True)
    if not src.startswith("last_saved"):
        (sdir / f"ranking_{day}.json").write_text(json.dumps({"day": day, "source": src, "ranking": ranking}))
    added = ensure_config(cfg, uni, day)
    if added:                                                   # 설정 백업 후 저장 (러너는 다음 실행부터 새 종목을 읽는다)
        shutil.copy(cpath, cpath.with_name(cpath.name + f".bak_{day}_nq60add"))
        tmp = cpath.with_name(cpath.name + ".tmp"); tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2)); tmp.replace(cpath)
        print("설정에 새로 추가:", added)
    io = KiwoomIO(cfg.get("global", {}).get("profile", "quant_k2"))
    held = held_in_account(io)
    if held is None:
        held_ex, no_new = [], True
        print("키움 잔고 조회 실패: 오늘은 신규 후보 없음 (보유 종목 관리는 그대로)")
    else:
        uni, held_ex = exclude_held(uni, held, nq60_ledger_shares(cfg)); no_new = False
        if held_ex:
            print("계좌에 이미 있어(NQ60 이 산 게 아님) 오늘 제외:", held_ex)
    by_sym = {str(v.get("symbol", "")).upper(): k for k, v in cfg["strategies"].items() if v.get("group") == "nq60"}
    setups, detail, failed = [], {}, []
    for sym in uni:
        sid = by_sym[sym]
        st = load_strategy(sid, cfg["strategies"][sid])
        try:
            t = io.trend(st)
        except Exception as exc:
            t = None; failed.append(f"{sym}:{type(exc).__name__}")
        if not t or not t.get("closes"):
            if not any(f.startswith(sym) for f in failed):
                failed.append(sym)
            continue
        days = [d for d, _ in t["closes"]]
        vals = _split_adjust([Decimal(str(c)) for _, c in t["closes"]])
        ok = setup_of(vals)
        detail[sym] = {"last_day": days[-1], "close": str(vals[-1]), "ema20": f"{ema_last(vals, 20):.2f}",
                       "ema55": f"{ema_last(vals, 55):.2f}", "setup": ok}
        if ok and not no_new:
            setups.append(sym)
    body = {"for_day": day, "created_utc": datetime.now(timezone.utc).isoformat(), "ranking_source": src,
            "universe": uni, "excluded_used_by_k2": excl, "excluded_held_not_nq60": held_ex,
            "balance_ok": held is not None, "added_to_config": added,
            "setups": setups, "failed": failed, "detail": detail}
    out.write_text(json.dumps(body, ensure_ascii=False, indent=1))
    print(day, "후보", len(setups), setups, "실패", failed, "->", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
