# V190 read-only pretrade evidence gate

Extends V189. Reuses real account cash, quote and open-order read-only queries. Checks D0 and quote dates against capture NY date, detects D0 cash below 1-share ask, and **always** blocks trading while settlement provenance, quote timestamp, broker LOC cutoff, new-order ACK, and execution-level fill identity remain unauthenticated. No order API calls; no production DB writes.

Run from ~/stock_quant after extracting ZIP:

```
/Users/dbseo/.local/share/uv/tools/kwcli/bin/python -B qqqm_live_integration/pretrade_evidence_v190.py --capture-v190
```

Output `V190_LIVE_READONLY_EVIDENCE_AUDIT_COMPLETED` means capture/audit ran, **not** approval to trade. Broker LOC cutoff is NOT verified. Never append `--confirm` to any order command without explicit authorization and completed safety checks.
