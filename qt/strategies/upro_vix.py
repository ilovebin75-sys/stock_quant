"""UPRO VIX 분할매수 전략 — 규칙은 SSO VIX 분할매수(sso_vix.py)와 완전히 같고 종목만 UPRO(ProShares UltraPro S&P500, 3배).
폐장 30분 전~10분 전(15:30~15:50 NY) VIX 현재값 기준: 20/25/30 이상에서 단계별 1회 100만원어치 매수(하루 최대 100만원, 같은 날 여러 단계 도달 시 모두 소진),
15 이하이면 보유 전량 매도. 자세한 규칙과 설정(params)은 sso_vix.py 와 같다. 주문 슬롯(T1~T3, X)과 단계 기록은 전략 id(upro_vix)별로 따로 관리된다."""
from .sso_vix import Strategy as _SsoVix


class Strategy(_SsoVix):
    label = "UPRO_VIX"
