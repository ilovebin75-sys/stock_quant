import unittest
from broker_orderable_v155 import parse,audit
from decimal import Decimal

S={'return_code':0,'stk_profa_rt':'100%','profa_rt':'100%','aplc_rt':'100%',
'ord_alowq_100':'000000000003','ord_alowa_100':'894.01','ord_alowa':'25.43',
'fc_entra':'25.43','pred_rebuy_alowa_100':'868.58'}
class TestV155(unittest.TestCase):
 def test_real_schema(self):
  r=parse(S,Decimal('275.73')); self.assertEqual(r['orderable_qty_100'],3); self.assertTrue(r['margin_100_percent_verified']); self.assertFalse(r['buy_eligibility_verified']); self.assertFalse(r['settled_cash_one_share_sufficient'])
 def test_missing_rate_blocks(self):
  r=parse({**S,'aplc_rt':'50%'},Decimal('275.73')); self.assertFalse(r['orderable_qty_100_verified'])
 def test_invalid_qty_blocks(self):
  r=parse({**S,'ord_alowq_100':'1.5'},Decimal('275.73')); self.assertFalse(r['orderable_qty_100_verified'])
 def test_error_blocks(self):
  self.assertFalse(parse({'return_code':-1},Decimal('275.73'))['query_success'])
 def test_two_read_only_queries(self):
  seen=[]
  def fake(args):
   seen.append(args);return S,None
  out=audit(fake,{'strategy_average_cost_usd':'276.73'}, {'quote':{'last_price_magnitude_usd':'279.52'}})
  self.assertEqual(len(seen),2);self.assertEqual(seen[0][-1],'275.73');self.assertEqual(seen[1][-1],'307.47')
  self.assertTrue(all('orderable-quantity' in x for x in seen));self.assertFalse(out['live_order_eligible'])
 def test_missing_price_fails_closed(self):
  out=audit(lambda args:(S,None),{},{});self.assertFalse(out['all_queries_succeeded'])
if __name__=='__main__':unittest.main()
