# V192 — Historical cross-API reconciliation (offline, no orders)

`cross_api_reconcile_v192.py` compares previously saved **raw JSON** responses from `ust21180` (orders-by-period) and `ust21150` (order-fills-daily) for historical order `000042873`. It does not call Kiwoom, change production databases, or send orders. Do not treat this historical reconciliation as authentication of new-order ACK, execution-level fills, LOC cutoff, or settled cash.

Save the two CLI JSON results in local files `orders_v192.json` and `fills_v192.json`, then run:

```bash
cd ~/stock_quant
/Users/dbseo/.local/share/uv/tools/kwcli/bin/python -B qqqm_live_integration/cross_api_reconcile_v192.py --orders-json orders_v192.json --fills-json fills_v192.json
```

Both files must contain the exact raw JSON object (without echo headings). The script fails closed on discrepancies. Test:

```bash
/Users/dbseo/.local/share/uv/tools/kwcli/bin/python -B -m unittest discover -s qqqm_live_integration -p 'test_cross_api_reconcile_v192.py' -v
```
