"""정리 루틴을 지금 한 번 실행해 본다 (기본 보기만). 주문은 내지 않는다.
사용: ~/.local/share/uv/tools/kwcli/bin/python -m qt.sweep_now            (무엇을 정리할지 보기만)
      ~/.local/share/uv/tools/kwcli/bin/python -m qt.sweep_now --apply    (저널 백업 후 정리)
      k2계좌: 뒤에 --config ~/stock_quant/qt_config_k2.json"""
import json
import sys
from datetime import datetime
from pathlib import Path

from .core import sweep
from .core.broker import KiwoomIO
from .core.common import NY


def main(argv):
    path = argv[argv.index("--config") + 1] if "--config" in argv else str(Path.home() / "stock_quant" / "qt_config.json")
    cfg = json.loads(Path(path).expanduser().read_text())                # [2026-12-04] k2: --config ~/stock_quant/qt_config_k2.json
    gl = cfg.get("global", {})
    db = gl.get("journal_path", "~/stock_quant/qt_state/journal.sqlite3")
    io = KiwoomIO(gl.get("profile", "quant_bin"))
    res = sweep.run_sweep(db, io, datetime.now(NY), apply="--apply" in argv)
    for a in res["actions"]:
        print("정리:", a["text"])
    for w in res["warnings"]:
        print("경고:", w["text"])
    if not res["actions"] and not res["warnings"]:
        print("정리할 주문 없음")
    if res["backup"]:
        print("저널 백업:", res["backup"])
    if "--apply" not in argv:
        print("\n(보기만 했습니다. 정리하려면 --apply)")


if __name__ == "__main__":
    main(sys.argv[1:])
