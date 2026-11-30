import unittest
from partial_restart_v181 import run
class V181Tests(unittest.TestCase):
    def test_isolated_partial_restart(self):
        r=run()
        self.assertEqual(r['status'],'V181_ISOLATED_PARTIAL_FILL_RESTART_VERIFIED')
        self.assertFalse(r['safe_to_enable_live_orders'])
        self.assertEqual(len(r['invalid_snapshots_blocked']),6)
if __name__=='__main__': unittest.main()
