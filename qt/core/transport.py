"""주문 전송 (종목 무관). 실주문 지점은 CliTransport.send 한 곳뿐."""
import json
import subprocess
from decimal import Decimal

from .common import Blocked
import re

ACK_OK = ("0", "0000")


def classify_ack(resp):
    body = getattr(resp, "body", resp)
    if not isinstance(body, dict):
        return "UNKNOWN", None, "NON_OBJECT_RESPONSE"
    code = str(body.get("return_code"))
    no = str(body.get("ord_no", "")).strip()
    if code in ACK_OK and re.fullmatch(r"\d{6,20}", no):
        return "ACKED", no, "OK"
    if code in ACK_OK:
        return "UNKNOWN", None, "ACCEPTED_BUT_NO_ORDER_NO"
    if "return_code" in body and code not in ("None", ""):
        return "REJECTED", None, "BROKER_RETURN_CODE_" + code
    return "UNKNOWN", None, "UNPARSEABLE"


class CliTransport:
    """kiwoomcli 'overseas orders buy|sell' 호출. 인자 검증은 키움 CLI 가 수행한다.
    매수 명세(kiwoomcli --help 로 확인): limit=00, loc=30. 매도는 지정가(limit)만 지원하며,
    dry-run 미리보기로 확인한 뒤 sell_verified 를 켜야 실주문이 나간다."""
    BUY_TYPES = {"LOC": "loc", "LIMIT": "limit"}
    SELL_TYPES = {"LIMIT": "limit"}

    def __init__(self, exe, profile, verified, timeout=45, sell_verified=False, cancel_verified=False):
        self.exe, self.profile, self.verified, self.timeout = exe, profile, verified, timeout
        self.sell_verified = sell_verified
        self.cancel_verified = cancel_verified

    def build_cancel(self, strategy, order_no, live=True):
        """취소 주문: kiwoomcli overseas orders cancel --exchange --order-id(원주문번호) --code. dry-run 미리보기는 허용,
        실주문은 global.cancel_cli_verified=true 일 때만."""
        if live and self.cancel_verified is not True:
            raise Blocked("CANCEL_CLI_NOT_VERIFIED_BY_USER")
        no = str(order_no or "").strip()
        if not re.fullmatch(r"\d{6,20}", no):
            raise Blocked("CANCEL_ORDER_NO_INVALID")
        return {"argv": [self.exe, "overseas", "orders", "cancel", "--exchange", strategy.exchange,
                         "--code", strategy.symbol, "--order-id", no, "--profile", self.profile,
                         "--format", "json"]}

    def build(self, strategy, plan, live=True):
        if plan.side == "SELL":
            if live and self.sell_verified is not True:          # dry-run 미리보기는 허용, 실주문은 확인 후에만
                raise Blocked("SELL_CLI_NOT_VERIFIED_BY_USER")
            ot, verb = self.SELL_TYPES.get(plan.order_type), "sell"
        elif plan.side == "BUY":
            if self.verified is not True:
                raise Blocked("ORDER_CLI_SPEC_NOT_VERIFIED_BY_USER")
            ot, verb = self.BUY_TYPES.get(plan.order_type), "buy"
        else:
            raise Blocked("INVALID_SIDE")
        if not ot:
            raise Blocked(f"ORDER_TYPE_NOT_SUPPORTED_{plan.side}_{plan.order_type}")
        return {"argv": [self.exe, "overseas", "orders", verb, "--exchange", strategy.exchange,
                         "--code", strategy.symbol, "--qty", str(plan.qty), "--order-type", ot,
                         "--price", f"{Decimal(str(plan.price)):.2f}", "--profile", self.profile,
                         "--format", "json"]}

    def preview(self, req):
        argv = list(req["argv"])
        if "--confirm" in argv:
            raise Blocked("PREVIEW_MUST_NOT_CONTAIN_CONFIRM")
        r = subprocess.run(argv, capture_output=True, text=True, timeout=self.timeout)
        return {"exit_code": r.returncode, "stdout": r.stdout[-600:], "stderr": r.stderr[-300:]}

    def send(self, req):
        argv = list(req["argv"]) + ["--confirm"]
        r = subprocess.run(argv, capture_output=True, text=True, timeout=self.timeout)   # 타임아웃은 호출자가 UNKNOWN 처리
        tail = {"stdout_tail": (r.stdout or "")[-400:], "stderr_tail": (r.stderr or "")[-400:]}   # [2026-11-24] 원인 확인용
        try:
            body = json.loads(r.stdout)
        except ValueError:
            return {"cli_exit_code": r.returncode, "unparseable": True, **tail}
        return body if isinstance(body, dict) else {"cli_exit_code": r.returncode, "unparseable": True, **tail}
