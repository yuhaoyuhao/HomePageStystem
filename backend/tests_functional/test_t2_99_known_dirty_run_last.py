"""T2-99：上一轮「会把库弄脏」的缺陷复现，本轮均已修复，改成断言正确行为（文件名保留，仍排在最后跑）。

- BUG-07 → U-03（清单 SC-53）：到期未退（超期居住）的合同补办续约，原合同到期月之后已出的超期单**改挂**到接续合同，
  按接续合同条款重算；已收的钱跟着单据走；接续合同再出账按幂等跳过，同月只有一张租金单；自检全绿。
- BUG-10 → U-22：客户端幂等键以系统保留前缀（dep-offset / ovp-offset，不区分大小写、去首尾空白后判断）开头 → 400
  idempotency_key_reserved，不入账；退租押金抵扣照常入账。
占用：自建房间 T2Z-*。
"""
from datetime import date
from decimal import Decimal as D

import pytest

from t2_util import api, assert_invariants_green, bills_of, d2, new_lease, one_bill  # noqa: F401

P = "T2Z"


def _overstay_then_renew(api, rent_b=None):
    """A：3/1~6/30 到期未退，月租 1000，押金 1000；3~6 月收齐；7、8、9 月各出一张超期整月单 1000：7 月已收，8、9 月未收；
    9/29 办理续约（B：2026-07-01~2027-06-30 立即生效，A 被收口为已退租，退租日 6/30）。"""
    A = new_lease(api, rent="1000", start=date(2026, 3, 1), end=date(2026, 6, 30), deposit="1000", electric_deposit="0", prefix=P)
    api.pay_ok(one_bill(api, A["id"], "deposit")["id"], "1000.00")
    for m in ("03", "04", "05", "06"):
        api.generate(f"2026-{m}")
        api.pay_ok(one_bill(api, A["id"], "rent", f"2026-{m}")["id"], "1000.00")
    for m in ("07", "08", "09"):
        api.generate(f"2026-{m}")
    api.pay_ok(one_bill(api, A["id"], "rent", "2026-07")["id"], "1000.00")
    r = api.post(f"/leases/{A['id']}/renew", {"end_date": "2027-06-30", **({"rent_price": rent_b} if rent_b else {})})
    assert r.status_code == 200, r.text
    return A, r.json()["data"]


def test_renewing_an_overstaying_lease_leaves_invariants_green(api):
    """U-03：续约后 A 已退租（退租日 6/30），7/8/9 月超期单改挂 B（同月租 1000 → 金额不变：7 月已收、8/9 月未收），A 名下不留 7~9 月单。"""
    A, B = _overstay_then_renew(api)
    a = api.lease(A["id"])
    assert (a["status"], a["checkout_date"], B["status"], B["start_date"]) == ("terminated", "2026-06-30", "active", "2026-07-01")
    for m in ("07", "08", "09"):
        assert bills_of(api, A["id"], "rent", f"2026-{m}", include_voided=True) == []
    got = {b["period"]: (d2(b["amount_due"]), d2(b["amount_received"]), b["status"]) for b in bills_of(api, B["id"], "rent")}
    assert got == {"2026-07": (D("1000.00"), D("1000.00"), "paid"), "2026-08": (D("1000.00"), D("0.00"), "unpaid"),
                   "2026-09": (D("1000.00"), D("0.00"), "unpaid")}, got
    assert d2(api.lease(B["id"])["deposit_total_paid"]) == D("1000.00"), "押金沿接续链继承"
    assert_invariants_green(api, "超期后补续约")


def test_renewal_must_not_bill_the_same_months_rent_twice(api):
    """U-03：续约（涨租到 1100）后再对 7/8/9 月出账：本房间同月只有一张租金单（改挂的那张，按 1100 重算：
    7 月已收 1000 → 部分收款、欠 100；8/9 月 1100 未收）。"""
    A, B = _overstay_then_renew(api, rent_b="1100")
    for m in ("07", "08", "09"):
        api.generate(f"2026-{m}")
    for m in ("07", "08", "09"):
        n = len(bills_of(api, A["id"], "rent", f"2026-{m}", include_voided=True)) + len(
            bills_of(api, B["id"], "rent", f"2026-{m}", include_voided=True))
        assert n == 1, f"2026-{m} 同一房间的租金被出了 {n} 张"
    got = {b["period"]: (d2(b["amount_due"]), d2(b["amount_received"]), b["status"]) for b in bills_of(api, B["id"], "rent")}
    assert got == {"2026-07": (D("1100.00"), D("1000.00"), "partial"), "2026-08": (D("1100.00"), D("0.00"), "unpaid"),
                   "2026-09": (D("1100.00"), D("0.00"), "unpaid")}, got
    assert_invariants_green(api, "补续约后再出账")


@pytest.mark.parametrize("key_tpl", ["dep-offset:{lid}:{bid}", "ovp-offset:{lid}:{bid}", "DEP-OFFSET:{lid}:{bid}",
                                     "  dep-offset:{lid}:{bid}", "Ovp-Offset-anything", "dep-offset"])
def test_client_idempotency_key_must_not_collide_with_reserved_offset_keys(api, key_tpl):
    """U-22（上一轮 BUG-10）：9 月租金 1000、押金 1000；客户端用保留前缀的幂等键收 100 → 400 idempotency_key_reserved，不入账。
    随后 9/20 退租：9 月整月单（未收）作废，结算单 666.67 由押金抵扣结清（流水 pay_method=deposit），应退 333.33，自检全绿。"""
    L = new_lease(api, rent="1000", start=date(2026, 9, 1), end=date(2027, 8, 31), deposit="1000", electric_deposit="0", prefix=P)
    api.pay_ok(one_bill(api, L["id"], "deposit")["id"], "1000.00")
    api.generate("2026-09")
    x = one_bill(api, L["id"], "rent", "2026-09")
    r = api.pay(x["id"], "100.00", idempotency_key=key_tpl.format(lid=L["id"], bid=x["id"]))
    assert r.status_code == 400 and r.json()["error"] == "idempotency_key_reserved", r.text
    assert d2(api.bill(x["id"])["amount_received"]) == D("0.00") and api.bill(x["id"])["payments"] == []
    res = api.checkout_ok(L["id"], date(2026, 9, 20))
    assert (d2(res["unpaid_total"]), d2(res["refund"])) == (D("666.67"), D("333.33"))
    sett = one_bill(api, L["id"], "rent", "2026-09")
    assert (d2(sett["amount_received"]), sett["status"]) == (D("666.67"), "paid")
    assert [f["pay_method"] for f in api.bill(sett["id"])["payments"]] == ["deposit"]
    assert_invariants_green(api, "保留前缀幂等键")


def test_reserved_prefix_also_rejected_for_refunds_but_lookalike_keys_allowed(api):
    """退款同样拒收保留前缀；「前缀不在开头」的键（如 my-dep-offset-1）是普通键，照常可用。"""
    L = new_lease(api, rent="1000", start=date(2026, 9, 1), end=date(2027, 8, 31), deposit="1000", electric_deposit="0", prefix=P)
    api.pay_ok(one_bill(api, L["id"], "deposit")["id"], "1000.00")
    api.checkout_ok(L["id"], date(2026, 9, 1))  # 住 1 天 33.33 押金抵扣，应退 966.67
    ref = one_bill(api, L["id"], "deposit_refund")
    r = api.refund(ref["id"], "10.00", idempotency_key="ovp-offset:x")
    assert r.status_code == 400 and r.json()["error"] == "idempotency_key_reserved", r.text
    from t2_util import ukey
    r = api.refund(ref["id"], "10.00", idempotency_key=ukey("my-dep-offset-1"))
    assert r.status_code == 200, r.text
    assert d2(api.bill(ref["id"])["amount_received"]) == D("10.00")
