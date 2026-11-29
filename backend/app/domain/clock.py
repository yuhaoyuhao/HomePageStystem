"""时钟：让「现在几点」成为可注入的 interface。

改造前合同状态机把当前日期写死在 implementation 里，HTTP interface 上没有把时间往前推的
入口，于是 5 个生命周期测试只能从 ORM 后门改数据库——连测试想绕，都只能绕过 interface。

两个 adapter：生产用 SystemClock，测试用 FrozenClock。
"""
from datetime import date, datetime, timedelta
from typing import Protocol

from ..core.config import business_timezone


class Clock(Protocol):
    def today(self) -> date: ...

    def now(self) -> datetime: ...


class SystemClock:
    """取业务时区的墙上时间，返回可写入 MySQL DateTime 的本地时间。"""

    def today(self) -> date:
        return self.now().date()

    def now(self) -> datetime:
        return datetime.now(business_timezone()).replace(tzinfo=None)


class FrozenClock:
    """测试用：停在某一刻，可以往前拨。"""

    def __init__(self, at: date | datetime | None = None):
        base = at or SYSTEM.now()
        if isinstance(base, datetime):
            if base.tzinfo is not None:
                # tz-aware 输入归一化到业务时区：直接 .date() 取的是原时区的日期，
                # UTC 的「昨天 23:00」会被当成昨天，而业务时区（+8）已经是今天
                base = base.astimezone(business_timezone())
            self._now = base
        else:
            self._now = datetime.combine(base, datetime.min.time())

    def today(self) -> date:
        return self._now.date()

    def now(self) -> datetime:
        return self._now

    def advance(self, days: int = 0, seconds: int = 0) -> "FrozenClock":
        self._now += timedelta(days=days, seconds=seconds)
        return self


SYSTEM = SystemClock()

# 进程级默认时钟。生产永远是 SystemClock；集成测试用 use() 临时换成 FrozenClock，
# 这样不必给每个路由都加一个 clock 形参。单元测试直接把 clock 传进函数即可。
_current: Clock = SYSTEM


def current() -> Clock:
    return _current


def use(clock: Clock) -> Clock:
    """换掉默认时钟，返回原来的，便于测试还原。"""
    global _current
    previous, _current = _current, clock
    return previous


def reset() -> None:
    global _current
    _current = SYSTEM
