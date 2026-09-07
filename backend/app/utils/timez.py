"""统一时间入口：全系统的「今天 / 现在」都从这里取。

容器与宿主的时区可能是 UTC，直接用 date.today() / datetime.now() 会在北京时间
0-8 点算成「昨天」，导致账期、应缴日、逾期判定、单据编号集体差一天。
这里固定按业务时区（settings.TIMEZONE）计算，返回 naive 值可直接写入 DateTime 列。
"""
from datetime import date, datetime
from zoneinfo import ZoneInfo

from ..core.config import settings

_cache: dict[str, ZoneInfo] = {}


def tz() -> ZoneInfo:
    name = settings.TIMEZONE
    if name not in _cache:
        try:
            _cache[name] = ZoneInfo(name)
        except Exception:  # 时区数据缺失时退回 UTC，保证服务可启动
            _cache[name] = ZoneInfo("UTC")
    return _cache[name]


def now() -> datetime:
    """业务时区的当前时间（naive）。"""
    return datetime.now(tz()).replace(tzinfo=None)


def today() -> date:
    """业务时区的今天。"""
    return now().date()
