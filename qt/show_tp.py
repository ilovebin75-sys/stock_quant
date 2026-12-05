"""켜진 전략의 익절/청산/손절 관련 설정만 보여 준다 (읽기 전용).
사용: ~/.local/share/uv/tools/kwcli/bin/python -m qt.show_tp [--config ~/stock_quant/qt_config_k2.json]"""
import json
import sys
from pathlib import Path

KEYS = ("tp", "profit", "exit", "stop", "sell")


def main(argv):
    cfg = argv[argv.index("--config") + 1] if "--config" in argv else None
    p = Path(cfg).expanduser() if cfg else Path.home() / "stock_quant" / "qt_config.json"
    c = json.loads(p.read_text())
    print("설정 파일:", p)
    for sid, s in c["strategies"].items():
        if not s.get("enabled"):
            continue
        params = s.get("params", {})
        keep = {k: v for k, v in params.items() if any(w in k.lower() for w in KEYS)}
        print("\n[%s]  %s" % (sid, s.get("symbol", "")))
        for k, v in keep.items():
            print("   %s = %r" % (k, v))
        if not keep:
            print("   (익절/청산 관련 설정 없음)")


if __name__ == "__main__":
    main(sys.argv[1:])
