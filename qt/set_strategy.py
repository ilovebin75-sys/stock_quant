"""전략 켜기/끄기 (bin·k2 공통). enabled 값만 바꾸고 다른 설정은 그대로 둔다.

사용 (서버의 ~/stock_quant 에서, 또는 맥에서 ssh quant '...'):
  PY=~/.local/share/uv/tools/kwcli/bin/python
  $PY qt/set_strategy.py k2 list                       # 켜진/꺼진 전략 목록
  $PY qt/set_strategy.py k2 tsla_pro off               # 미리보기만 (저장 안 함)
  $PY qt/set_strategy.py k2 tsla_pro off --yes         # 실제 저장
  $PY qt/set_strategy.py bin qld_pro,qid_pro on --yes  # 여러 개는 쉼표로 (롱숏 둘 다 등)

안전장치
  - --yes 없이 실행하면 바뀔 내용과 주의사항만 보여 주고 저장하지 않는다.
  - 켜진 전략끼리 같은 종목이 겹치면 저장하지 않는다 (그대로 두면 실행기가 그 계좌 전체를 멈춤).
  - 켤 때 전략 파일을 실제로 불러와 본다.
  - 저장 전 백업(qt_config*.json.bak_set_시각) → 임시 파일에 쓰고 한 번에 교체 → 다시 읽어 확인.
    확인이 안 되면 백업으로 되돌린다. 기록은 ~/stock_quant/strategy_toggle.log.
"""
import json
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path.home() / "stock_quant"
sys.path.insert(0, str(ROOT))
CONFIGS = {"bin": ROOT / "qt_config.json", "k2": ROOT / "qt_config_k2.json"}


def die(msg, code=1):
    print(msg)
    sys.exit(code)


def ledger_shares(cfg, sids):
    """장부 보유 수량 (읽기 전용). 실패하면 빈 dict."""
    out = {}
    try:
        import sqlite3
        from qt.core.engine import ledger_position
        from qt.strategies import load_strategy
        jp = Path(str(cfg.get("global", {}).get("journal_path", ""))).expanduser()
        con = sqlite3.connect(f"file:{jp}?mode=ro", uri=True, timeout=5)
        con.row_factory = sqlite3.Row
        for sid in sids:
            rows = [dict(r) for r in con.execute("SELECT * FROM intents WHERE strategy_id=? ORDER BY created_utc", (sid,))]
            reb = con.execute("SELECT strategy_id,created_utc,trading_day,shares,avg_cost,reason FROM rebases "
                              "WHERE strategy_id=? ORDER BY id DESC LIMIT 1", (sid,)).fetchone()
            st = load_strategy(sid, cfg["strategies"][sid])
            out[sid] = int(ledger_position(st, rows, dict(reb) if reb else None)["shares"])
        con.close()
    except Exception as exc:
        print(f"  (장부 수량 확인 실패: {type(exc).__name__} {exc})")
    return out


def _short(keys):
    """nq60_* 는 개수로 묶어서 보여 준다."""
    nq = [k for k in keys if k.startswith("nq60_")]
    rest = [k for k in keys if not k.startswith("nq60_")]
    return ", ".join(rest + ([f"nq60_* {len(nq)}개"] if nq else []))


def show_list(cfg):
    S = cfg["strategies"]
    on = [k for k, v in S.items() if v.get("enabled")]
    off = [k for k, v in S.items() if not v.get("enabled")]
    for title, keys in ((f"켜짐 {len(on)}개", on), (f"꺼짐 {len(off)}개", off)):
        print(title + ":")
        nq = [k for k in keys if k.startswith("nq60_")]
        for k in keys:
            if not k.startswith("nq60_"):
                print(f"  {k:18} {S[k].get('symbol', '')}")
        if nq:
            print(f"  nq60_* {len(nq)}개 ({', '.join(S[k].get('symbol', '') for k in nq[:8])}{' …' if len(nq) > 8 else ''})")


def main(argv):
    yes = "--yes" in argv
    args = [a for a in argv if a != "--yes"]
    if len(args) == 2 and args[1] == "list" and args[0] in CONFIGS:
        show_list(json.loads(CONFIGS[args[0]].read_text()))
        return
    if len(args) != 3 or args[0] not in CONFIGS or args[2] not in ("on", "off"):
        die(__doc__)
    acct, ids, on = args[0], [x.strip() for x in args[1].split(",") if x.strip()], args[2] == "on"
    path = CONFIGS[acct]
    if not path.exists():
        die(f"설정 파일 없음: {path}")
    mtime = path.stat().st_mtime_ns
    cfg = json.loads(path.read_text())
    S = cfg["strategies"]
    missing = [x for x in ids if x not in S]
    if missing:
        die(f"설정에 없는 전략: {', '.join(missing)}   (목록: set_strategy.py {acct} list)")
    before = {x: bool(S[x].get("enabled")) for x in ids}
    change = [x for x in ids if before[x] != on]
    print(f"[{acct}] {path.name}")
    for x in ids:
        sc = S[x]
        print(f"  {x:18} {sc.get('symbol', ''):6} {'켜짐' if before[x] else '꺼짐'} → {'켜짐' if on else '꺼짐'}"
              f"{'' if x in change else '  (이미 그 상태)'}   매도 {'허용' if sc.get('sell_enabled') else '꺼짐'}")
    if not change:
        print("바꿀 것이 없습니다.")
        return
    new = json.loads(json.dumps(cfg))
    for x in change:
        new["strategies"][x]["enabled"] = on
    # 검증: 같은 종목 겹침 (실행기와 같은 검사)
    from qt.core.safety import validate_config
    try:
        validate_config(new)
    except Exception as exc:
        m = str(exc)
        if m.startswith("DUPLICATE_SYMBOL_"):
            sym, pair = m[len("DUPLICATE_SYMBOL_"):].split("_IN_", 1)
            a, b = pair.split("_AND_", 1)
            die(f"저장 안 함: 켜진 전략끼리 같은 종목({sym})을 쓸 수 없습니다 — {a} 와 {b}. 한쪽을 먼저 끄세요.\n"
                f"(그대로 저장하면 이 계좌 자동매매 전체가 멈춥니다)")
        die(f"저장 안 함: 설정 검증 실패 {m}")
    if on:
        from qt.strategies import load_strategy
        for x in change:
            try:
                load_strategy(x, new["strategies"][x])
            except Exception as exc:
                die(f"저장 안 함: {x} 전략을 불러올 수 없습니다 — {exc}")
    # 주의사항
    held = {k: v for k, v in ledger_shares(cfg, change).items() if v}
    print("주의:")
    if on:
        print("  - 다음 자동 실행(5분 주기)부터 실제 주문이 나갈 수 있습니다. 주문 시간대에 켜면 그날 바로 주문될 수 있어요.")
        nos = [x for x in change if not S[x].get("sell_enabled")]
        if nos:
            print(f"  - 매도가 꺼져 있어 익절·청산이 나가지 않습니다: {', '.join(nos)}")
    else:
        print("  - 다음 자동 실행부터 매수·익절·청산 주문이 모두 멈춥니다.")
        if held:
            print("  - 보유 주식은 그대로 남고 이후 자동 매도도 없습니다: " + ", ".join(f"{k} {v}주" for k, v in held.items()))
        print("  - 이미 접수된 미체결 주문은 취소되지 않습니다 (필요하면 키움 앱에서 취소).")
    if not yes:
        print("\n미리보기만 했습니다 (저장 안 함). 저장하려면 같은 명령 끝에 --yes 를 붙이세요.")
        return
    if path.stat().st_mtime_ns != mtime:
        die("저장 안 함: 방금 다른 프로그램이 설정을 바꿨습니다. 다시 실행하세요.")
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup = path.with_name(f"{path.name}.bak_set_{stamp}")
    n = 1
    while backup.exists():
        n += 1
        backup = path.with_name(f"{path.name}.bak_set_{stamp}_{n}")
    shutil.copy2(path, backup)
    tmp = path.with_name(path.name + ".tmp_set")
    tmp.write_text(json.dumps(new, indent=2, ensure_ascii=False) + "\n")
    try:
        os.chmod(tmp, path.stat().st_mode & 0o777)
    except Exception:
        pass
    os.replace(tmp, path)
    chk = json.loads(path.read_text())["strategies"]
    bad = [x for x in change if bool(chk[x].get("enabled")) is not on]
    if bad:
        shutil.copy2(backup, path)
        die(f"저장 확인 실패({', '.join(bad)}) — 백업으로 되돌렸습니다.")
    try:
        with open(ROOT / "strategy_toggle.log", "a") as fh:
            fh.write(f"{datetime.now().isoformat(timespec='seconds')} {acct} {'ON' if on else 'OFF'} {','.join(change)} backup={backup.name}\n")
    except Exception:
        pass
    print(f"\n저장 완료: {', '.join(change)} → {'켜짐' if on else '꺼짐'}   (백업 {backup.name})")
    print("켜진 전략:", _short([k for k, v in chk.items() if v.get("enabled")]))


if __name__ == "__main__":
    main(sys.argv[1:])
