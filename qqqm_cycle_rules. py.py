#!/usr/bin/env python3
"""QQQM strategy rule engine. Pure calculations; no broker connectivity or orders."""
from dataclasses import dataclass
from decimal import Decimal, ROUND_FLOOR


def D(value):
    d = Decimal(str(value))
    if not d.is_finite():
        raise ValueError('Nonfinite value')
    return d


@dataclass(frozen=True)
class Decision:
    action: str
    shares: int
    reason: str
    next_cycle: bool = False


def decide(*, shares, avg_cost, price, last_close, ema20, ema60,
           cycle_day, bought_a_today=False, bought_b_today=False,
           sold_today=False, buying_power=None):
    """Planning only. Inputs must be externally verified, no live execution."""
    if type(shares) is not int or shares < 0:
        raise ValueError('Invalid strategy shares')
    if type(cycle_day) is not int or not 1 <= cycle_day <= 40:
        raise ValueError('Cycle day must be 1..40')
    basis, p, close, e20, e60 = map(D, (avg_cost, price, last_close, ema20, ema60))
    if min(basis, p, close, e20, e60) <= 0:
        raise ValueError('Invalid positive price')
    if shares and not sold_today and p >= basis * D('1.25'):
        fraction = D('0.25') if close > e60 and e20 > e60 else D('0.50')
        qty = min(shares, max(1, int((D(shares) * fraction).to_integral_value(rounding=ROUND_FLOOR))))
        return Decision('SELL', qty, 'TP_25_PERCENT', True)
    if shares and cycle_day == 40 and not sold_today:
        qty = min(shares, max(1, int((D(shares) * D('0.25')).to_integral_value(rounding=ROUND_FLOOR))))
        return Decision('SELL', qty, 'CYCLE_DAY_40', True)
    if sold_today:
        return Decision('HOLD', 0, 'DAILY_SELL_LIMIT')
    # A is an end-of-session purchase. B is an optional below-cost limit buy.
    # These are independent potential orders, not instructions to execute now.
    if buying_power is None:
        return Decision('HOLD', 0, 'BUYING_POWER_UNVERIFIED')
    funds = D(buying_power)
    if funds < 0:
        raise ValueError('Negative buying power')
    if not bought_a_today and funds >= p:
        return Decision('BUY_A_CANDIDATE', 1, 'AT_VERIFIED_CLOSE_ONLY')
    if not bought_b_today and shares > 0 and p <= basis and funds >= p:
        return Decision('BUY_B_CANDIDATE', 1, 'LIMIT_AT_OR_BELOW_AVG_COST')
    return Decision('HOLD', 0, 'NO_ELIGIBLE_ACTION')
