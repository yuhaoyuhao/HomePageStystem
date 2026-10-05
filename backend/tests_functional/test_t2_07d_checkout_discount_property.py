"""T2-07d：手工减免后退租的性质测试。退租月租金单手工改成 原应收×比例，再退租：
结算应收 = 折算租金 + 减免×折算租金÷原整单租金（四舍五入到分，且减免不会把应收压成负数）。
2026-10 第二轮：新增「先收一半、再减免（D2 部分收款后改额）、再退租」20 组：已收高于结算应收的部分是多缴（不 floor）。
占用：自建房间 T2C-*。独立手算见 t2_checkout.expected（disc_pct）。
"""
import random
from datetime import date
from decimal import Decimal as D

import pytest

from t2_checkout import Spec, run_case, verify
from t2_util import api, assert_invariants_green, conservation_basic, dim, month_add  # noqa: F401

RENTS = [D("1000"), D("1234.56"), D("999.99"), D("1500"), D("3333.33")]
MONTHS = [date(2024, 2, 1), date(2024, 4, 1), date(2024, 12, 1), date(2025, 2, 1), date(2025, 6, 1), date(2025, 9, 1)]


def _build():
    rnd = random.Random(909)
    out = []
    for i in range(36):
        cm = rnd.choice(MONTHS)
        last = dim(cm.year, cm.month)
        co = cm.replace(day=rnd.choice([1, 2, 10, 15, 20, last - 1, last]))
        if rnd.random() < 0.4:
            st = cm.replace(day=rnd.randint(1, co.day))
        else:
            pm = month_add(cm, -1)
            st = pm.replace(day=rnd.randint(1, dim(pm.year, pm.month)))
        rent = rnd.choice(RENTS)
        out.append(Spec(
            f"dc{i:02d}", st, co, rent, deposit=rnd.choice([D("0"), D("500"), rent]), cur_paid="none",
            prev_paid=rnd.choice(["full", "none"]), comp=rnd.choice([D("0"), D("0"), D("200")]),
            disc_pct=rnd.choice([D("0.9"), D("0.85"), D("0.5"), D("0.1"), D("0.99")]),
        ))
    rnd2 = random.Random(9090)
    for i in range(20):
        cm = rnd2.choice(MONTHS)
        last = dim(cm.year, cm.month)
        co = cm.replace(day=rnd2.choice([1, 5, 10, 15, 20, last - 1, last]))
        st = month_add(cm, -1).replace(day=rnd2.randint(1, 28)) if rnd2.random() < 0.6 else cm.replace(day=1)
        rent = rnd2.choice(RENTS)
        out.append(Spec(
            f"dh{i:02d}", st, co, rent, deposit=rnd2.choice([D("0"), D("500"), rent]), cur_paid="half",
            prev_paid=rnd2.choice(["full", "none"]), comp=rnd2.choice([D("0"), D("200")]),
            disc_pct=rnd2.choice([D("0.9"), D("0.85"), D("0.5"), D("0.99"), D("0.75")]),
        ))
    return out


CASES = _build()


def _id(s):
    return f"{s.name}|起{s.start}|退{s.checkout}|租{s.rent}|押{s.deposit}|折{s.disc_pct}|当{s.cur_paid}|前{s.prev_paid}|赔{s.comp}"


@pytest.mark.parametrize("spec", CASES, ids=[_id(s) for s in CASES])
def test_discount_carried_into_checkout_matches_formula(api, spec):
    lease, res, pre, manual_ids = run_case(api, spec, prefix="T2C")
    problems = verify(api, spec, lease, res, pre, manual_ids)
    assert not problems, "\n".join(problems) + f"\n响应={res}"
    conservation_basic(api, [lease["id"]])
    assert_invariants_green(api, spec.name)
