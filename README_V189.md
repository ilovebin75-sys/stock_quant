# V189 — US equity session audit (read-only)

Uses installed exchange_calendars XNYS calendar and zoneinfo for regular session / holiday / early-close assessment. This is **not broker LOC cutoff authentication**. All actual order submission remains disabled; no strategy databases are written.

Run:
```
cd ~/stock_quant
/Users/dbseo/.local/share/uv/tools/kwcli/bin/python -B qqqm_live_integration/session_gate_v189.py --capture-v189
```

Requires `exchange_calendars` in the Python environment. For any missing dependency or failed live read-only capture, outputs blocked. Broker LOC cutoff, quote timezone, settled cash provenance, ACK and execution-level fills remain unauthenticated. Do not use `--confirm`.
