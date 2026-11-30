"""예산 부족으로 매수가 건너뛰어졌을 때 아침 리포트에 ⚠ 주의로 나오는지."""
import json
import unittest

from qt.report import skip_lines


class BudgetWarningTests(unittest.TestCase):
    def skip(self, reason="SKIPPED_BUDGET_BELOW_ONE_SHARE"):
        return {"trading_day": "20261124", "slot": "A", "reason": reason, "side": "BUY", "qty": 0, "order_type": "LOC",
                "price": "216.60", "detail": json.dumps({"one_share_krw": "303240", "budget_krw": "250000"})}

    def test_budget_skip_is_marked_with_warning_and_hint(self):
        txt = "\n".join(skip_lines([self.skip()], []))
        self.assertIn("[⚠ 주문이 나가지 못한 건]", txt)
        self.assertIn("  ⚠ 20261124 매수 A LOC", txt)
        self.assertIn("1주도 살 수 없어", txt)
        self.assertIn("1주 약 ₩303,240 > 예산 ₩250,000", txt)
        self.assertIn("⚠ 주의: 1주 가격이 매수 예산보다 비싸", txt)
        self.assertIn("set_budget_pro.py", txt)

    def test_other_skips_have_no_budget_warning(self):
        txt = "\n".join(skip_lines([self.skip("SKIPPED_OVER_NOTIONAL_CAP")], []))
        self.assertNotIn("1주 가격이 매수 예산보다 비싸", txt)

    def test_no_skips_no_lines(self):
        self.assertEqual(skip_lines([], []), [])


if __name__ == "__main__":
    unittest.main()
