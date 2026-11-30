# QQQM V174 — isolated request-to-journal key bridge

This is a **non-trading** patch. It never connects to Kiwoom, never transmits orders, and never opens production databases. It maps a V172 request SHA-256 to the legacy V144 journal slot key in a temporary SQLite database, checks canonical request integrity, blocks changed-price same-slot remapping, and rehearses restart persistence.

Run from `~/stock_quant`:

```bash
/Users/dbseo/.local/share/uv/tools/kwcli/bin/python -B qqqm_live_integration/intent_bridge_v174.py --rehearse-intent-bridge-v174
```

Do not run earlier V168–V170 bootstrap commands again. Do not use `--confirm` for real orders. Existing checkpoint, real journal, and real strategy ledger must remain untouched.

The bridge does not authenticate broker ACKs, verify executions, verify settled cash, or establish LOC acceptance/cutoff. Live orders remain disabled.
