# V188 read-only fail-closed integration

Run from `~/stock_quant` after unzipping:

```bash
/Users/dbseo/.local/share/uv/tools/kwcli/bin/python -B qqqm_live_integration/live_gate_v188.py --capture-v188
```

Reads Kiwoom cash, cash-detail, QQQM orderbook and ALL open orders. Does not submit orders or touch operational DB. Treats the exact 571758 no-open-orders response as no open orders; all other errors fail closed. Checks D0 USD against 1-share ask **only as a negative blocker**, not as proof of settled cash or LOC affordability. Quote timestamp semantics, US market holiday calendar, broker LOC cutoff, new-order ACK and execution-level fills remain unauthenticated. `safe_to_enable_live_orders` is always false. No `--confirm` in this code.
