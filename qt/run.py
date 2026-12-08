#!/usr/bin/env python3
"""공통 실행기. 사용 (~/stock_quant 에서):
  python -m qt.run --strategy qqqm --inspect          잔고 행 필드 확인
  python -m qt.run --strategy qqqm                    DRY-RUN (기본, 전송 없음)
  python -m qt.run --strategy all --live              실주문 (ARM 토큰 + 킬스위치 없음 필요)
"""
import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

from .core.broker import KiwoomIO, XnysSession
from .core.common import Blocked, NY
from .core.engine import run_strategy
from .core.safety import kill_switch_on, read_arm, validate_config
from .core.transport import CliTransport
from .strategies import load_strategy


def apply_at(now, at_str):
    """--at HH:MM : 오늘(뉴욕) 그 시각인 것처럼 계획만 미리 본다. dry-run 전용."""
    import re
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", (at_str or "").strip())
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        raise Blocked("AT_FORMAT_INVALID_USE_HH:MM")
    return now.astimezone(NY).replace(hour=int(m.group(1)), minute=int(m.group(2)), second=0, microsecond=0)


def main(argv=None):
    p = argparse.ArgumentParser(description="QT 공통 실행기 (기본 DRY-RUN)")
    p.add_argument("--config", default=str(Path.home() / "stock_quant/qt_config.json"))
    p.add_argument("--strategy", default="all", help="전략 id 또는 all")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--live", action="store_true")
    g.add_argument("--inspect", action="store_true")
    g.add_argument("--trend", action="store_true", help="일봉 기반 직전종가/EMA20/EMA60 계산 결과만 출력 (읽기 전용)")
    p.add_argument("--at", default=None, help="뉴욕 오늘 HH:MM 시각인 것처럼 계획만 미리 보기 (dry-run 전용, --live 와 함께 쓸 수 없음)")
    a = p.parse_args(argv)
    cfg = json.loads(Path(a.config).expanduser().read_text())
    gl = cfg.get("global", {})
    reports, bad = [], False
    t0 = time.monotonic()
    try:
        validate_config(cfg)
        if a.at and a.live:
            raise Blocked("AT_OPTION_IS_DRY_RUN_ONLY")
        now = apply_at(datetime.now(NY), a.at) if a.at else datetime.now(NY)
        if a.live and kill_switch_on(gl):
            raise Blocked("KILL_SWITCH_STOP_FILE_PRESENT")
        ids = [k for k, v in cfg["strategies"].items() if v.get("enabled")] if a.strategy == "all" else [a.strategy]
        try:                                                             # [2026-11-29] NQ60: 시가총액 순위대로 실행
            from .k2.strategies.nq60 import order_ids
            ids = order_ids(ids, cfg, now)
        except Exception:
            pass
        io = KiwoomIO(gl.get("profile", "quant_bin"))
        sessions = XnysSession()
        transport = CliTransport(io.exe, io.profile, gl.get("order_cli_verified") is True,
                                 sell_verified=gl.get("sell_cli_verified") is True,
                                 cancel_verified=gl.get("cancel_cli_verified") is True)
        if a.live and a.strategy == "all":                               # [2026-12-04] 정리 루틴: 지난 접수/접수불명 주문 자동 정리 (주문은 내지 않음)
            try:
                from .core import sweep
                res, fresh = sweep.run_and_log(gl.get("journal_path", "~/stock_quant/qt/state/journal.sqlite3"), io, now)
                if res["actions"] or fresh:
                    reports.append({"strategy": "_sweep", "status": "OK", "actions": [x["text"] for x in res["actions"]],
                                    "warnings": [x["text"] for x in fresh], "backup": res["backup"], "broker_orders_sent": 0})
                if fresh:
                    try:
                        from . import notify_telegram as tg
                        cfg_tg = tg.load_tg_cfg()
                        if cfg_tg:
                            from .mail_report import account_label           # [2026-12-04] 계좌 이름 (bin계좌 / k2계좌)
                            tg.send(cfg_tg, f"⚠ 정리 루틴 경고 ({account_label(a.config)})\n" + "\n".join(x["text"] for x in fresh))
                    except Exception:
                        pass
            except Exception as exc:                                       # 정리 실패가 매매를 막지 않는다
                reports.append({"strategy": "_sweep", "status": "NO_ACTION", "reason": f"SWEEP_FAILED_{type(exc).__name__}: {exc}",
                                "broker_orders_sent": 0})
        for sid in ids:
            sc = cfg["strategies"][sid]
            st = load_strategy(sid, sc)
            if a.trend:
                t = io.trend(st)
                reports.append({"strategy": sid, "trend": None if t is None else {k: str(v) for k, v in t.items()},
                                "note": "None = 데이터 부족/오래됨(매도 보류)" if t is None else "오늘 진행 봉 제외, 완결 일봉 기준"})
                continue
            if a.inspect:
                row = io.balance_row(st.symbol, allow_none=True)
                reports.append({"strategy": sid, "balance_row": None if row is None else {
                    k: v for k, v in row.items() if not any(x in k.lower() for x in ("acnt", "account", "token", "secret"))}})
                continue
            try:
                r = run_strategy(st, sc, gl, gl.get("journal_path", "~/stock_quant/qt/state/journal.sqlite3"),
                                 sessions, io, now, live=a.live and sc.get("dry_run") is not True, transport=transport,
                                 arm_token=read_arm(gl))
            except Blocked as exc:                                      # 한 전략의 차단이 다른 전략을 막지 않는다
                r = {"strategy": sid, "status": "BLOCKED", "reason": str(exc), "broker_orders_sent": 0}
            except Exception as exc:                                    # 예상 밖 오류도 그 전략만 멈추고 사유를 남긴다
                r = {"strategy": sid, "status": "BLOCKED", "reason": f"UNEXPECTED_{type(exc).__name__}: {exc}",
                     "broker_orders_sent": 0}
            reports.append(r)
            bad = bad or r.get("status") not in ("OK", "NO_ACTION")
    except Blocked as exc:
        reports.append({"status": "BLOCKED", "reason": str(exc), "broker_orders_sent": 0}); bad = True
    if a.live and a.strategy == "all":                                   # [2026-12-08] 같은 전략이 연속 BLOCKED 이면 바로 텔레그램으로 알림 (조회/알림만, 실패해도 매매에 영향 없음)
        try:
            from .core import blocked_watch
            wpath = blocked_watch.streak_path(gl.get("journal_path", "~/stock_quant/qt/state/journal.sqlite3"))
            alerts = blocked_watch.update(wpath, reports, int(gl.get("blocked_alert_runs", blocked_watch.DEFAULT_THRESHOLD)))
            if alerts:
                from . import notify_telegram as tg
                cfg_tg = tg.load_tg_cfg()
                if cfg_tg:
                    from .mail_report import account_label
                    tg.send(cfg_tg, blocked_watch.format_alert(account_label(a.config), alerts))
                    blocked_watch.mark_alerted(wpath, [x[0] for x in alerts])
        except Exception:
            pass
    print(json.dumps(reports, ensure_ascii=False, indent=2, default=str))
    print(f"[RUN_SECONDS] {time.monotonic() - t0:.1f}", file=sys.stderr)      # [2026-12-08] 429 대책 후 실행시간 확인용
    sys.exit(2 if bad else 0)


if __name__ == "__main__":
    main()
