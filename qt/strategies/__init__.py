import importlib

from ..core.common import Blocked
from .base import BaseStrategy


def _module_path(strategy_id, sc):
    """설정 module -> import 경로.
    기본: 'qld' -> qt.strategies.qld (기존 quant_bin 동작 그대로)
    계좌 폴더: 'k2.qld' -> qt.k2.strategies.qld (공통 core/base 는 그대로 공유)"""
    name = str(sc.get("module", strategy_id))
    if "." in name:
        acct, mod = name.split(".", 1)
        if not acct.isidentifier() or not mod.isidentifier():
            raise Blocked("STRATEGY_MODULE_INVALID_" + strategy_id)
        return f"qt.{acct}.strategies.{mod}"
    return f"qt.strategies.{name}"


def load_strategy(strategy_id, sc):
    """qt/strategies/<module>.py (또는 qt/<계좌>/strategies/<module>.py) 의 Strategy 클래스를 불러온다 (module 기본값 = strategy_id)."""
    mod = importlib.import_module(_module_path(strategy_id, sc))
    cls = getattr(mod, "Strategy", None)
    if cls is None or not issubclass(cls, BaseStrategy):
        raise Blocked("STRATEGY_CLASS_INVALID_" + strategy_id)
    return cls(strategy_id, sc)
