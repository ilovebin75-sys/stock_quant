import json
import unittest
from pathlib import Path
from unittest.mock import patch
from live_readonly_reconcile_v178 import audit, run_readonly

FIXTURE = json.loads((Path(__file__).with_name('fixtures_v177')/'historical_qqqm.json').read_text())

class Tests(unittest.TestCase):
    def test_valid_broker_snapshots(self):
        with patch('live_readonly_reconcile_v178.run_readonly', side_effect=[FIXTURE[k] for k in ('orders_by_period','order_fills_daily','order_fills_today','open_orders')]):
            r = audit('cli', 5, '20261105', '20261111')
        self.assertEqual(r['status'], 'V178_LIVE_READ_ONLY_RECONCILIATION_VERIFIED')
        self.assertFalse(r['safe_to_enable_live_orders'])
    def test_broker_error_blocks(self):
        with patch('live_readonly_reconcile_v178.run_readonly', side_effect=ValueError('BROKER_DOWN')):
            self.assertTrue(audit('cli', 5, '20261105', '20261111')['blocking_reasons'])
    def test_other_order_blocks(self):
        data = json.loads(json.dumps(FIXTURE))
        data['orders_by_period']['result_list'].append({**data['orders_by_period']['result_list'][0], 'ord_no': 'OTHER'})
        with patch('live_readonly_reconcile_v178.run_readonly', side_effect=[data[k] for k in ('orders_by_period','order_fills_daily','order_fills_today','open_orders')]):
            self.assertTrue(audit('cli', 5, '20261105', '20261111')['blocking_reasons'])
    def test_no_order_command_allowed(self):
        with self.assertRaises(ValueError): run_readonly('cli','buy',[],5)
    def test_571758_only_for_open_orders(self):
        from subprocess import CompletedProcess
        error = CompletedProcess([], 1, '', '키움 API 오류 (20): [2000](571758:해당 계좌의미체결내역이 없습니다.)')
        with patch('live_readonly_reconcile_v178.subprocess.run', return_value=error):
            self.assertEqual(run_readonly('cli','open-orders',[],5)['result_list'], [])
            with self.assertRaises(ValueError): run_readonly('cli','order-fills-today',[],5)

if __name__=='__main__': unittest.main()
