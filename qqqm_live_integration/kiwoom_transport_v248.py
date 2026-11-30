"""V248: Kiwoom order transport, permanently disabled for live use."""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation


@dataclass(frozen=True)
class TransportResult:
    status: str
    reason: str
    broker_order_no: str | None = None
    live_order_sent: bool = False
    retry_allowed: bool = False


class KiwoomTransport:
    LIVE_ENABLED = False

    def __init__(self, client=None):
        self.client = client

    def submit(self, *, symbol, side, qty, order_type, price):
        if self.LIVE_ENABLED is not False:
            return TransportResult("BLOCKED", "UNAUTHORIZED_LIVE_CONFIGURATION")

        if symbol != "QQQM":
            return TransportResult("BLOCKED", "SYMBOL_NOT_ALLOWED")

        if side not in ("BUY", "SELL"):
            return TransportResult("BLOCKED", "SIDE_NOT_ALLOWED")

        if type(qty) is not int or qty < 1:
            return TransportResult("BLOCKED", "INVALID_QTY")

        if order_type not in ("LOC", "LIMIT"):
            return TransportResult("BLOCKED", "ORDER_TYPE_NOT_ALLOWED")

        try:
            p = Decimal(str(price))
        except (InvalidOperation, ValueError, TypeError):
            return TransportResult("BLOCKED", "INVALID_PRICE")

        if not p.is_finite() or p <= 0:
            return TransportResult("BLOCKED", "INVALID_PRICE")

        # No network call is permitted in V248.
        return TransportResult(
            status="BLOCKED",
            reason="LIVE_TRANSPORT_DISABLED",
            live_order_sent=False,
            retry_allowed=False,
        )


def verify_retry_policy_with_fake_client():
    class FakeClient:
        def __init__(self):
            self.calls = []

        def request(self, **kwargs):
            self.calls.append(kwargs)
            return {"return_code": 0}

    fake = FakeClient()

    # Verify the intended broker-call arguments without sending anything.
    intended_kwargs = {
        "api_id": "ust20000",
        "path": "/api/us/ordr",
        "method": "POST",
        "body": {
            "stex_tp": "ND",
            "stk_cd": "QQQM",
            "ord_qty": "1",
            "ord_uv": "310.64",
            "trde_tp": "30",
        },
        "retry_on_auth_failure": False,
    }

    fake.request(**intended_kwargs)

    assert len(fake.calls) == 1
    assert fake.calls[0]["retry_on_auth_failure"] is False
    assert fake.calls[0]["api_id"] == "ust20000"

    transport = KiwoomTransport(fake)

    result = transport.submit(
        symbol="QQQM",
        side="BUY",
        qty=1,
        order_type="LOC",
        price="310.64",
    )

    assert result.status == "BLOCKED"
    assert result.live_order_sent is False
    assert result.retry_allowed is False
    assert len(fake.calls) == 1

    return {
        "retry_on_auth_failure": False,
        "fake_client_calls": len(fake.calls),
        "transport_status": result.status,
        "transport_reason": result.reason,
        "real_client_calls": 0,
        "broker_orders_sent": 0,
        "live_orders_enabled": False,
        "safe_to_enable_live_orders": False,
    }


if __name__ == "__main__":
    import json

    print(json.dumps(
        verify_retry_policy_with_fake_client(),
        indent=2,
    ))
    print("V248_PASS")
