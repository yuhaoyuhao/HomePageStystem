"""T2-07c：到期未退（超期居住）的退租结算性质测试。

合同 start~end 已过期、人没搬：结束月住到月底，结束月及其后每个月按原月租**整月**出账（备注「超期占用」），
退租月按天折算。同样用 t2_checkout 的独立手算对账（月付；新规则：不 floor、手工单从押金扣、预览 == 正式）。
2026-10 第二轮：固定费维度随 D8 取消，换成退租前手工「其他」单。占用：自建房间 T2C-*。
"""
import random
from datetime import date
from decimal import Decimal as D

import pytest

from t2_checkout import Manual, Spec, run_case, verify
from t2_util import api, assert_invariants_green, conservation_basic, dim, month_add, q  # noqa: F401

RENTS = [D("1000"), D("1234.56"), D("999.99"), D("1500"), D("888.88")]


def _build():
    rnd = random.Random(424242)
    out = []
    for i in range(30):
        # 合同 [start, end] 已过期（今天 2026-09-29），退租月在结束月之后 1~4 个月，且 ≤ 2026-09
        em = date(2026, rnd.choice([2, 3, 4, 5]), 1)
        end = em.replace(day=rnd.choice([10, 15, dim(em.year, em.month)]))
        start = month_add(em, -rnd.choice([0, 1, 3])).replace(day=rnd.randint(1, 20))
        if start >= end:
            start = em.replace(day=1)
        gap = rnd.choice([1, 2, 3, 4])
        cm = month_add(em, gap)
        if cm > date(2026, 9, 1):
            cm = date(2026, 9, 1)
        if cm <= em:
            cm = month_add(em, 1)
        co = cm.replace(day=rnd.choice([1, 9, 15, 28, dim(cm.year, cm.month) if cm < date(2026, 9, 1) else 29]))
        rent = rnd.choice(RENTS)
        out.append(Spec(
            f"os{i:02d}", start, co, rent, deposit=rnd.choice([D("0"), D("500"), rent]), e_dep=rnd.choice([D("0"), D("0"), D("300")]),
            manual=rnd.choice([[], [], [Manual("other", D("50"), cm, 5, rnd.choice(["none", "half"]))]]), prev_paid=rnd.choice(["full", "full", "none", "half"]),
            cur_paid=rnd.choice(["none", "full", "half"]), comp=rnd.choice([D("0"), D("0"), D("200")]), end=end,
        ))
    return out


CASES = _build()


def _id(s):
    return f"{s.name}|起{s.start}|止{s.end}|退{s.checkout}|租{s.rent}|押{s.deposit}+{s.e_dep}|手工{len(s.manual)}|前{s.prev_paid}|当{s.cur_paid}|赔{s.comp}"


@pytest.mark.parametrize("spec", CASES, ids=[_id(s) for s in CASES])
def test_overstay_checkout_matches_independent_formula(api, spec):
    lease, res, pre, manual_ids = run_case(api, spec, prefix="T2S")
    problems = verify(api, spec, lease, res, pre, manual_ids)
    assert not problems, "\n".join(problems) + f"\n响应={res}"
    conservation_basic(api, [lease["id"]])
    assert_invariants_green(api, spec.name)
