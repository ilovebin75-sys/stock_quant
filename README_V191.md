# V191 read-only broker evidence matrix

Adds `qqqm_live_integration/evidence_gate_v191.py`. It reuses the V190 live read-only account/quote/open-orders capture, checks date consistency and one-share D0 cash sufficiency, and explicitly reports six **unverified** external broker evidences. It cannot authenticate broker LOC cutoff, settlement status, quote clock, order ACK, or execution IDs by itself. It NEVER calls an order endpoint or modifies production DB.

Run:

```bash
cd ~/stock_quant
/Users/dbseo/.local/share/uv/tools/kwcli/bin/python -B qqqm_live_integration/evidence_gate_v191.py --capture-v191
```

Status `V191_LIVE_READONLY_EVIDENCE_MATRIX_COMPLETED` means **audit completed, not permission to trade**. `safe_to_enable_live_orders` is always false. Confirm official broker LOC cutoff and broker settlement field definitions independently before any authorization.
