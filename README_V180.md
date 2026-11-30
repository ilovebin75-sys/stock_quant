# QQQM V180 — isolated ACK/broker correlation rehearsal

No broker calls. No production SQLite writes. No live order permission.

Run from ~/stock_quant:

    /Users/dbseo/.local/share/uv/tools/kwcli/bin/python -B qqqm_live_integration/ack_reconcile_v180.py --rehearse-ack-reconcile-v180

This test uses synthetic broker rows. Even matching rows do NOT authenticate the original order-transport ACK. The existing initial position order 000042873 is explicitly rejected as evidence of a new order ACK. Unknown intents remain UNKNOWN and must not be automatically retried. Never reinitialize the V170 production checkpoint.
