"""统一时间入口：全系统的「今天 / 现在」都从这里取。

容器与宿主的时区可能是 UTC，直接用 date.today() / datetime.now() 会在北京时间
0-8 点算成「昨天」，导致账期、应缴日、逾期判定、单据编号集体差一天。
这里固定按业务时区（settings.TIMEZONE）计算，返回 naive 值可直接写入 DateTime 列。

now() / today() 转发给当前时钟（domain/clock.py），测试可以把它换成 FrozenClock 来
模拟「第二天再打开系统」，不必去数据库里改数据。生产恒为 SystemClock。
"""
from datetime import date, datetime

from ..domain import clock


def now() -> datetime:
    return clock.current().now()


def today() -> date:
    return now().date()
