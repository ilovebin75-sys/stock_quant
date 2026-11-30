# QQQM V178 — live broker read-only reconciliation

V178 adds `qqqm_live_integration/live_readonly_reconcile_v178.py` and tests.

- Invokes ONLY four hardcoded `kiwoomcli overseas accounts` query commands; NEVER sends orders.
- Checks historical initial QQQM order `000042873`, 1 share at $276.73, and current open orders.
- Broker error `571758` is treated as empty ONLY for the `open-orders` endpoint.
- Blocks on other QQQM activity, broker errors, malformed JSON, or inconsistencies.
- Does not touch real strategy ledger, journal, or checkpoint.
- No authenticated new-order ACK, execution-level partial-fill recovery, settled cash, quote or LOC cutoff validation. Live orders remain disabled.

## Run

```bash
cd ~/stock_quant
unzip -o ~/Downloads/qqqm_live_v178.zip -d .
/Users/dbseo/.local/share/uv/tools/kwcli/bin/python -B qqqm_live_integration/live_readonly_reconcile_v178.py --audit-live-readonly-v178 --to 20261111
```

Set `--to` to the current New York trading date (`YYYYMMDD`) when running later. If any QQQM activity beyond the initial order has occurred, this conservative version will BLOCK pending attribution.
