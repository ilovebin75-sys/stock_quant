#!/usr/bin/env python3
"""Create a BLOCKED QQQM-only initial ledger from a user-confirmed fill. No broker calls/orders."""
import argparse
import datetime as dt
import json
import os
from pathlib import Path


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--confirm-fill', action='store_true', help='Confirm QQQM BUY 1 @ 276.7300 from 20261105 read-only fill')
    ap.add_argument('--output', default='qqqm_state/initial_ledger.json')
    args = ap.parse_args()
    if not args.confirm_fill:
        ap.error('Required: --confirm-fill')
    p = Path(args.output)
    if p.exists():
        print('BLOCKED: existing ledger will not be overwritten:', p)
        return 2
    p.parent.mkdir(parents=True, exist_ok=True)
    state = {
        'schema_version': 1,
        'symbol': 'QQQM',
        'profile': 'quant_bin',
        'mode': 'real',
        'execution_enabled': False,
        'execution_approved': False,
        'status': 'BLOCKED_PENDING_BROKER_RECONCILIATION',
        'seed_fill': {
            'query_date': '20261105',
            'side': 'BUY',
            'quantity': 1,
            'unit_price_usd': '276.7300',
            'order_status': '체결완료',
            'remaining_order_quantity': 0,
            'broker_order_id': None,
            'note': 'Confirmed by user-supplied read-only broker output; not an independent broker reconciliation.'
        },
        'strategy_shares_provisional': 1,
        'strategy_cost_basis_usd_provisional': '276.7300',
        'cycle_day': None,
        'cycle_start_date': None,
        'cycle_start_rule': 'First actual authorized live automation trading day',
        'unverified': [
            'current holdings/settlement qty=0 vs poss_qty=1',
            'all open orders',
            'other fills and duplicate orders',
            'live ask/bid and fees',
            'USD buying power for at least one QQQM share',
            'EMA20/EMA60 latest complete daily bars',
            'broker order/fill idempotency'
        ],
        'created_utc': dt.datetime.now(dt.timezone.utc).isoformat(),
    }
    fd = os.open(str(p), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(state, f, indent=2, ensure_ascii=False)
            f.write('\n')
            f.flush()
            os.fsync(f.fileno())
    except Exception:
        p.unlink(missing_ok=True)
        raise
    print('CREATED:', p)
    print('QQQM SEED: BUY 1 @ $276.7300 (provisional strategy ledger)')
    print('CYCLE DAY: NOT STARTED')
    print('EXECUTION: BLOCKED; NO BROKER CALLS OR ORDERS')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
