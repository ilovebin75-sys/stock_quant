import unittest
from unittest.mock import patch
from checkpoint_rehearsal_v169 import audit

class V169Tests(unittest.TestCase):
    @patch('checkpoint_rehearsal_v169.verify_v168')
    def test_v168_blocks(self,verify):
        verify.return_value={'status':'V168_PREBOOTSTRAP_READ_ONLY_BLOCKED','blocking_reasons':['REAL_CHECKPOINT_ALREADY_EXISTS']}
        result=audit('/unused','/unused')
        self.assertEqual(result['status'],'V169_ISOLATED_CHECKPOINT_REHEARSAL_BLOCKED')
        self.assertEqual(result['broker_orders_sent'],0)
        self.assertFalse(result['real_checkpoint_written'])
    @patch('checkpoint_rehearsal_v169.rehearsal_v164')
    @patch('checkpoint_rehearsal_v169.verify_v168')
    def test_success(self,verify,rehearsal):
        verify.return_value={'status':'V168_PREBOOTSTRAP_READ_ONLY_VERIFIED','blocking_reasons':[]}
        rehearsal.return_value={'status':'V164_DISPOSABLE_INITIAL_BOOTSTRAP_RESTART_REHEARSAL_PASSED','temporary_database_cleaned':True}
        result=audit('/unused','/unused')
        self.assertTrue(result['isolated_bootstrap_verified'])
        self.assertFalse(result['safe_to_enable_live_orders'])
        self.assertFalse(result['real_checkpoint_written'])
    @patch('checkpoint_rehearsal_v169.rehearsal_v164',side_effect=ValueError('TEST_FAILURE'))
    @patch('checkpoint_rehearsal_v169.verify_v168')
    def test_rehearsal_failure(self,verify,rehearsal):
        verify.return_value={'status':'V168_PREBOOTSTRAP_READ_ONLY_VERIFIED','blocking_reasons':[]}
        result=audit('/unused','/unused')
        self.assertTrue(result['blocking_reasons'])
        self.assertFalse(result['real_checkpoint_written'])
if __name__=='__main__':unittest.main()
