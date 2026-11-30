import unittest
from evidence_gate_v191 import audit, REQUIRED

BASE = {
 'capture_ended_new_york':'2026-11-10T15:58:58-05:00',
 'cash_d0_date':'20261110','cash_d0_usd':'25.430',
 'quote_date':'20261110','quote_ask_usd':'277.9000',
 'blocking_reasons':[], 'open_orders_status':'NO_OPEN_ORDERS_REPORTED'
}
class TestV191(unittest.TestCase):
 def test_all_evidence_unauthenticated(self):
  x=audit(BASE)
  self.assertEqual(set(x['required_authenticated_evidence']),set(REQUIRED))
  self.assertFalse(x['safe_to_enable_live_orders'])
  self.assertTrue(all(not e['authenticated'] for e in x['required_authenticated_evidence'].values()))
 def test_cash_shortage(self):
  self.assertIn('INSUFFICIENT_D0_CASH_FOR_ONE_SHARE',audit(BASE)['blocking_reasons'])
 def test_date_mismatch(self):
  self.assertIn('QUOTE_DATE_MISMATCH',audit({**BASE,'quote_date':'20261109'})['blocking_reasons'])
 def test_invalid_cash(self):
  self.assertIn('EVIDENCE_INPUT_INVALID',audit({**BASE,'cash_d0_usd':'oops'})['blocking_reasons'])
 def test_no_orders_or_writes(self):
  x=audit(BASE)
  self.assertEqual(x['broker_orders_sent'],0)
  self.assertFalse(x['real_journal_written'])
  self.assertFalse(x['real_checkpoint_written'])
if __name__=='__main__': unittest.main()
