import unittest
from pretrade_evidence_v190 import check

BASE={'capture_ended_new_york':'2026-11-10T15:56:40-05:00',
      'cash_d0_date':'20261110','cash_d0_usd':'25.430',
      'quote_date':'20261110','quote_ask_usd':'277.9700',
      'blocking_reasons':[]}
class TestV190(unittest.TestCase):
    def test_low_cash_blocks(self):
        o=check(BASE); self.assertIn('D0_CASH_BELOW_ONE_SHARE_ASK',o['blocking_reasons'])
        self.assertFalse(o['safe_to_enable_live_orders'])
    def test_stale_quote_date(self):
        o=check({**BASE,'quote_date':'20261109'})
        self.assertIn('QUOTE_DATE_NOT_CAPTURE_DATE',o['blocking_reasons'])
    def test_stale_cash_date(self):
        o=check({**BASE,'cash_d0_date':'20261109'})
        self.assertIn('CASH_D0_DATE_NOT_CAPTURE_DATE',o['blocking_reasons'])
    def test_sufficient_cash_does_not_override_authentication(self):
        o=check({**BASE,'cash_d0_usd':'1000'})
        self.assertFalse(o['safe_to_enable_live_orders'])
        self.assertIn('SETTLED_CASH_PROVENANCE_UNAUTHENTICATED',o['blocking_reasons'])
    def test_invalid_ask(self):
        o=check({**BASE,'quote_ask_usd':'NaN'})
        self.assertIn('INVALID_CASH_OR_ASK',o['blocking_reasons'])
    def test_no_orders(self):
        o=check(BASE); self.assertEqual(o['broker_orders_sent'],0)
        self.assertFalse(o['broker_ack_authenticated'])
if __name__=='__main__': unittest.main()
