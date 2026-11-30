#!/usr/bin/env python3
"""V178: read-only broker CLI reconciliation. Never invokes an order command.

Only four hardcoded overseas accounts queries are permitted. Fail closed on all
unexpected responses, pagination errors, malformed JSON, or broker outages.
"""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

from broker_reconcile_v177 import reconcile

ERROR_NO_OPEN = re.compile(r'571758\s*:\s*해당\s*계좌의\s*미체결내역이\s*없습니다')


def run_readonly(cli, subcommand, flags, timeout):
    if subcommand not in {'orders-by-period', 'order-fills-daily', 'order-fills-today', 'open-orders'}:
        raise ValueError('UNAPPROVED_COMMAND')
    command = [cli, 'overseas', 'accounts', subcommand, *flags,
               '--profile', 'quant_bin', '--format', 'json', '--pages', '0']
    if any(x == '--confirm' for x in command):
        raise ValueError('ORDER_CONFIRM_FORBIDDEN')
    try:
        process = subprocess.run(command, text=True, capture_output=True,
                                 timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError('BROKER_QUERY_UNAVAILABLE_' + subcommand) from exc
    if process.returncode != 0:
        if subcommand == 'open-orders' and ERROR_NO_OPEN.search(process.stderr + '\n' + process.stdout):
            return {'return_code': 0, 'result_list': [], 'v178_no_open_orders_code': 571758}
        raise ValueError('BROKER_QUERY_FAILED_' + subcommand)
    try:
        response = json.loads(process.stdout)
    except json.JSONDecodeError as exc:
        raise ValueError('BROKER_NON_JSON_' + subcommand) from exc
    if not isinstance(response, dict) or response.get('return_code') != 0 or not isinstance(response.get('result_list'), list):
        raise ValueError('BROKER_INVALID_RESPONSE_' + subcommand)
    return response


def audit(cli, timeout, historical_date, end_date):
    output = {'status': 'V178_LIVE_READ_ONLY_RECONCILIATION_BLOCKED', 'blocking_reasons': [],
              'live_broker_queries_completed': False, 'broker_orders_sent': 0,
              'real_journal_written': False, 'real_checkpoint_written': False,
              'broker_ack_authenticated': False, 'execution_level_fills_verified': False,
              'settled_cash_verified': False, 'fresh_executable_quote_verified': False,
              'loc_cutoff_verified': False, 'live_orders_enabled': False,
              'safe_to_enable_live_orders': False}
    try:
        if not re.fullmatch(r'20\d{6}', end_date) or end_date < historical_date:
            raise ValueError('INVALID_END_DATE')
        common = ['--exchange', 'NASDAQ', '--code', 'QQQM']
        payload = {
            'orders_by_period': run_readonly(cli, 'orders-by-period',
                ['--from', historical_date, '--to', end_date, *common], timeout),
            'order_fills_daily': run_readonly(cli, 'order-fills-daily',
                ['--date', historical_date, '--order', 'order-asc', '--side', 'all',
                 '--from-order-id', '000042873', *common], timeout),
            'order_fills_today': run_readonly(cli, 'order-fills-today', common, timeout),
            'open_orders': run_readonly(cli, 'open-orders', common, timeout)
        }
        output['live_broker_queries_completed'] = True
        result = reconcile(payload)
        if result['blocking_reasons']:
            output['blocking_reasons'] = result['blocking_reasons']
        else:
            # V177 verifies the initial order but cannot attribute other new orders
            # to the local strategy. Require no other QQQM orders in the window.
            extra = [r for r in payload['orders_by_period']['result_list']
                     if not isinstance(r, dict) or r.get('ord_no') != '000042873']
            if extra or payload['order_fills_today']['result_list']:
                raise ValueError('ADDITIONAL_QQQM_ACTIVITY_REQUIRES_MANUAL_RECONCILIATION')
            output['historical_initial_position_verified'] = True
            output['open_orders_absent_verified'] = True
            output['status'] = 'V178_LIVE_READ_ONLY_RECONCILIATION_VERIFIED'
    except (ValueError, KeyError, TypeError) as exc:
        output['blocking_reasons'].append(str(exc))
    output['next_required'] = ('Authenticated new-order ACK, journal correlation, execution-level partial fills, '
                               'settled cash, executable quote, LOC acceptance/cutoff')
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--audit-live-readonly-v178', action='store_true', required=True)
    parser.add_argument('--cli', default='kiwoomcli')
    parser.add_argument('--timeout', type=int, default=30)
    parser.add_argument('--to', default='20261111', help='YYYYMMDD; set to current NY trade date')
    args = parser.parse_args()
    if not 1 <= args.timeout <= 120:
        parser.error('timeout must be between 1 and 120')
    result = audit(args.cli, args.timeout, '20261105', args.to)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    sys.exit(0 if result['status'] == 'V178_LIVE_READ_ONLY_RECONCILIATION_VERIFIED' else 2)


if __name__ == '__main__':
    main()
