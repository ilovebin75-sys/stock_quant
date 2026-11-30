# QQQM V181 — isolated partial-fill restart verification

Run from `~/stock_quant`:

```bash
/Users/dbseo/.local/share/uv/tools/kwcli/bin/python -B qqqm_live_integration/partial_restart_v181.py --rehearse-partial-restart-v181
```

All synthetic orders use `SIM_V181_001`. This program uses only a temporary SQLite file, makes no broker calls, never changes the real strategy ledger, journal or checkpoint, and does not authorize live trading. Cumulative order snapshots are NOT execution-level fill events. Real fill IDs and authentic ACK remain unverified.
