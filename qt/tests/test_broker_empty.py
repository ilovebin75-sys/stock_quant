"""키움 주문내역 '조회내역 없음' 처리 테스트 (네트워크 없음)."""
import unittest

from qt.core.broker import KiwoomIO, is_confirmed_empty_history
from qt.core.common import Blocked


class APIError(Exception):
    pass


class FakeClient:
    def __init__(self, exc):
        self.exc = exc

    def iterate_pages(self, **kw):
        raise self.exc
        yield  # noqa


class St:
    symbol, history_start = "TQQQ", "20261123"


def io_with(exc):
    io = KiwoomIO.__new__(KiwoomIO)
    io.client = FakeClient(exc)
    return io


class EmptyHistory(unittest.TestCase):
    MSG = "키움 API 오류 (20): [2000](571758:조회내역이 없습니다.)"

    def test_helper(self):
        self.assertTrue(is_confirmed_empty_history(APIError(self.MSG)))
        self.assertFalse(is_confirmed_empty_history(APIError("키움 API 오류 (20): [2000](571758:다른 오류)")))
        self.assertFalse(is_confirmed_empty_history(APIError("조회내역이 없습니다")))

    def test_empty_returns_no_rows(self):
        self.assertEqual(io_with(APIError(self.MSG)).orders(St()), [])

    def test_other_errors_still_raise(self):
        with self.assertRaises(APIError):
            io_with(APIError("키움 API 오류 (20): [1999](토큰 만료)")).orders(St())


if __name__ == "__main__":
    unittest.main()
