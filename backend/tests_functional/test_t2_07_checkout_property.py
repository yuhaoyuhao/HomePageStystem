"""T2-07：退租结算的性质测试（≥100 组 起租日/月租/押金/退租日/是否已交租/是否有赔偿/退租前手工单 组合）。

每一组：造合同 → 出账 → 按组合收款 → 开手工单（赔偿/其他/手工水电费…，部分已收）→ 退租预览 → 正式退租 →
用 t2_checkout.expected() 的**独立 Decimal 公式**（新规则：不 floor、手工单从押金扣，D3/U-04）比对
应退/欠缴/多缴/折算/抵扣清单(offset_bills/manual_offset_bills)/押金单收尾/抵扣后各单余额/来源单 overpaid_out，
预览与正式结果一致且预览无副作用，再校验资金守恒与自检全绿。
2026-10 第二轮：上一轮的「固定费（网费）」维度随 D8 取消，换成「退租前手工单」维度。
退租月覆盖 2024-02（闰年 29 天）、2025-02（28 天）、30 天月、31 天月；退租日覆盖月初/月中/倒数第二天/月末；
起租日覆盖「与退租日同一天」「与退租同月」「前 1 个月」「前 2 个月」。
占用：自建房间 T2C-*；不动清单场景。
"""
import random
from datetime import date, timedelta
from decimal import Decimal as D

import pytest

from t2_checkout import Manual, Spec, expected, run_case, verify
from t2_util import api, assert_invariants_green, conservation_basic, dim, first_of, month_add, q  # noqa: F401

RENTS = [D("1000"), D("1234.56"), D("999.99"), D("1000.01"), D("3333.33"), D("1500"), D("2500.50"), D("888.88")]
MONTHS = [date(2024, 1, 1), date(2024, 2, 1), date(2024, 4, 1), date(2024, 6, 1), date(2024, 12, 1), date(2025, 2, 1),
          date(2025, 3, 1), date(2025, 6, 1), date(2025, 9, 1), date(2025, 11, 1)]


def _build_cases() -> list[Spec]:
    rnd = random.Random(20260929)
    cases: list[Spec] = []
    # ---- 边界手选：月末/起租当天/月初 × 各种月长 × 已交租/未交租
    boundary = [
        # (起租, 退租, 月租, 当月已交)
        (date(2024, 2, 1), date(2024, 2, 29), "1000", "full"),     # 闰 2 月住满：不折算
        (date(2024, 2, 1), date(2024, 2, 28), "1000", "none"),     # 闰 2 月 28/29
        (date(2024, 2, 15), date(2024, 2, 29), "1000", "none"),    # 15 天 /29
        (date(2025, 2, 1), date(2025, 2, 28), "1000", "full"),
        (date(2025, 2, 10), date(2025, 2, 10), "1000", "none"),    # 起租当天退租 1/28
        (date(2025, 2, 10), date(2025, 2, 10), "1000", "full"),
        (date(2024, 4, 30), date(2024, 4, 30), "999.99", "none"),  # 30 日起租当天退租 1/30
        (date(2024, 1, 31), date(2024, 1, 31), "1000.01", "none"), # 31 日起租当天退租 1/31
        (date(2024, 3, 1), date(2024, 3, 31), "1234.56", "none"),  # 31 天住满
        (date(2024, 3, 1), date(2024, 3, 30), "1234.56", "none"),  # 30/31
        (date(2024, 3, 1), date(2024, 3, 1), "3333.33", "half"),   # 住 1 天，已收一半
        (date(2024, 6, 15), date(2024, 6, 30), "2500.50", "full"), # 6 月后半月预收整月后退租
        (date(2024, 12, 31), date(2024, 12, 31), "1500", "none"),
        (date(2025, 9, 1), date(2025, 9, 1), "888.88", "full"),
        (date(2025, 11, 30), date(2025, 11, 30), "1000", "none"),
    ]
    for st, co, rent, cur in boundary:
        cases.append(Spec(name=f"bd {st}→{co} {rent} 当月{cur}", start=st, checkout=co, rent=D(rent),
                          deposit=D("1000"), cur_paid=cur))
    # ---- 随机组合
    for i in range(125):
        cm = rnd.choice(MONTHS)
        last = dim(cm.year, cm.month)
        co_day = rnd.choice([1, 2, 9, 10, 15, 16, 20, 27, 28, max(last - 1, 1), last])
        co = cm.replace(day=min(co_day, last))
        kind = rnd.choice(["same", "prev", "prev", "prev2"])
        if kind == "same":
            st = cm.replace(day=rnd.randint(1, co.day))
        elif kind == "prev":
            pm = month_add(cm, -1)
            st = pm.replace(day=rnd.randint(1, dim(pm.year, pm.month)))
        else:
            pm = month_add(cm, -2)
            st = pm.replace(day=rnd.randint(1, dim(pm.year, pm.month)))
        rent = rnd.choice(RENTS)
        deposit = rnd.choice([D("0"), D("500"), rent, rent * 2])
        e_dep = rnd.choice([D("0"), D("0"), D("300"), D("120.50")])
        manual = []
        for _ in range(rnd.choice([0, 0, 1, 2, 3])):
            pm = rnd.choice([month_add(cm, -1), cm, cm, month_add(cm, 1)])
            if pm < first_of(st):
                pm = first_of(st)
            manual.append(Manual(
                type=rnd.choice(["other", "compensation", "electric", "water", "gas", "network"]),
                amount=rnd.choice([D("50"), D("120.50"), D("333.33"), D("0.01"), D("1000"), D("45")]),
                period=pm, due_day=rnd.randint(1, dim(pm.year, pm.month)),
                paid=rnd.choice(["none", "none", "half", "full"]),
            ))
        dpaid = rnd.choice([None, None, "half", "none"])
        epaid = rnd.choice([None, None, "half", "none"])
        spec = Spec(
            name=f"rnd{i:03d}", start=st, checkout=co, rent=rent, deposit=deposit, e_dep=e_dep, manual=manual,
            deposit_paid=None if dpaid is None or deposit == 0 else (q(deposit / 2) if dpaid == "half" else D("0")),
            e_paid=None if epaid is None or e_dep == 0 else (q(e_dep / 2) if epaid == "half" else D("0")),
            prev_paid=rnd.choice(["full", "full", "none", "half"]), cur_paid=rnd.choice(["none", "full", "half"]),
            comp=rnd.choice([D("0"), D("0"), D("200"), D("777.77"), D("3000")]),
        )
        cases.append(spec)
    return cases


CASES = _build_cases()


def _id(s: Spec) -> str:
    m = ",".join(f"{x.type}{x.amount}@{x.period:%Y-%m}-{x.due_day}/{x.paid}" for x in s.manual)
    return f"{s.name}|起{s.start}|退{s.checkout}|租{s.rent}|押{s.deposit}+{s.e_dep}|前{s.prev_paid}|当{s.cur_paid}|赔{s.comp}|手工[{m}]"


def test_case_count_at_least_100():
    assert len(CASES) >= 100
    # 覆盖面：有手工单 / 有多缴 / 应退为负 / 有赔偿 的组合都要有足够多
    exs = [expected(s) for s in CASES]
    assert sum(1 for s in CASES if s.manual) >= 40
    assert sum(1 for e in exs if e.O > 0) >= 20
    assert sum(1 for e in exs if e.refund < 0) >= 20
    assert sum(1 for e in exs if e.refund > 0) >= 20
    assert sum(1 for s, e in zip(CASES, exs) if s.manual and any(o[4] for o in e.offsets)) >= 30


@pytest.mark.parametrize("spec", CASES, ids=[_id(s) for s in CASES])
def test_checkout_matches_independent_formula(api, spec):
    lease, res, pre, manual_ids = run_case(api, spec)
    problems = verify(api, spec, lease, res, pre, manual_ids)
    assert not problems, "\n".join(problems) + f"\n响应={res}"
    conservation_basic(api, [lease["id"]])
    assert_invariants_green(api, spec.name)
