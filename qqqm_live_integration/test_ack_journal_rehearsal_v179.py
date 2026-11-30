import unittest
from ack_journal_rehearsal_v179 import run
class V179Tests(unittest.TestCase):
    def test_isolated_rehearsal(self):
        out=run()
        self.assertEqual(out['status'],'V179_ISOLATED_ACK_JOURNAL_CORRELATION_VERIFIED')
        self.assertFalse(out['safe_to_enable_live_orders'])
        self.assertTrue(out['duplicate_ack_blocked'])
if __name__=='__main__': unittest.main()
