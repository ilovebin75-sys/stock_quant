import unittest
from session_gate_v189 import calendar_audit, evaluate_v189

class SessionTests(unittest.TestCase):
    def test_regular_day(self):
        x=calendar_audit('2026-11-10T15:54:10-05:00')
        self.assertTrue(x['is_us_equity_trading_day'])
        self.assertTrue(x['is_regular_session_at_capture'])
        self.assertTrue(x['loc_1530_before_market_close'])
    def test_thanksgiving(self):
        x=calendar_audit('2026-11-26T12:00:00-05:00')
        self.assertFalse(x['is_us_equity_trading_day'])
    def test_early_close(self):
        x=calendar_audit('2026-11-27T13:30:00-05:00')
        self.assertTrue(x['early_close'])
        self.assertFalse(x['is_regular_session_at_capture'])
        self.assertFalse(x['loc_1530_before_market_close'])
    def test_dst(self):
        x=calendar_audit('2026-07-06T15:35:00-04:00')
        self.assertTrue(x['is_regular_session_at_capture'])
    def test_fail_closed(self):
        x=evaluate_v189({'capture_ended_new_york':'2026-11-10T15:54:10-05:00',
                         'blocking_reasons':['US_MARKET_CALENDAR_NOT_AUTHENTICATED']})
        self.assertFalse(x['safe_to_enable_live_orders'])
        self.assertIn('BROKER_LOC_CUTOFF_NOT_AUTHENTICATED',x['blocking_reasons'])
        self.assertNotIn('US_MARKET_CALENDAR_NOT_AUTHENTICATED',x['blocking_reasons'])
    def test_no_naive(self):
        with self.assertRaises(ValueError):calendar_audit('2026-11-10T15:00:00')
if __name__=='__main__':unittest.main()
