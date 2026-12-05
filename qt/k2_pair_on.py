"""[k2 2026-12-06] 롱숏전략 켜기 (기본 보기만, 주문 없음). 짝 롱이 한 번 사기를 기다리지 않고(wait_for_long 제거)
지금 신호대로 바로 시작: 상승(EMA빠름>EMA느림)이면 롱 매수, 하락이면 숏(인버스) 매수. 같은 종목의 nq60_<종목> 이 켜져 있으면 끈다
(한 종목을 두 전략이 쓰면 설정 검증이 러너 전체를 멈추므로).
사용(서버): cd ~/stock_quant && python3 -m qt.k2_pair_on nvda_pro nvdd_pro orcl_pro orcs_pro                 (바뀔 내용만 보기)
            cd ~/stock_quant && python3 -m qt.k2_pair_on nvda_pro nvdd_pro orcl_pro orcs_pro --apply         (백업 후 저장, 다시 읽어 검증)
옵션: --config 경로 (기본 ~/stock_quant/qt_config_k2.json)"""
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path


def plan(cfg, sids):
    st = cfg["strategies"]
    changes = []
    for sid in sids:
        if sid not in st:
            raise SystemExit(f"설정에 없는 전략: {sid}")
        sc = st[sid]
        if sc.get("group") == "nq60":
            raise SystemExit(f"NQ60 전략은 이 도구로 켜지 않음: {sid}")
        if not sc.get("enabled"):
            changes.append((sid, "enabled", False, True))
        if sc.get("wait_for_long"):
            changes.append((sid, "wait_for_long", sc["wait_for_long"], "(삭제: 지금 신호대로 바로 시작)"))
        sym = str(sc.get("symbol", "")).upper()
        for k, v in st.items():
            if v.get("group") == "nq60" and str(v.get("symbol", "")).upper() == sym and v.get("enabled"):
                changes.append((k, "enabled", True, False))
    return changes


def apply(cfg, changes):
    st = cfg["strategies"]
    for sid, key, _old, new in changes:
        if key == "wait_for_long":
            st[sid].pop("wait_for_long", None)
        else:
            st[sid][key] = new


def main(argv):
    path = Path(argv[argv.index("--config") + 1] if "--config" in argv else "~/stock_quant/qt_config_k2.json").expanduser()
    sids = [a for i, a in enumerate(argv) if not a.startswith("--") and (i == 0 or argv[i - 1] != "--config")]
    if not sids:
        sys.exit(__doc__)
    cfg = json.loads(path.read_text())
    ch = plan(cfg, sids)
    print(f"설정 파일: {path}")
    for sid, key, old, new in ch:
        print(f"  {sid}.{key}: {old!r} -> {new!r}")
    if not ch:
        print("  바꿀 것 없음 (이미 켜져 있음)")
        return
    apply(cfg, ch)
    from .core.safety import validate_config
    validate_config(cfg)                                     # 같은 종목 중복 등 -> 여기서 멈추고 저장하지 않음
    if "--apply" not in argv:
        print("\n검증 통과. (보기만 했습니다. 저장하려면 --apply)")
        return
    bak = str(path) + ".bak_" + datetime.now().strftime("%Y%m%d_%H%M%S") + "_pair_on"
    shutil.copy(path, bak)
    path.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n")
    again = json.loads(path.read_text())
    validate_config(again)
    for sid in sids:
        assert again["strategies"][sid]["enabled"] is True and "wait_for_long" not in again["strategies"][sid]
    print(f"\n저장 확인 완료. 백업: {bak}\n다음 러너 실행(5분 안)부터 적용. 실제 매수는 장 마감 30분 전 A 구간에 신호대로.")


if __name__ == "__main__":
    main(sys.argv[1:])
