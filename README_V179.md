# V179: Isolated ACK evidence and durable intent correlation

Run from `~/stock_quant`:

```
/Users/dbseo/.local/share/uv/tools/kwcli/bin/python -B qqqm_live_integration/ack_journal_rehearsal_v179.py --rehearse-ack-journal-v179
```

This is **offline only**. All writes use a temporary SQLite database. Existing real journal, ledger, and checkpoint are not opened. A plausible ACK is **not authenticated** and cannot authorize a live order. The module deliberately leaves reserved intents in UNKNOWN and blocks retries. No `--confirm`, broker transport, or live trading functionality exists in this module.
