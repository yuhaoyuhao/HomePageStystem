"""T2-08：续约 / 取消待生效合同 / 换租（两段读数）。

占用：自建房间 T2N-*。日期约定：今天 2026-09-29（9 月 30 天）。
2026-10 第二轮：只有月付、没有固定费（D1/D8）——续约新条款用例改成月付 + 新租金 + 交租日，并断言季付/固定费被 422；
换租改成同日换租（D5，上一任退租日 = 新合同起租日，允许；早一天被拒，U-08）；
BUG-03（U-07 续约继承扣已抵扣押金）、BUG-04（U-08）、BUG-08（日期上限）已修，xfail 去掉。
"""
from datetime import date, datetime
from decimal import Decimal as D

import pytest

from t2_util import (  # noqa: F401
    Api, api, sapi, assert_invariants_green, bills_of, conservation_basic, d2, deposit_line, flows, new_lease, new_room,
    new_tenant, one_bill, race,
)

P = "T2N"


def renew(api, lid, **body):
    return api.post(f"/leases/{lid}/renew", body)


def old_lease(api, start, end, rent="1000", deposit="1000", **kw):
    L = new_lease(api, rent=rent, start=start, end=end, deposit=deposit, electric_deposit=kw.pop("electric_deposit", "0"), prefix=P, **kw)
    if D(str(deposit)) > 0:
        api.pay_ok(one_bill(api, L["id"], "deposit", line="deposit")["id"], str(deposit))
    return L


# ====================================================================== 续约
def test_renew_with_new_rent_and_payment_day_bills_by_new_terms(api):
    """A 3/1~8/31 月租 1000 → B 9/1~2027-08-31：月租 1100、交租日 5（月付）。
    9 月：B 的租金单 1100（整月）应缴日 9/5，没有水电杂费单；A 不再出 9 月账。"""
    A = old_lease(api, date(2026, 3, 1), date(2026, 8, 31))
    r = renew(api, A["id"], end_date="2027-08-31", rent_price="1100", payment_day=5)
    assert r.status_code == 200, r.text
    B = r.json()["data"]
    assert (B["status"], B["start_date"], d2(B["rent_price"]), B["payment_cycle"], B["payment_day"]) == (
        "active", "2026-09-01", D("1100.00"), "monthly", 5)
    a = api.lease(A["id"])
    assert (a["status"], a["checkout_date"]) == ("terminated", "2026-08-31")
    api.generate("2026-09")
    rent = one_bill(api, B["id"], "rent", "2026-09")
    assert d2(rent["amount_due"]) == D("1100.00") and rent["due_date"] == "2026-09-05"
    assert {l["code"]: d2(l["amount"]) for l in rent["charge_lines"]} == {"rent": D("1100.00")}
    assert bills_of(api, B["id"], "utility") == []
    assert bills_of(api, A["id"], "rent", "2026-09") == [], "已收口的旧合同 9 月不再出账"
    assert_invariants_green(api, "续约新条款出账")


@pytest.mark.parametrize("body", [
    {"payment_cycle": "quarterly"}, {"payment_cycle": "semiyearly"}, {"payment_cycle": "yearly"},
    {"fixed_fees": [{"name": "网费", "amount": "50"}]},
])
def test_renew_with_non_monthly_cycle_or_fixed_fees_is_rejected(api, body):
    """D1 / D8：只有月付、没有固定费用。续约入参非 monthly 或带非空 fixed_fees → 422，原合同不受影响。"""
    A = old_lease(api, date(2026, 3, 1), date(2026, 8, 31), deposit="0")
    r = renew(api, A["id"], end_date="2027-08-31", **body)
    assert r.status_code == 422, r.text
    assert len(api.data(api.get("/leases", room_id=A["room_id"], page_size=20))["items"]) == 1
    assert api.lease(A["id"])["status"] != "terminated"


def test_renew_date_validation(api):
    A = old_lease(api, date(2026, 3, 1), date(2026, 8, 31), deposit="0")
    for end in ("2026-08-31", "2026-09-01", "2026-01-01"):
        r = renew(api, A["id"], end_date=end)
        assert r.status_code == 400 and r.json()["error"] == "renew_date_invalid", (end, r.text)
    assert api.lease(A["id"])["status"] in ("active", "expiring", "expired"), "校验失败不得收口原合同"
    r = renew(api, A["id"], end_date="2026-09-02")
    assert r.status_code == 200, r.text
    assert r.json()["data"]["start_date"] == "2026-09-01"


def test_renew_twice_and_terminated_rejected(api):
    A = old_lease(api, date(2026, 3, 1), date(2026, 8, 31), deposit="0")
    assert renew(api, A["id"], end_date="2027-08-31").status_code == 200
    r = renew(api, A["id"], end_date="2027-08-31")
    assert r.status_code in (400,) and r.json()["error"] in ("renew_duplicate", "lease_terminated_no_renew"), r.text
    n = len([l for l in api.data(api.get("/leases", room_id=A["room_id"], page_size=20))["items"]])
    assert n == 2, "重复续约不能多出第三份合同"
    # 已退租的合同不能续约
    L = old_lease(api, date(2026, 9, 1), date(2027, 8, 31), deposit="0")
    api.checkout_ok(L["id"], date(2026, 9, 10))
    r = renew(api, L["id"], end_date="2028-08-31")
    assert r.status_code == 400 and r.json()["error"] == "lease_terminated_no_renew", r.text


def test_renew_concurrent_creates_single_successor(api):
    A = old_lease(api, date(2026, 3, 1), date(2026, 8, 31), deposit="0")
    res = race(4, lambda i: renew(api, A["id"], end_date="2027-08-31"))
    assert sorted(r.status_code for r in res) == [200, 400, 400, 400], [(r.status_code, r.text[:80]) for r in res]
    assert len(api.data(api.get("/leases", room_id=A["room_id"], page_size=20))["items"]) == 2


def test_renew_overlap_with_other_booking_rejected(api):
    """房间先被别人预订 2027 年（待生效），现租客 A 2026 年的合同续约到 2027-06-30 与之重叠 → 拒绝，不留脏数据。"""
    room = new_room(api, rent="1000", prefix=P)
    C = new_lease(api, rent="1000", start=date(2027, 1, 1), end=date(2027, 12, 31), deposit="0", electric_deposit="0", room=room)
    assert C["status"] == "pending"
    A = new_lease(api, rent="1000", start=date(2026, 1, 1), end=date(2026, 12, 31), deposit="0", electric_deposit="0", room=room)
    r = renew(api, A["id"], end_date="2027-06-30")
    assert r.status_code == 400 and r.json()["error"] == "lease_overlap", r.text
    assert len(api.data(api.get("/leases", room_id=room["id"], page_size=20))["items"]) == 2


def test_new_lease_must_not_overlap_days_occupied_by_checked_out_predecessor(api):
    """U-08（上一轮 BUG-04，已修）：A 7/1 起租，9/10 退租（占用 7/1~9/10，含退租当天按住满计）。
    同房再签 C：起租日 9/5、9/9（早于 A 的退租日）→ 400 lease_overlap；9/10（= 退租日，同日换租 D5）可以签。"""
    room = new_room(api, rent="1000", prefix=P)
    A = new_lease(api, rent="1000", start=date(2026, 7, 1), end=date(2027, 6, 30), deposit="0", electric_deposit="0", room=room)
    api.checkout_ok(A["id"], date(2026, 9, 10))
    for st in (date(2026, 9, 5), date(2026, 9, 9), date(2026, 8, 1)):
        r = new_lease(api, rent="900", start=st, end=date(2027, 9, 4), deposit="0", electric_deposit="0", room=room, expect=400)
        assert r.json()["error"] == "lease_overlap", (st, r.text)
    C = new_lease(api, rent="900", start=date(2026, 9, 10), end=date(2027, 9, 9), deposit="0", electric_deposit="0", room=room)
    assert C["status"] == "active"
    assert len(api.data(api.get("/leases", room_id=room["id"], page_size=20))["items"]) == 2
    assert_invariants_green(api, "同日换租可签")


def test_cancelled_lease_does_not_block_resign_from_its_start_date(api):
    """取消的合同从未入住（退租日 = 起租日前一天），不占用：同房同一起租日可以再签（对照 U-08）。"""
    room = new_room(api, rent="1000", prefix=P)
    A = new_lease(api, rent="1000", start=date(2026, 9, 30), end=date(2027, 9, 29), deposit="0", electric_deposit="0", room=room)
    assert api.post(f"/leases/{A['id']}/cancel").status_code == 200
    C = new_lease(api, rent="1000", start=date(2026, 9, 30), end=date(2027, 9, 29), deposit="0", electric_deposit="0", room=room)
    assert C["status"] == "pending"


@pytest.mark.parametrize("body", [
    {"end_date": "2027-08-31", "rent_price": "0"}, {"end_date": "2027-08-31", "rent_price": "-5"},
    {"end_date": "2027-08-31", "deposit": "-1"}, {"end_date": "2027-08-31", "payment_cycle": "weekly"},
    {"end_date": "2027-08-31", "payment_day": 0}, {"end_date": "2027-08-31", "payment_day": 29},
    {"end_date": "2100-01-01"},
    {"end_date": "garbage"}, {"end_date": "2027-08-31", "electric_deposit": "-1"},
    {"end_date": "2027-08-31", "rent_price": "100000000.00"}, {"end_date": "2027-08-31", "deposit": "100000000.00"},
])
def test_renew_invalid_inputs_rejected_without_side_effects(api, body):
    A = old_lease(api, date(2026, 3, 1), date(2026, 8, 31), deposit="0")
    r = renew(api, A["id"], **body)
    assert r.status_code == 422, r.text
    assert len(api.data(api.get("/leases", room_id=A["room_id"], page_size=20))["items"]) == 1
    assert api.lease(A["id"])["status"] != "terminated"


def test_renew_to_future_keeps_old_active_and_room_becomes_booked_after_old_checkout(api):
    """续约起租日在未来：新合同待生效、原合同照常生效、房间仍在租；原合同退租后房间转「已预订」（CONTEXT）。"""
    A = old_lease(api, date(2026, 3, 1), date(2026, 12, 31), deposit="1000")
    B = renew(api, A["id"], end_date="2027-12-31").json()["data"]
    assert B["status"] == "pending" and B["start_date"] == "2027-01-01"
    assert api.lease(A["id"])["status"] in ("active", "expiring")
    api.generate("2026-09")
    api.checkout_ok(A["id"], date(2026, 9, 20))
    rooms = api.data(api.get("/rooms", keyword=A["_room"]["room_no"], page_size=5))["items"]
    assert [r["status"] for r in rooms if r["room_no"] == A["_room"]["room_no"]] == ["booked"]
    assert_invariants_green(api, "先退原合同、续约待生效")


def test_successor_must_not_inherit_deposit_already_applied_to_predecessor_arrears(api):
    """A：押金 1000 + 电费押金 300 均已收；A 已续约出待生效的 B（2027-01-01 起）。9/20 A 退租：9 月租金未收，
    折算 666.67 由押金抵扣；应退 1300−666.67 = 633.33（已退给租客）。此时这份押金已经用尽：666.67 转成了租金收入，633.33 退给了租客。
    期望（U-07，上一轮 BUG-03，已修）：B 继承的押金 = 0（deposit_total_paid=0）——退款单**开出即扣**，不等实际付款；
    B 激活后再退租不会再退押金（欠 5 天租金 1000×5÷31 = 161.29 → 应退 −161.29，不开退款单）。"""
    A = old_lease(api, date(2026, 3, 1), date(2026, 12, 31), deposit="1000", electric_deposit="300")
    api.pay_ok(one_bill(api, A["id"], "deposit", line="electric_deposit")["id"], "300.00")
    B = renew(api, A["id"], end_date="2027-12-31").json()["data"]
    res = api.checkout_ok(A["id"], date(2026, 9, 20))
    assert (d2(res["deposit"]), d2(res["unpaid_total"]), d2(res["refund"])) == (D("1300.00"), D("666.67"), D("633.33"))
    b = api.lease(B["id"])
    assert d2(b["deposit_total_paid"]) == D("0.00"), f"退款单开出即扣，未付款前 B 也不应继承：{b['deposit_paid']} + {b['electric_deposit_paid']}"
    api.data(api.refund(one_bill(api, A["id"], "deposit_refund")["id"]))
    b = api.lease(B["id"])
    assert d2(b["deposit_total_paid"]) == D("0.00"), f"押金已被抵扣/退清，续约合同不应再继承：{b['deposit_paid']} + {b['electric_deposit_paid']}"
    from app.domain import clock as clock_module
    from app.domain.clock import FrozenClock
    clock_module.use(FrozenClock(datetime(2027, 1, 6, 18, 0)))
    res2 = api.checkout_ok(B["id"], date(2027, 1, 5))
    assert d2(res2["refund"]) == D("-161.29"), f"B 的押金早已用尽，应退应为 −161.29（欠 5 天租金 1000×5÷31），实际 {res2['refund']}"
    assert d2(res2["deposit"]) == D("0.00") and bills_of(api, B["id"], "deposit_refund", include_voided=True) == []
    assert_invariants_green(api, "续约继承扣已抵扣押金")


def test_successor_inherits_zero_when_predecessor_deposit_exactly_used_up(api):
    """U-07 的另一形态：A 押金 666.67 已收，续约出待生效 B（2027-01-01 起，押金不变）；A 9/20 退租，9 月租金未收：
    折算 1000×20÷30 = 666.67 全由押金抵扣，应退 0、不开退款单——已消耗 = 押金抵扣 666.67 → B 继承 666.67 − 666.67 = 0。"""
    A = old_lease(api, date(2026, 3, 1), date(2026, 12, 31), deposit="666.67")
    B = renew(api, A["id"], end_date="2027-12-31").json()["data"]
    api.generate("2026-09")
    res = api.checkout_ok(A["id"], date(2026, 9, 20))
    assert (d2(res["unpaid_total"]), d2(res["refund"]), res["refund_bill_pending"]) == (D("666.67"), D("0.00"), False)
    assert d2(api.lease(B["id"])["deposit_total_paid"]) == D("0.00")
    assert_invariants_green(api, "续约继承（押金正好抵完）")


def test_checkout_of_predecessor_with_no_arrears_and_full_refund_leaves_successor_with_zero(api):
    """对照：A 的押金全额退给租客且无抵扣时，B 的继承额随「已退」归零（这条是对的）。"""
    A = old_lease(api, date(2026, 3, 1), date(2026, 12, 31), deposit="1000")
    B = renew(api, A["id"], end_date="2027-12-31").json()["data"]
    api.generate("2026-09")
    api.pay_ok(one_bill(api, A["id"], "rent", "2026-09")["id"], "1000.00")
    res = api.checkout_ok(A["id"], date(2026, 9, 30 - 1))  # 9/29 住 29 天：折算 966.67，多缴 33.33，应退 1033.33
    assert d2(res["refund"]) == D("1033.33") and d2(res["overpaid"]) == D("33.33")
    api.data(api.refund(one_bill(api, A["id"], "deposit_refund")["id"]))
    # 退给租客的 1033.33 里押金部分 1000 被冲掉 → 继承为 0
    assert d2(api.lease(B["id"])["deposit_total_paid"]) == D("0.00")


# ====================================================================== 取消待生效合同
def cancel_case(api, rent="1200", deposit="1000", e_dep="300", pay=(("deposit", "600"), ("electric_deposit", "300")), rent_paid="25.00"):
    """9/30 起租（明天）的待生效合同；9/29 出账，9 月只含起租日 1 天 = rent×1÷30。"""
    L = new_lease(api, rent=rent, start=date(2026, 9, 30), end=date(2027, 9, 29), deposit=deposit, electric_deposit=e_dep, prefix=P)
    assert L["status"] == "pending"
    for line, amount in pay:
        if D(amount) > 0:
            api.pay_ok(one_bill(api, L["id"], "deposit", line=line)["id"], amount)
    api.generate("2026-09")
    rb = one_bill(api, L["id"], "rent", "2026-09")
    if rent_paid:
        api.pay_ok(rb["id"], rent_paid)
    return L, rb


def test_cancel_returns_all_collected_money_and_adjusts_bills(api):
    """房屋押金 1000 收 600、电费押金 300 收 300、9 月租金（1 天 1200×1÷30 = 40.00）收 25；取消：
    押金单应收调到已收（600 / 300），租金单应收调到 0、已收 25 记作多缴，退款单 = 600+300+25 = 925.00（detail.overpaid=25）；
    退租日 = 起租日前一天 2026-09-29；房间释放。"""
    api.generate("2026-09")
    l0 = api.ledger()
    L, rb = cancel_case(api)
    assert d2(rb["amount_due"]) == D("40.00")
    r = api.post(f"/leases/{L['id']}/cancel")
    assert r.status_code == 200, r.text
    c = r.json()["data"]
    assert (c["status"], c["checkout_date"]) == ("terminated", "2026-09-29")
    bills = {(b["type"], deposit_line(b) if b["type"] == "deposit" else b["period"]): b for b in api.bills(L["id"])}
    assert (d2(bills[("deposit", "deposit")]["amount_due"]), bills[("deposit", "deposit")]["status"]) == (D("600.00"), "paid")
    assert (d2(bills[("deposit", "electric_deposit")]["amount_due"]), bills[("deposit", "electric_deposit")]["status"]) == (D("300.00"), "paid")
    rent = bills[("rent", "2026-09")]
    assert (d2(rent["amount_due"]), d2(rent["amount_received"]), rent["status"]) == (D("0.00"), D("25.00"), "paid")
    ref = bills[("deposit_refund", "2026-09")]
    assert (d2(ref["amount_due"]), ref["status"], ref["due_date"], d2(ref["detail"]["overpaid"])) == (D("925.00"), "unpaid", "2026-09-29", D("25.00"))
    l1 = api.ledger()
    assert d2(l1["collected"]) - d2(l0["collected"]) == D("900.00")
    assert d2(l1["pending_refund"]) - d2(l0["pending_refund"]) == D("900.00")
    assert d2(l1["pending_overpaid"]) - d2(l0["pending_overpaid"]) == D("25.00")
    assert d2(l1["unpaid_deposit"]) - d2(l0["unpaid_deposit"]) == D("0.00"), "取消后未收押金不再挂账"
    rooms = api.data(api.get("/rooms", keyword=L["_room"]["room_no"], page_size=5))["items"]
    assert [x["status"] for x in rooms if x["room_no"] == L["_room"]["room_no"]] == ["vacant"]
    # 分次退款
    api.data(api.refund(ref["id"], "900.00"))
    api.data(api.refund(ref["id"]))
    assert d2(api.bill(ref["id"])["amount_received"]) == D("925.00")
    conservation_basic(api, [L["id"]])
    assert_invariants_green(api, "取消合同")


def test_cancel_nothing_paid_voids_everything_and_no_refund_bill(api):
    L, rb = cancel_case(api, pay=(), rent_paid=None)
    assert api.post(f"/leases/{L['id']}/cancel").status_code == 200
    bs = api.bills(L["id"])
    assert all(b["status"] == "voided" for b in bs) and len(bs) == 3, [(b["type"], b["status"]) for b in bs]
    assert not [b for b in bs if b["type"] == "deposit_refund"]
    assert api.lease(L["id"])["unpaid_amount"] == 0
    assert_invariants_green(api, "取消(未收)")


def test_cancel_with_only_rent_prepaid_refunds_it_as_overpaid(api):
    L, rb = cancel_case(api, pay=(), rent_paid="40.00")
    api.post(f"/leases/{L['id']}/cancel")
    ref = one_bill(api, L["id"], "deposit_refund")
    assert (d2(ref["amount_due"]), d2(ref["detail"]["overpaid"])) == (D("40.00"), D("40.00"))
    assert d2(api.bill(rb["id"])["amount_due"]) == D("0.00") and api.bill(rb["id"])["status"] == "paid"
    assert_invariants_green(api, "取消(仅租金)")


def test_cancel_twice_and_cancel_active_lease_rejected(api):
    L, _ = cancel_case(api, pay=(), rent_paid=None)
    assert api.post(f"/leases/{L['id']}/cancel").status_code == 200
    r = api.post(f"/leases/{L['id']}/cancel")
    assert r.status_code == 400 and r.json()["error"] == "lease_not_pending"
    act = old_lease(api, date(2026, 9, 1), date(2027, 8, 31), deposit="1000")
    r = api.post(f"/leases/{act['id']}/cancel")
    assert r.status_code == 400 and r.json()["error"] == "lease_not_pending"
    assert one_bill(api, act["id"], "deposit")["status"] == "paid", "拒绝取消不得动账"
    assert api.post("/leases/99999999/cancel").status_code == 404


def test_cancel_concurrent_only_once_and_no_double_refund(api):
    L, _ = cancel_case(api)
    res = race(4, lambda i: api.post(f"/leases/{L['id']}/cancel"))
    assert sorted(r.status_code for r in res) == [200, 400, 400, 400], [r.status_code for r in res]
    refunds = bills_of(api, L["id"], "deposit_refund", include_voided=True)
    assert len(refunds) == 1 and d2(refunds[0]["amount_due"]) == D("925.00")
    assert_invariants_green(api, "并发取消")


def test_cancelled_lease_gets_no_new_bills_and_old_bills_cannot_be_paid(api):
    L, rb = cancel_case(api, pay=(), rent_paid=None)
    api.post(f"/leases/{L['id']}/cancel")
    n = len(api.bills(L["id"]))
    api.generate("2026-09")
    assert len(api.bills(L["id"])) == n, "取消的合同不再出账"
    r = api.pay(rb["id"], "1.00")
    assert r.status_code == 400 and r.json()["error"] == "bill_already_voided"


def test_resign_same_room_after_cancel(api):
    L, _ = cancel_case(api, pay=(), rent_paid=None)
    api.post(f"/leases/{L['id']}/cancel")
    r = new_lease(api, rent="1200", start=date(2026, 9, 30), end=date(2027, 9, 29), room=L["_room"], prefix=P)
    assert r["status"] == "pending"


# ====================================================================== 同日换租（D5）
def _reading(api, room_id, value, day, month, lease_id=None):
    body = {"room_id": room_id, "meter_type": "electric", "reading": str(value), "reading_date": str(day), "billing_month": month}
    if lease_id:
        body["lease_id"] = lease_id
    return api.post("/meter-readings", body)


def test_same_day_tenant_swap_two_segments_of_readings(api):
    """D5 同日换租（清单 SC-46 同形态，自建房间）：电价 1.50。A：7/1 起租，月租 1000，押金 1000；读数 6/30=1000，7/30=1060，8/30=1120。
    A：7、8 月综合单 = 1000 + 60 度×1.5(90) = 1090.00，已收。9/10 A 退租带终读 1180：
      A 结算 = 1000×10÷30(333.33) + 电费 (1180−1120)×1.5(90.00) = 423.33；押金抵扣，应退 1000−423.33 = 576.67。
    C：试签 9/9 起 → 400 lease_overlap（早于 A 的退租日，U-08）；9/10 起（= A 退租日）可以签：
      9 月 = 900×21÷30 = 630.00；9/28 抄 1230（上次读数 = A 的终读 1180）→ 50 度×1.5 = 75.00 → C 的 9 月单 705.00；A 的结算单不变。"""
    room = new_room(api, rent="1000", prefix=P)
    assert _reading(api, room["id"], 1000, date(2026, 6, 30), "2026-06").status_code == 200
    A = new_lease(api, rent="1000", start=date(2026, 7, 1), end=date(2027, 6, 30), deposit="1000", electric_deposit="0", room=room, prefix=P)
    api.pay_ok(one_bill(api, A["id"], "deposit")["id"], "1000.00")
    assert _reading(api, room["id"], 1060, date(2026, 7, 30), "2026-07").status_code == 200
    api.generate("2026-07")
    b7 = one_bill(api, A["id"], "rent", "2026-07")
    assert d2(b7["amount_due"]) == D("1090.00"), b7["detail"]
    api.pay_ok(b7["id"], "1090.00")
    assert _reading(api, room["id"], 1120, date(2026, 8, 30), "2026-08").status_code == 200
    api.generate("2026-08")
    b8 = one_bill(api, A["id"], "rent", "2026-08")
    assert d2(b8["amount_due"]) == D("1090.00")
    api.pay_ok(b8["id"], "1090.00")
    api.generate("2026-09")
    res = api.data(api.post(f"/leases/{A['id']}/checkout", {"checkout_date": "2026-09-10", "electric_reading": "1180"}))
    assert (d2(res["prorated_rent"]), d2(res["unpaid_total"]), d2(res["refund"]), res["occupied_days"]) == (
        D("333.33"), D("423.33"), D("576.67"), 10)
    r = new_lease(api, rent="900", start=date(2026, 9, 9), end=date(2027, 9, 8), deposit="900", electric_deposit="0", room=room,
                  prefix=P, expect=400)
    assert r.json()["error"] == "lease_overlap", r.text
    C = new_lease(api, rent="900", start=date(2026, 9, 10), end=date(2027, 9, 9), deposit="900", electric_deposit="0", room=room, prefix=P)
    api.pay_ok(one_bill(api, C["id"], "deposit")["id"], "900.00")
    api.generate("2026-09")
    c9 = one_bill(api, C["id"], "rent", "2026-09")
    assert d2(c9["amount_due"]) == D("630.00") and c9["due_date"] == "2026-09-10", c9["detail"]
    assert _reading(api, room["id"], 1230, date(2026, 9, 28), "2026-09", lease_id=C["id"]).status_code == 200
    c9 = api.bill(c9["id"])
    assert d2(c9["amount_due"]) == D("705.00"), c9["detail"]
    lines = {l["code"]: d2(l["amount"]) for l in c9["charge_lines"]}
    assert lines == {"rent": D("630.00"), "electric": D("75.00")}
    a9 = [b for b in api.bills(A["id"]) if b["type"] == "rent" and b["period"] == "2026-09" and b["status"] != "voided"]
    assert len(a9) == 1 and d2(a9[0]["amount_due"]) == D("423.33"), "C 的读数不能改动 A 的结算单"
    ref = one_bill(api, A["id"], "deposit_refund")
    assert d2(ref["amount_due"]) == D("576.67")
    assert api.lease(C["id"])["status"] == "active"
    rooms = api.data(api.get("/rooms", keyword=room["room_no"], page_size=5))["items"]
    assert [x["status"] for x in rooms if x["room_no"] == room["room_no"]] == ["rented"]
    assert_invariants_green(api, "同日换租")
    conservation_basic(api, [A["id"], C["id"]])


def test_cancel_pending_renewal_returns_its_own_deposit_only_and_predecessor_can_renew_again(api):
    """A（押金 1000 已收）续约出待生效的 B（押金涨到 2000，差额单 1000 收了 400）；取消 B：退款 = B 自己收到的 400（差额单应收调到 400），
    A 的押金与合同不受影响；A 可以再次续约（已取消的 B 不算接续）。"""
    A = old_lease(api, date(2026, 3, 1), date(2026, 12, 31), deposit="1000")
    B = renew(api, A["id"], end_date="2027-12-31", deposit="2000").json()["data"]
    assert B["status"] == "pending"
    diff = one_bill(api, B["id"], "deposit")
    assert d2(diff["amount_due"]) == D("1000.00")
    api.pay_ok(diff["id"], "400.00")
    assert api.post(f"/leases/{B['id']}/cancel").status_code == 200
    ref = one_bill(api, B["id"], "deposit_refund")
    assert d2(ref["amount_due"]) == D("400.00") and "detail" in ref
    assert (d2(api.bill(diff["id"])["amount_due"]), api.bill(diff["id"])["status"]) == (D("400.00"), "paid")
    a = api.lease(A["id"])
    assert a["status"] in ("active", "expiring") and d2(a["deposit_paid"]) == D("1000.00")
    r = renew(api, A["id"], end_date="2028-12-31")
    assert r.status_code == 200, r.text
    assert_invariants_green(api, "取消待生效的续约")


def test_renew_lease_ending_at_max_date_is_rejected_not_500(api):
    """U-24 / U-12（上一轮 BUG-08，已修）：合同日期合理范围 2000-01-01 ~ 2099-12-31，9999-12-31 签约 422；
    结束日 2099-12-31 的合同续约（新起租日 2100-01-01 超范围）→ 4xx，不 500。"""
    L = api.post("/leases", {"room_id": new_room(api, prefix=P)["id"], "tenant_id": new_tenant(api, P)["id"],
                             "start_date": "2026-09-01", "end_date": "9999-12-31", "rent_price": "1000", "electric_deposit": "0"})
    assert L.status_code == 422, L.text
    L = api.data(api.post("/leases", {"room_id": new_room(api, prefix=P)["id"], "tenant_id": new_tenant(api, P)["id"],
                                      "start_date": "2026-09-01", "end_date": "2099-12-31", "rent_price": "1000",
                                      "electric_deposit": "0"}))
    r = renew(api, L["id"], end_date="2099-12-31")
    assert r.status_code in (400, 422), r.text
    r = renew(api, L["id"], end_date="9999-12-31")
    assert r.status_code in (400, 422), r.text
    assert api.lease(L["id"])["status"] in ("active", "expiring")
