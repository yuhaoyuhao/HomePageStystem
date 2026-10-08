"""统一时间入口：全系统的「今天 / 现在」都从这里取。

容器与宿主的时区可能是 UTC，直接用 date.today() / datetime.now() 会在北京时间
0-8 点算成「昨天」，导致账期、应缴日、逾期判定、单据编号集体差一天。
这里固定按业务时区（settings.TIMEZONE）计算，返回 naive 值可直接写入 DateTime 列。

now() / today() 转发给当前时钟（domain/clock.py），测试可以把它换成 FrozenClock 来
模拟「第二天再打开系统」，不必去数据库里改数据。生产恒为 SystemClock。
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
        except Exception as exc:
            # 以前静默退回 UTC 保证能启动——那正是本模块要防的「账期集体差一天」。现在直接失败，
            # 启动时（main.lifespan）就暴露出来（B-19）。镜像缺时区数据装 tzdata 即可
            raise RuntimeError(f"无法加载业务时区 {name!r}，请检查 TIMEZONE 配置或安装 tzdata") from exc
    return _cache[name]


def system_now() -> datetime:
    """真实的墙上时间（业务时区，naive）。只有 SystemClock 该直接用它。"""
    return datetime.now(tz()).replace(tzinfo=None)


def now() -> datetime:
    from ..domain import clock  # 延迟导入：clock 也要用本模块的时区

    return clock.current().now()


def today() -> date:
    return now().date()
