# V187 live read-only cash and quote snapshot

This program invokes ONLY three documented Kiwoom **read-only** commands (`cash`, `cash-detail`, `orderbooks list`) under `quant_bin`, records UTC capture boundaries, and evaluates the date fields in America/New_York. It never submits an order, reads or writes strategy SQLite, or asserts quote freshness from the ambiguous `bid_tm` field. The output includes no account numbers. The 25-second per-command timeout can cause an incomplete result. **Do not treat a successful snapshot as permission to trade.**

Run:

```bash
cd ~/stock_quant
/Users/dbseo/.local/share/uv/tools/kwcli/bin/python -B qqqm_live_integration/live_readonly_capture_v187.py --capture-v187
/Users/dbseo/.local/share/uv/tools/kwcli/bin/python -B qqqm_live_integration/test_live_readonly_capture_v187.py
```

The output always has `safe_to_enable_live_orders=false`. Remaining blockers: settlement provenance, quote timestamp semantics, official LOC cutoff, new-order ACK, execution-level fills.
