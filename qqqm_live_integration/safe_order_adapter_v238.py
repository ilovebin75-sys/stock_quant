"""
QQQM V238 — Fail-closed order adapter.

No Kiwoom connection.
No HTTP requests.
No live order transmission.
"""

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class OrderResult:
    status: str
    reason: str
    broker_order_no: str | None
    live_order_sent: bool
    retry_allowed: bool


class SafeOrderAdapter:
    LIVE_ORDERS_ENABLED = False

    def __init__(self):
        self.attempts = 0

    def submit(
        self,
        *,
        symbol: str,
        side: str,
        qty: int,
        order_type: str,
        price: Any = None,
        intent_key: str | None = None,
    ) -> OrderResult:

        self.attempts += 1

        if symbol != "QQQM":
            reason = "SYMBOL_NOT_ALLOWED"
        elif side not in ("BUY", "SELL"):
            reason = "INVALID_SIDE"
        elif type(qty) is not int or qty < 1:
            reason = "INVALID_QUANTITY"
        elif not intent_key:
            reason = "MISSING_DURABLE_INTENT"
        else:
            reason = "LIVE_ORDERS_DISABLED"

        return OrderResult(
            status="BLOCKED",
            reason=reason,
            broker_order_no=None,
            live_order_sent=False,
            retry_allowed=False,
        )


def audit():
    adapter = SafeOrderAdapter()

    result = adapter.submit(
        symbol="QQQM",
        side="BUY",
        qty=1,
        order_type="LOC",
        price="300.00",
        intent_key="OFFLINE_TEST_ONLY",
    )

    assert result.status == "BLOCKED"
    assert result.reason == "LIVE_ORDERS_DISABLED"
    assert result.broker_order_no is None
    assert result.live_order_sent is False
    assert result.retry_allowed is False
    assert adapter.attempts == 1

    print("V238_SAFE_ADAPTER_PASS")
    print("STATUS:", result.status)
    print("REASON:", result.reason)
    print("BROKER_ORDERS_SENT: 0")
    print("AUTO_RETRY_ALLOWED: FALSE")
    print("LIVE_ORDERS_ENABLED: FALSE")


if __name__ == "__main__":
    audit()
