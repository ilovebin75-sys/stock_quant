#!/usr/bin/env python3
"""V270: 실제 키움 연동부 (읽기전용 조회 + CLI 진입점).

조회는 기존 qqqm.py / live_readonly_capture_v187.py 에서 이미 사용·검증된 kiwoomcli 명령만 사용합니다.
주문 전송은 runner_v270.LiveTransport 한 곳에서만 일어납니다.

사용:
  python3 kiwoom_io_v270.py --config ~/stock_quant/runner_config_v270.json --inspect   # 잔고 행 필드 확인
  python3 kiwoom_io_v270.py --config ... --dry-run                                     # 기본: 전송 없음
  QQQM_LIVE_ARM=I_ACCEPT_REAL_ORDERS_YYYYMMDD python3 kiwoom_io_v270.py --config ... --live
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from runner_v270 import (Blocked, cycle_position, CliTransport, Snapshot, dec, load_config, run_once)

NY = ZoneInfo("America/New_York")
ORDERS_API_ID, ORDERS_PATH = "ust21180", "/api/us/acnt"     # qqqm.py 에서 검증된 주문내역 조회
FIRST_HISTORY_DATE = "20261105"


class XnysSession:
    def __init__(self):
        try:
            import exchange_calendars as xc
        except Exception as exc:
            raise Blocked("XNYS_CALENDAR_UNAVAILABLE_pip_install_exchange_calendars") from exc
        self.cal = xc.get_calendar("XNYS")

    def info(self, ny, first_live_date):
        if not first_live_date:
            raise Blocked("first_live_date_NOT_SET_IN_CONFIG")
        today = ny.date().isoformat()
        if not self.cal.is_session(first_live_date):
            raise Blocked("first_live_date_NOT_A_US_TRADING_DAY")
        if first_live_date > today:
            raise Blocked("first_live_date_IN_FUTURE")
        is_s = bool(self.cal.is_session(today))
        out = {"is_session": is_s, "cycle_no": 0, "cycle_day": 0}
        if is_s:
            out["cycle_no"], out["cycle_day"] = cycle_position(len(self.cal.sessions_in_range(first_live_date, today)))
        if is_s:
            out["open"] = self.cal.session_open(today).to_pydatetime().astimezone(NY)
            out["close"] = self.cal.session_close(today).to_pydatetime().astimezone(NY)   # 조기폐장 자동 반영
        return out


class KiwoomIO:
    def __init__(self, cfg):
        self.cfg = cfg
        self.exe = shutil.which("kiwoomcli")
        if not self.exe:
            raise Blocked("KIWOOMCLI_NOT_ON_PATH")
        from kiwoom.core.runtime import get_client
        self.client = get_client(profile=cfg["profile"])

    def _cli(self, *args, allow_empty_open_orders=False):
        cmd = [self.exe, "overseas", *args, "--profile", self.cfg["profile"], "--format", "json"]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
        if r.returncode != 0:
            if allow_empty_open_orders:
                from qqqm import is_confirmed_empty_open_orders
                if is_confirmed_empty_open_orders("open-orders", r.stdout + r.stderr):
                    return {"return_code": "0", "result_list": []}
            raise Blocked("CLI_FAILED_" + "_".join(args[:2]))
        try:
            payload = json.loads(r.stdout)
        except ValueError:
            raise Blocked("CLI_UNPARSEABLE_" + "_".join(args[:2]))
        if not isinstance(payload, dict) or str(payload.get("return_code")) != "0":
            raise Blocked("CLI_BAD_RETURN_CODE_" + "_".join(args[:2]))
        return payload

    def balance_row(self):
        rows = [x for x in self._cli("accounts", "balance").get("result_list", [])
                if isinstance(x, dict) and str(x.get("stk_cd", "")).strip().upper() == "QQQM"]
        if len(rows) != 1:
            raise Blocked("QQQM_BALANCE_ROW_NOT_UNIQUE_%d" % len(rows))
        return rows[0]

    def snapshot(self):
        row = self.balance_row()
        qty, poss = int(dec(row.get("qty"), "QTY")), int(dec(row.get("poss_qty"), "POSS_QTY"))
        field = self.cfg.get("avg_cost_field")
        avg = dec(row.get(field), "BROKER_AVG_COST") if field else None
        op = self._cli("accounts", "open-orders", "--exchange", "NASDAQ", "--code", "QQQM", "--pages", "0",
                       allow_empty_open_orders=True)
        n_open = len([x for x in op.get("result_list", []) if str(x.get("stk_cd", "")).strip().upper() == "QQQM"])
        cash = self._cli("accounts", "cash")
        usd = [x for x in cash.get("result_list", []) if isinstance(x, dict) and x.get("crnc_code") == "USD"]
        if len(usd) != 1:
            raise Blocked("USD_CASH_ROW_NOT_UNIQUE")
        detail = self._cli("accounts", "cash-detail")
        quote = self._cli("orderbooks", "list", "--exchange", "NASDAQ", "--code", "QQQM")
        if quote.get("stk_cd") != "QQQM" or quote.get("stex_tp") != "ND":
            raise Blocked("QUOTE_IDENTITY_MISMATCH")
        strip = lambda v: str(v).strip().lstrip("+-")
        return Snapshot(qty, poss, avg, n_open, dec(usd[0].get("fc_ord_alowa"), "ORDERABLE"),
                        dec(strip(quote.get("sel_1bid")), "ASK"), dec(strip(quote.get("buy_1bid")), "BID"),
                        str(quote.get("dt")), str(detail.get("d0_setl_dt")))

    def orders_today_and_before(self):
        end = datetime.now(NY).strftime("%Y%m%d")
        rows, seen, pages, has_next = [], set(), 0, True
        for resp in self.client.iterate_pages(api_id=ORDERS_API_ID, path=ORDERS_PATH, method="POST",
                                              body={"strt_dt": FIRST_HISTORY_DATE, "end_dt": end}, max_pages=0):
            pages += 1
            if pages > 100 or not has_next:
                raise Blocked("ORDER_HISTORY_PAGING_ANOMALY")
            b = resp.body
            if not isinstance(b, dict) or str(b.get("return_code")) != "0" or not isinstance(b.get("result_list"), list):
                raise Blocked("ORDER_HISTORY_BAD_RESPONSE")
            rows.extend(x for x in b["result_list"] if str(x.get("stk_cd", "")).strip().upper() == "QQQM")
            has_next = bool(resp.continuation.has_next)
            if has_next:
                k = resp.continuation.next_key
                if not k or k in seen:
                    raise Blocked("ORDER_HISTORY_BAD_CURSOR")
                seen.add(k)
        if pages == 0 or has_next:
            raise Blocked("ORDER_HISTORY_INCOMPLETE")
        return rows


def read_arm():
    """ARM 토큰: 환경변수 우선, 없으면 ~/stock_quant/qqqm_arm.txt. 토큰에 NY 날짜가 들어가 하루만 유효."""
    v = os.environ.get("QQQM_LIVE_ARM")
    if v:
        return v.strip()
    f = Path("~/stock_quant/qqqm_arm.txt").expanduser()
    return f.read_text().strip() if f.is_file() else None


def main():
    p = argparse.ArgumentParser(description="QQQM V270 runner (기본 DRY-RUN)")
    p.add_argument("--config", required=True)
    g = p.add_mutually_exclusive_group()
    g.add_argument("--live", action="store_true", help="실주문 전송 (ARM 환경변수 + order_spec.verified 필요)")
    g.add_argument("--inspect", action="store_true", help="잔고 행의 필드명/값 출력 후 종료 (avg_cost_field 설정용)")
    a = p.parse_args()
    cfg = load_config(a.config)
    try:
        io = KiwoomIO(cfg)
        if a.inspect:
            row = io.balance_row()
            print(json.dumps({k: v for k, v in row.items()
                              if not any(x in k.lower() for x in ("acnt", "account", "token", "secret"))},
                             ensure_ascii=False, indent=2))
            return
        transport = CliTransport(io.exe, cfg["profile"], cfg["order_spec"])
        report = run_once(cfg, cfg["journal_path"], XnysSession(), io, datetime.now(NY),
                          live=a.live, transport=transport, arm_env=read_arm())
    except Blocked as exc:
        report = {"status": "BLOCKED", "reason": str(exc), "broker_orders_sent": 0}
    print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    sys.exit(0 if report.get("status") in ("OK", "NO_ACTION") else 2)


if __name__ == "__main__":
    main()
