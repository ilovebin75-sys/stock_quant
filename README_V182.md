V182 — Historical Kiwoom QQQM fill schema validation

This version adds a strict read-only validator for the historical order 000042873.
No broker connection, no order transport, no production SQLite writes.
It uses a sanitized historical response fixture and V160 cumulative replay.

Run from ~/stock_quant:
/Users/dbseo/.local/share/uv/tools/kwcli/bin/python -B qqqm_live_integration/broker_fill_schema_v182.py --audit-v182 --input qqqm_live_integration/fixture_historical_fill_v182.json

Optional: save a redacted real JSON response to a local file and pass --input PATH.
Never include account credentials or tokens in shared output.

IMPORTANT: historical filled order != new order ACK authentication.
No execution-level fill ID or actual partial fill is established.
Do not enable live orders or rerun checkpoint initialization.
