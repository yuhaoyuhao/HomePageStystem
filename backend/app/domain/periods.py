"""账期与按日折算：纯函数，不查库、不碰事务。

以前这些散在 bill_service.py 顶部约 92 行里，与出账、退租、抄表联动挤在一个 989 行的
文件中，读者要判断「改按日折算会不会动到退租」得先通读半个出账引擎。它们全部只依赖
入参（账期字符串、日期、金额），没有一个查库，所以放在这里：

- 依赖方向从 services/ 倒退回 domain/：测试可以直接 import，不需要起数据库
- 计息口径只有一处。`prorate` 的文档string记着它以前被抄过 5 份（含测试里的 2 份）
- `bill_service.py` 只剩建单与出账；改折算不用再读出账代码

与 charges 的关系：金额的舍入口径由 `charges.q2` 唯一定义，本模块不自己 round。
"""
import calendar
from datetime import date
from decimal import Decimal

from .charges import q2

# 只载水电的表计类型。与 charges.UTILITY_KEYS 是同一组 key（费用行项目的名字），
# 但语义不同：那个答「哪些行项目算水电」，这个答「抄哪些表」。共用一份名字以免漂移。
METER_TYPES: tuple[str, ...] = ("water", "electric")


# 新签 / 续约 / 导入允许的付款周期（决定 D1：平房只有月付）。
# 季付 / 半年付 / 年付的出账代码（周期单、独立水电杂费单）已移除（迁移 0013 在库里还有这类合同时
# 拒绝升级）。入口校验（schemas、lease_creation、导入）都读这里，不要在调用点写 "monthly" 字面量。
SIGNABLE_CYCLES: tuple[str, ...] = ("monthly",)


def period_range(period: str) -> tuple[date, date]:
    """账期字符串（"2026-09"）→ 该月的首末日。"""
    y, m = map(int, period.split("-"))
    return date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])


def month_add(period: str, n: int) -> str:
    y, m = map(int, period.split("-"))
    total = (y * 12 + (m - 1)) + n
    return f"{total // 12:04d}-{total % 12 + 1:02d}"


def prorate(monthly_amount, occupied_days: int, days_in_month: int) -> Decimal:
    """按日折算：首月起租、末月退租、退租结算的当期租金全部走这里，所以改这一行等于
    同时改几条业务规则——这正是它要只有一份的原因。
    """
    if occupied_days >= days_in_month:
        return q2(monthly_amount)
    if occupied_days <= 0:
        return Decimal("0")
    return q2(Decimal(monthly_amount) * occupied_days / days_in_month)


def occupied_days_in(period: str, start: date, end: date) -> tuple[int, int]:
    """某账期内 [start, end] 覆盖的天数，以及该月总天数。"""
    m_start, m_end = period_range(period)
    days_in_month = (m_end - m_start).days + 1
    s, e = max(m_start, start), min(m_end, end)
    return (((e - s).days + 1) if e >= s else 0), days_in_month


# ---- 以下读 lease 的属性：start_date / end_date / checkout_date / rent_price ----
# 不 import Lease 模型：领域函数只依赖形状，测试可以传任何有这些属性的对象。


def lease_occupied_end(lease) -> date:
    """合同实际占用房间到哪一天（退租日 > 合同结束日 > 未生效则取合同结束日）。"""
    return lease.checkout_date or lease.end_date


def month_rent(lease, period: str) -> tuple[Decimal, int, int]:
    """某账期内该合同应收的租金（按与租期重叠的天数折算）。返回 (金额, 已住天数, 当月天数)。"""
    occupied, days_in_month = occupied_days_in(period, lease.start_date, lease_occupied_end(lease))
    return prorate(lease.rent_price, occupied, days_in_month), occupied, days_in_month
