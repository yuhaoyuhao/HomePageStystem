"""T1-02：折算 / 应缴日 性质测试（≥200 组，第二轮：只有月付、没有固定费用）。

占用数据：自建房间 `T1-xxxx`（每组一间房、一位新租客）、合同全部落在 2028 / 2031 / 2032 年（待生效），
不碰任何 SC 场景；`POST /bills/generate` 是全局动作，会顺带给 SC-06（2028-02-15 起的待生效合同）
在 2028-03 之后的账期出账——SC 场景核对在 test_t1_01 里先跑完，这里不影响。

做法：枚举「起租日（每月 1/15/28/29/30/31 日 + 2 月含闰年 2028/2032）× 月租（1000/1234.56/999.99/1500.50/
0.01/3333.33/1000.01/2750 与上限 99999999.99）× 结束日（月末/月中/周年/跨年）× 交租日」共 ≥200 组合，
先把所有合同签好、把涉及的全部账期各出一遍账，再对每份合同用 t1_helpers.model_bills（Fraction 精确手算
+ HALF_UP，独立于被测代码）逐张核对：账单集合（类型+账期）、应收、应缴日、费用行项目、应收=行项目之和、
状态/已收。公式口径见 t1_helpers 文档字符串（来自 CONTEXT.md / README / periods.py 文档）。

第二轮变化（D1/D8）：上一轮的季/半年/年付 × 固定费用组合全部改成月付、去掉固定费用；签约已不接受非月付
与固定费用（拒绝本身在 test_t1_04 验证）。组合数仍 ≥200（每个起租日 3 组，交租日、月租、结束日轮转）。
"""
from datetime import date, timedelta

import pytest

from t1_helpers import (
    D, add_months, anniversary, assert_invariants_green, dim, env, eom, lines_of, model_bills, money, month_list, per,
    ns,
)

RENTS = ["1000", "1234.56", "999.99", "1500.50", "0.01", "3333.33", "1000.01", "2750"]
BIG_RENT = "99999999.99"  # 单张账单恰好不超过 DECIMAL(10,2) 上限
PAYDAYS = [1, 5, 15, 28, 10]
ENDS = [("eom", 0), ("eom", 1), ("eom", 3), ("mid", 2), ("same", 1), ("same", 3), ("same", 6), ("same", 12),
        ("eom", 13), ("mid", 8), ("same", 13), ("eom", 5)]


def _starts():
    out = []
    for m in range(1, 13):  # 2031 非闰年：每月 1/15/28/29/30/31（月内存在的）
        for d in (1, 15, 28, 29, 30, 31):
            if d <= dim(2031, m):
                out.append(date(2031, m, d))
    for d in (1, 15, 28, 29):  # 闰年 2 月（2032 与 2028）
        out.append(date(2032, 2, d))
        out.append(date(2028, 2, d))
    out += [date(2032, 1, 31), date(2032, 3, 1), date(2032, 3, 31), date(2028, 3, 1)]
    return out


def _make_end(start: date, rule) -> date:
    kind, n = rule
    if kind == "eom":
        y, m = add_months(start.year, start.month, n)
        e = eom(y, m)
    elif kind == "mid":
        y, m = add_months(start.year, start.month, n)
        e = date(y, m, 15)
    else:
        e = anniversary(start, n)
    return e if e > start else start + timedelta(days=1)


def _build_cases():
    cases = []
    for idx, start in enumerate(_starts()):
        for v in range(3):
            j = idx * 3 + v
            rent = RENTS[j % len(RENTS)]
            end = _make_end(start, ENDS[(j * 5 + idx) % len(ENDS)])
            cases.append((start, end, rent, PAYDAYS[(j + idx) % len(PAYDAYS)]))
    # 手工点名的边界：单整月 / 月末最后一天起租 / 1 号起租到月末 / 跨年 / 闰日 / 上限大额
    cases += [
        (date(2031, 4, 1), date(2031, 4, 30), "1000", 1),        # 恰好一个整月
        (date(2031, 1, 31), date(2031, 2, 1), "1000", 1),        # 月末最后一天起租、次日结束
        (date(2031, 2, 28), date(2031, 3, 1), "1234.56", 28),    # 平年 2 月最后一天
        (date(2032, 2, 29), date(2032, 3, 14), "999.99", 15),    # 闰日起租
        (date(2031, 12, 15), date(2032, 2, 10), "1000", 5),      # 跨年、截断在 2 月中
        (date(2031, 12, 31), date(2032, 12, 30), "1500.50", 1),  # 12/31 起租一年
        (date(2031, 7, 1), date(2032, 6, 30), "1000", 1),        # 整年整月
        (date(2032, 1, 20), date(2032, 2, 15), "1000", 1),       # 结束日在闰 2 月月中
        (date(2031, 5, 15), date(2031, 5, 16), "1000", 1),       # 住 2 天
        (date(2031, 1, 16), date(2031, 3, 31), "1000", 1),       # 抽查：1000×16÷31 = 516.13
        (date(2031, 9, 16), date(2031, 10, 31), "1000.01", 1),   # 抽查：1000.01×15÷30 = 500.005 → 500.01（HALF_UP 中点）
        (date(2031, 1, 31), date(2031, 3, 31), "0.01", 1),       # 0.01 只住 1 天 → 0.00 不出单（PRORATE-005）
        (date(2031, 1, 1), anniversary(date(2031, 1, 1), 12), BIG_RENT, 1),
        (date(2031, 1, 16), anniversary(date(2031, 1, 16), 5), BIG_RENT, 1),
    ]
    return cases


CASES = _build_cases()


def _case_id(c):
    start, end, rent, pay_day = c
    return f"{start}~{end}|{rent}|d{pay_day}"


def test_case_count_is_at_least_200():
    assert len(CASES) >= 200, len(CASES)
    assert len({_case_id(c) for c in CASES}) >= 200  # 组合不重复


@pytest.fixture(scope="module")
def world(env):
    """签好所有合同 → 把涉及的全部账期各出一遍账 → 取回每份合同的账单。"""
    leases, periods = {}, set()
    for i, c in enumerate(CASES):
        start, end, rent, pay_day = c
        lease = env.lease(start, end, rent, pay_day=pay_day)
        leases[i] = lease
        periods.update(per(y, m) for y, m in month_list(start, end))
    created = {}
    for p in sorted(periods):
        r = env.generate(p)
        assert r.status == 200, f"出账 {p} 失败 {r!r}"
        for b in r.data["created"]:
            created.setdefault(b["room_id"], []).append((p, b["type"], b["amount"]))
    bills = {i: env.bills(l["id"], include_voided=True) for i, l in leases.items()}
    return ns(leases=leases, bills=bills, periods=sorted(periods), created=created)


@pytest.mark.parametrize("i", range(len(CASES)), ids=[_case_id(c) for c in CASES])
def test_generated_bills_match_independent_model(world, i):
    start, end, rent, pay_day = CASES[i]
    got = world.bills[i]
    exp = model_bills(start, end, rent, pay_day)
    gk = {}
    for b in got:
        gk.setdefault((b["type"], b["period"]), []).append(b)
    dupes = {k: len(v) for k, v in gk.items() if len(v) > 1}
    assert not dupes, f"同一(类型,账期)出了多张：{dupes}"
    ek = {(e["type"], e["period"]): e for e in exp}
    assert set(gk) == set(ek), (
        f"账单集合不符：多出 {sorted(set(gk) - set(ek))}，缺少 {sorted(set(ek) - set(gk))}；合同 {start}~{end} 月租 {rent}")
    for k, e in ek.items():
        b = gk[k][0]
        ctx = f"{k} 合同 {start}~{end} 月租 {rent} 交租日 {pay_day}"
        assert money(b["amount_due"]) == e["amount"], f"应收 {b['amount_due']} ≠ 手算 {e['amount']}；{ctx}"
        assert b["due_date"] == str(e["due"]), f"应缴日 {b['due_date']} ≠ {e['due']}；{ctx}"
        assert lines_of(b) == e["lines"], f"行项目 {lines_of(b)} ≠ {e['lines']}；{ctx}"
        assert sum(lines_of(b).values()) == money(b["amount_due"])
        assert b["status"] == "unpaid" and money(b["amount_received"]) == 0
        assert "cycle_months" not in (b["detail"] or {}), ctx   # 只有月付：不再出现周期单 meta
        assert Decimal_two_places(b["amount_due"]), b["amount_due"]


def test_every_property_lease_is_monthly_without_fixed_fees(world):
    """D1/D8：签约不传周期与固定费，合同详情就是月付、固定费为空。"""
    for lease in world.leases.values():
        assert lease["payment_cycle"] == "monthly"
        assert not lease.get("fixed_fees") and money(lease.get("fixed_fee_total") or 0) == 0


def Decimal_two_places(v) -> bool:
    return D(v) == money(v)


def test_second_generate_pass_creates_nothing_for_these_leases(env, world):
    """整个合同期的账期再全部出一遍：幂等，这些合同不应再多出任何账单（含周期内的月份）。"""
    t1_rooms = {l["room_id"] for l in world.leases.values()}
    for p in world.periods:
        r = env.generate(p)
        assert r.status == 200, repr(r)
        extra = [b for b in r.data["created"] if b["room_id"] in t1_rooms]
        assert not extra, f"{p} 重复出账：{extra}"


def test_world_invariants_green(env, world):
    assert_invariants_green(env, "性质测试后")


def test_no_generation_outside_lease_months(env, world):
    """合同期之外的账期（起租月之前、结束月之后）一张都不出。"""
    for i, c in enumerate(CASES):
        start, end = c[0], c[1]
        pers = {b["period"] for b in world.bills[i]}
        first, last = per(start.year, start.month), per(end.year, end.month)
        assert all(first <= p <= last for p in pers), (c, sorted(pers))


def test_first_month_proration_vs_manual_formula_spot_checks(env, world):
    """抽查几个有名的算例（来自黑盒用例/清单文档，手算写死）：1000×16÷31 = 516.129… → 516.13；
    1000.01×15÷30 = 500.005 → 500.01（HALF_UP，银行家舍入会得 500.00）。"""
    spot = {(date(2031, 1, 16), "1000"): "516.13", (date(2031, 9, 16), "1000.01"): "500.01"}
    hits = 0
    for i, c in enumerate(CASES):
        key = (c[0], c[2])
        if key in spot:
            first = per(c[0].year, c[0].month)
            b = [x for x in world.bills[i] if x["type"] == "rent" and x["period"] == first]
            assert len(b) == 1 and money(b[0]["amount_due"]) == D(spot[key]), (key, b)
            hits += 1
    assert hits >= 2
