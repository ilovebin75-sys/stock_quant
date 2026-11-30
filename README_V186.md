# V186 offline integrated pretrade safety audit

Adds `loc_preflight_v186.py` and sanitized historical fixtures from the user's four account/quote/LOC dry-run outputs. It does **not** call Kiwoom or enable orders. The 571758 no-open-orders response is represented as a **manually normalized fixture**; CLI stderr is not authenticated automatically. The code rejects any other response. `bid_tm` timezone and freshness, actual settled cash, LOC cutoff, new-order ACK, and execution-level fills remain unverified; `safe_to_enable_live_orders` always false.

Run:

```bash
cd ~/stock_quant
/Users/dbseo/.local/share/uv/tools/kwcli/bin/python -B qqqm_live_integration/loc_preflight_v186.py --audit-v186 --input qqqm_live_integration/fixture_preflight_v186.json
/Users/dbseo/.local/share/uv/tools/kwcli/bin/python -B qqqm_live_integration/test_loc_preflight_v186.py
```

Do not add `--confirm` to any order. Never rerun bootstrap, replace/delete real SQLite, or infer settled cash from the $894.01 orderable balance.
