import unittest
from unittest.mock import patch
from broker_capacity_v154 import cash_reference, audit
class CapacityTests(unittest.TestCase):
    def test_real_snapshot_conservative_reference(self):
        x=cash_reference({'usd_deposit_reported':'25.43','usd_payment_allowed_reported':'25.43','usd_orderable_reported':'894.01'}, {'last_price_magnitude_usd':'278.4900'})
        self.assertEqual(x['cash_only_reference_usd'],'25.43')
        self.assertTrue(x['reference_cash_less_than_last_price'])
        self.assertFalse(x['buy_eligibility_verified'])
    def test_missing_values_fail_closed(self):
        x=cash_reference({'usd_orderable_reported':'894.01'},{'last_price_magnitude_usd':'278.49'})
        self.assertIsNone(x['cash_only_reference_usd'])
        self.assertFalse(x['margin_100_percent_verified'])
    def test_invalid_values_fail_closed(self):
        x=cash_reference({'usd_deposit_reported':'NaN','usd_payment_allowed_reported':'-10'}, {'last_price_magnitude_usd':'0'})
        self.assertIsNone(x['reference_cash_less_than_last_price'])
    @patch('broker_capacity_v154.cli_capabilities',return_value={'help_query_success':False})
    def test_never_enables_orders(self,_):
        x=audit({'cash':{},'quote':{}})
        self.assertFalse(x['live_order_eligible'])
        self.assertEqual(x['broker_orders_sent'],0)
if __name__=='__main__':unittest.main()
