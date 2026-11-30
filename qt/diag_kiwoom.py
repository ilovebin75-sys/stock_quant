#!/usr/bin/env python3
"""키움 조회 진단 (읽기 전용, 주문 없음): 켜진 전략마다 일일 리포트가 하는 조회를 하나씩 해 보고 오류 전체를 출력.
  python -m qt.diag_kiwoom [--config ~/stock_quant/qt_config.json]
"""
import argparse
import json
from pathlib import Path


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--config", default=str(Path.home() / "stock_quant/qt_config.json"))
    a = p.parse_args(argv)
    from .core.broker import KiwoomIO
    from .strategies import load_strategy
    cfg = json.loads(Path(a.config).expanduser().read_text())
    gl = cfg.get("global", {})
    try:
        io = KiwoomIO(gl.get("profile", "quant_bin"))
        print("접속 OK:", gl.get("profile", "quant_bin"))
    except Exception as exc:
        print("접속 실패:", type(exc).__name__, repr(exc)); return
    for sid, sc in cfg["strategies"].items():
        if not sc.get("enabled"):
            continue
        st = load_strategy(sid, sc)
        for name, fn in (("주문내역", lambda: len(io.orders(st))), ("잔고/호가", lambda: io.snapshot(st, sc).broker_qty)):
            try:
                print(f"{sid:<10} {st.symbol:<6} {name:<6} OK  ({fn()})")
            except Exception as exc:
                print(f"{sid:<10} {st.symbol:<6} {name:<6} 실패 {type(exc).__name__}: {exc!r}"[:400])


if __name__ == "__main__":
    main()
