"""전략 params 의 참/거짓(true/false) 값 하나를 바꾼다 (기본 보기만). set_param.py 는 문자열로 저장해서 불리언 설정에는 쓸 수 없다.
사용: ~/.local/share/uv/tools/kwcli/bin/python -m qt.set_bool_param 전략id 키 true|false           (현재 값과 바뀔 값만 보여 줌)
      ~/.local/share/uv/tools/kwcli/bin/python -m qt.set_bool_param 전략id 키 true|false --apply   (백업 후 저장, 다시 읽어 검증)
예) soxl_qld 손절 끄기: ... -m qt.set_bool_param soxl_qld stop_loss_enabled false --apply
k2계좌: 뒤에 --config ~/stock_quant/qt_config_k2.json (없으면 bin 설정 qt_config.json 을 바꾼다)
켜짐/꺼짐(enabled)과 다른 설정은 건드리지 않는다."""
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path


def main(argv):
    cfg_path = argv[argv.index("--config") + 1] if "--config" in argv else None      # [2026-12-05] k2: --config ~/stock_quant/qt_config_k2.json
    args = [a for a in argv if not a.startswith("--") and a != cfg_path]
    if len(args) != 3 or args[2].lower() not in ("true", "false"):
        sys.exit(__doc__)
    sid, key, val = args[0], args[1], args[2].lower() == "true"
    p = Path(cfg_path).expanduser() if cfg_path else Path.home() / "stock_quant" / "qt_config.json"
    print(f"설정 파일: {p}")
    c = json.loads(p.read_text())
    assert sid in c["strategies"], ("설정에 없는 전략", sid)
    params = c["strategies"][sid].setdefault("params", {})
    print(f"{sid}.params.{key}: 현재 {params.get('key', params.get(key, '(없음)'))!r} -> {val!r} | 전략 {'켜짐' if c['strategies'][sid].get('enabled') else '꺼짐'}")
    if "--apply" not in argv:
        print("\n(보기만 했습니다. 저장하려면 --apply)")
        return
    bak = str(p) + ".bak_" + datetime.now().strftime("%Y%m%d_%H%M%S") + f"_{sid}_{key}"
    shutil.copy(p, bak)
    params[key] = val
    p.write_text(json.dumps(c, indent=2, ensure_ascii=False) + "\n")
    n = json.loads(p.read_text())["strategies"][sid]
    assert n["params"].get(key) is val, "저장 실패"
    print(f"저장 확인 완료. {sid}.params.{key} = {n['params'].get(key)!r} | 백업: {bak}")


if __name__ == "__main__":
    main(sys.argv[1:])
