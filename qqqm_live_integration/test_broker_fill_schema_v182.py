import copy
import json
import unittest
from pathlib import Path
from broker_fill_schema_v182 import audit, BrokerFillBlocked

BASE=json.loads((Path(__file__).parent/'fixture_historical_fill_v182.json').read_text())

class TestV182(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(audit(copy.deepcopy(BASE))['status'],'V182_HISTORICAL_BROKER_FILL_SCHEMA_READ_ONLY_VERIFIED')
    def test_mutations_fail(self):
        for key,value in [('ord_no','OTHER'),('stk_cd','TSLA'),('slby_tp_nm','매도'),('comm_ord_tp_nm','OTHER'),('ord_qty','2'),('cntr_qty','0'),('ord_remnq','1'),('cncl_qty','1'),('cntr_uv','300'),('ord_stat_nm','접수')]:
            with self.subTest(key=key):
                p=copy.deepcopy(BASE);p['result_list'][0][key]=value
                with self.assertRaises(BrokerFillBlocked):audit(p)
    def test_duplicate_rejected(self):
        p=copy.deepcopy(BASE);p['result_list'].append(copy.deepcopy(p['result_list'][0]))
        with self.assertRaises(BrokerFillBlocked):audit(p)
    def test_bad_api_rejected(self):
        p=copy.deepcopy(BASE);p['return_code']=1
        with self.assertRaises(BrokerFillBlocked):audit(p)
if __name__=='__main__':unittest.main()
