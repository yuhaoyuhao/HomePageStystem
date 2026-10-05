"""T2-05：押金（房屋押金 + 电费押金）、押金台账、续约涨押金差额、补开电费押金。

台账与工作台用「前后差」断言（只看自己造的数据）；押金不是收入：收押金/退押金不改本账期应收/实收，
押金抵扣欠缴才转成收入。补开电费押金会在 SC-29（本分工专属）与自建的「NULL 老合同」上真实开单。
"""
from datetime import date
from decimal import Decimal as D

import pytest

from conftest import TODAY
from t2_util import (  # noqa: F401
    Api, api, sapi, assert_invariants_green, bills_of, conservation_basic, d2, flows, new_lease, new_room, new_tenant, one_bill,
    deposit_line,
)

P = "T2D"


def led(api):
    s = api.ledger()
    return {k: d2(v) for k, v in s.items() if k != "total_count"}


def ldiff(a, b):
    return {k: b[k] - a[k] for k in a}


# ================================================================== 签约时的押金 / 电费押金
def test_default_electric_deposit_is_300_and_billed_separately(api):
    L = new_lease(api, rent="1000", start=date(2026, 9, 1), end=date(2027, 8, 31), deposit="1500", electric_deposit=None, prefix=P)
    assert d2(L["electric_deposit"]) == D("300.00")
    dep = one_bill(api, L["id"], "deposit", line="deposit")
    ele = one_bill(api, L["id"], "deposit", line="electric_deposit")
    assert (d2(dep["amount_due"]), dep["type_label"], dep["counts_as_income"]) == (D("1500.00"), "押金", False)
    assert (d2(ele["amount_due"]), ele["type_label"], ele["counts_as_income"]) == (D("300.00"), "电费押金", False)
    assert dep["due_date"] == ele["due_date"] == "2026-09-01"
    assert len(bills_of(api, L["id"], "deposit")) == 2


@pytest.mark.parametrize("ed,billed", [("0", None), ("0.00", None), ("120.50", "120.50"), ("99999999.99", "99999999.99")])
def test_explicit_electric_deposit_amounts(api, ed, billed):
    L = new_lease(api, rent="1000", start=date(2026, 9, 1), end=date(2027, 8, 31), deposit="0", electric_deposit=ed, prefix=P)
    assert d2(L["electric_deposit"]) == d2(ed)
    bs = bills_of(api, L["id"], "deposit")
    if billed is None:
        assert bs == [], "电费押金填 0 = 不收，不开单"
    else:
        assert [d2(b["amount_due"]) for b in bs] == [d2(billed)] and deposit_line(bs[0]) == "electric_deposit"
    # 房屋押金 0 不开单
    assert not [b for b in bs if deposit_line(b) == "deposit"]


@pytest.mark.parametrize("ed", ["-1", "100000000.00", "abc"])
def test_invalid_electric_deposit_rejected(api, ed):
    r = new_lease(api, rent="1000", start=date(2026, 9, 1), end=date(2027, 8, 31), deposit="0", electric_deposit=ed, prefix=P, expect=422)
    assert r.status_code == 422


def test_electric_deposit_default_config_changes_new_leases_only(api):
    try:
        assert api.config(electric_deposit_default="500.50").status_code == 200
        L = new_lease(api, rent="1000", start=date(2026, 9, 1), end=date(2027, 8, 31), electric_deposit=None, prefix=P)
        assert d2(one_bill(api, L["id"], "deposit", line="electric_deposit")["amount_due"]) == D("500.50")
        assert api.config(electric_deposit_default="0").status_code == 200
        L2 = new_lease(api, rent="1000", start=date(2026, 9, 1), end=date(2027, 8, 31), electric_deposit=None, prefix=P)
        assert bills_of(api, L2["id"], "deposit") == [] and d2(L2["electric_deposit"]) == D("0")
        assert d2(api.lease(L["id"])["electric_deposit"]) == D("500.50"), "已签合同不受默认值变化影响"
    finally:
        assert api.config(electric_deposit_default="300").status_code == 200
    for bad in ("-1", "100000.01", "abc", "1.234"):
        assert api.config(electric_deposit_default=bad).status_code == 400, bad
    assert api.data(api.get("/config"))["electric_deposit_default"]["value"] == "300"


def test_deposit_limits(api):
    r = new_lease(api, rent="1000", start=date(2026, 9, 1), end=date(2027, 8, 31), deposit="100000000.00", prefix=P, expect=422)
    assert r.status_code == 422
    r = new_lease(api, rent="1000", start=date(2026, 9, 1), end=date(2027, 8, 31), deposit="-1", prefix=P, expect=422)
    assert r.status_code == 422
    L = new_lease(api, rent="1000", start=date(2026, 9, 1), end=date(2027, 8, 31), deposit="99999999.99", prefix=P)
    assert d2(one_bill(api, L["id"], "deposit")["amount_due"]) == D("99999999.99")


# ================================================================== 收押金 / 台账 / 不计收入
def test_ledger_follows_deposit_receipts_and_is_not_income(api):
    """押金 1000 + 电费押金 300：先收 600 + 300，台账 collected +900；未收押金 +400（房屋 1000−600）；
    押金不是收入：工作台本账期应收/实收不变；收齐后未收押金回到原值。"""
    api.generate("2026-09")
    l0, k0 = led(api), api.dash("2026-09")["kpi"]
    L = new_lease(api, rent="1000", start=date(2026, 9, 1), end=date(2027, 8, 31), deposit="1000", electric_deposit="300", prefix=P)
    dep = one_bill(api, L["id"], "deposit", line="deposit")
    ele = one_bill(api, L["id"], "deposit", line="electric_deposit")
    d = ldiff(l0, led(api))
    assert d["collected"] == D("0") and d["unpaid_deposit"] == D("1300.00") and d["holding"] == D("0")
    api.pay_ok(dep["id"], "600.00")
    api.pay_ok(ele["id"], "300.00")
    d = ldiff(l0, led(api))
    assert (d["collected"], d["unpaid_deposit"], d["holding"]) == (D("900.00"), D("400.00"), D("900.00"))
    api.pay_ok(dep["id"], "400.00")
    d = ldiff(l0, led(api))
    assert (d["collected"], d["unpaid_deposit"], d["holding"]) == (D("1300.00"), D("0.00"), D("1300.00"))
    k1 = api.dash("2026-09")["kpi"]
    assert d2(k1["month_due"]) == d2(k0["month_due"]) and d2(k1["month_received"]) == d2(k0["month_received"]), "押金单不进本账期应收/实收"
    det = api.lease(L["id"])
    assert (d2(det["deposit_paid"]), d2(det["electric_deposit_paid"]), d2(det["deposit_total_paid"])) == (D("1000.00"), D("300.00"), D("1300.00"))
    # 收取与自检
    assert_invariants_green(api, "收押金")


def test_deposit_offset_turns_into_income_and_leaves_holding(api):
    """押金 2000，9 月租金 1500 未收，9/12 退租：折算 600；押金抵扣 600 → 工作台本账期实收 +600（押金转收入）；
    应收：整月单 1500 作废、结算单 600 → 本账期应收 −900；押金台账 collected +2000、applied +600、
    待退 +1400（退款 1400 登记后 holding 回到 0）。"""
    api.generate("2026-09")
    l0, k0 = led(api), api.dash("2026-09")["kpi"]
    L = new_lease(api, rent="1500", start=date(2026, 9, 1), end=date(2027, 8, 31), deposit="2000", electric_deposit="0", prefix=P)
    api.pay_ok(one_bill(api, L["id"], "deposit")["id"], "2000.00")
    api.generate("2026-09")
    k_mid = api.dash("2026-09")["kpi"]
    assert d2(k_mid["month_due"]) - d2(k0["month_due"]) == D("1500.00")
    res = api.checkout_ok(L["id"], date(2026, 9, 12))
    assert (d2(res["unpaid_total"]), d2(res["refund"])) == (D("600.00"), D("1400.00"))
    k1 = api.dash("2026-09")["kpi"]
    assert d2(k1["month_due"]) - d2(k0["month_due"]) == D("600.00")
    assert d2(k1["month_received"]) - d2(k0["month_received"]) == D("600.00")
    d = ldiff(l0, led(api))
    assert (d["collected"], d["applied"], d["pending_refund"], d["holding"]) == (D("2000.00"), D("600.00"), D("1400.00"), D("1400.00"))
    api.data(api.refund(one_bill(api, L["id"], "deposit_refund")["id"]))
    d = ldiff(l0, led(api))
    assert (d["refunded"], d["pending_refund"], d["holding"]) == (D("1400.00"), D("0.00"), D("0.00")), "退完后在手押金应回到 0"
    assert d2(api.dash("2026-09")["kpi"]["month_received"]) - d2(k0["month_received"]) == D("600.00"), "退押金不动收入"
    assert_invariants_green(api, "押金转收入")


def test_voided_deposit_bill_not_counted_and_not_refunded(api):
    """押金单（未收）被管理员作废后退租：实收押金按 0 算，不回退到合同上的押金字段凭空退钱。"""
    L = new_lease(api, rent="1000", start=date(2026, 9, 1), end=date(2027, 8, 31), deposit="1000", electric_deposit="0", prefix=P)
    dep = one_bill(api, L["id"], "deposit")
    assert api.post(f"/bills/{dep['id']}/void").status_code == 200
    api.generate("2026-09")
    res = api.checkout_ok(L["id"], date(2026, 9, 10))
    assert (d2(res["deposit"]), d2(res["refund"]), d2(res["unpaid_total"])) == (D("0.00"), D("-333.33"), D("333.33"))
    assert bills_of(api, L["id"], "deposit_refund", include_voided=True) == []


def test_part_paid_deposit_bills_close_at_checkout_and_leave_unpaid_deposit(api):
    """房屋押金 1000 收 400，电费押金 300 一分没收；退租：房屋押金单应收调到 400 并结清，电费押金单作废；
    台账未收押金回到原值（退租后不再追缴）。9/10 退租折算 333.33，无租金已收：欠 333.33，押金 400 → 应退 66.67。"""
    api.generate("2026-09")
    l0 = led(api)
    L = new_lease(api, rent="1000", start=date(2026, 9, 1), end=date(2027, 8, 31), deposit="1000", electric_deposit="300", prefix=P)
    dep = one_bill(api, L["id"], "deposit", line="deposit")
    api.pay_ok(dep["id"], "400.00")
    assert ldiff(l0, led(api))["unpaid_deposit"] == D("900.00")
    api.generate("2026-09")
    res = api.checkout_ok(L["id"], date(2026, 9, 10))
    assert (d2(res["deposit"]), d2(res["electric_deposit"]), d2(res["unpaid_total"]), d2(res["refund"])) == (
        D("400.00"), D("0.00"), D("333.33"), D("66.67"))
    allb = {deposit_line(b): b for b in api.bills(L["id"]) if b["type"] == "deposit"}
    assert (d2(allb["deposit"]["amount_due"]), allb["deposit"]["status"]) == (D("400.00"), "paid")
    assert allb["electric_deposit"]["status"] == "voided"
    d = ldiff(l0, led(api))
    assert d["unpaid_deposit"] == D("0.00"), "退租后未收押金不再挂账"
    assert d["collected"] == D("400.00")
    assert api.lease(L["id"])["unpaid_amount"] == 0
    assert_invariants_green(api, "部分收押金退租")


def test_electric_deposit_merges_into_settlement_but_monthly_electricity_not_deducted(api):
    """电费押金 300 与房屋押金 700 合并：9/10 退租，租金已收整月 1000，欠 0：应退 700+300+多缴 666.67 = 1666.67；备注含「含电费押金300」。
    每月电费照常按读数收，不从电费押金里扣（这里没读数，只验证押金合并）。"""
    L = new_lease(api, rent="1000", start=date(2026, 9, 1), end=date(2027, 8, 31), deposit="700", electric_deposit="300", prefix=P)
    api.pay_ok(one_bill(api, L["id"], "deposit", line="deposit")["id"], "700.00")
    api.pay_ok(one_bill(api, L["id"], "deposit", line="electric_deposit")["id"], "300.00")
    api.generate("2026-09")
    api.pay_ok(one_bill(api, L["id"], "rent", "2026-09")["id"], "1000.00")
    res = api.checkout_ok(L["id"], date(2026, 9, 10))
    assert (d2(res["deposit"]), d2(res["electric_deposit"]), d2(res["overpaid"]), d2(res["refund"])) == (
        D("1000.00"), D("300.00"), D("666.67"), D("1666.67"))
    ref = one_bill(api, L["id"], "deposit_refund")
    assert "含电费押金300" in (ref["remark"] or ""), ref["remark"]


# ================================================================== 续约涨/降押金
def _renew(api, lid, **body):
    r = api.post(f"/leases/{lid}/renew", body)
    return r


def test_renew_raises_deposits_creates_difference_bills_and_chain_inherits(api):
    """A：2026-01-01~06-30 押金 1000 + 电费押金 300 均已收；续约 B（2026-07-01~2027-06-30）押金 2000、电费押金 500：
    差额单 房屋 1000（备注「续约押金差额：1000.00→2000.00」）、电费 200，应缴日=今天 9/29（新合同已起租，取 max(起租日, 今天)）。
    B 的实收押金 = 继承 A 的 1000/300 + 已收差额。"""
    A = new_lease(api, rent="1000", start=date(2026, 1, 1), end=date(2026, 6, 30), deposit="1000", electric_deposit="300", prefix=P)
    api.pay_ok(one_bill(api, A["id"], "deposit", line="deposit")["id"], "1000.00")
    api.pay_ok(one_bill(api, A["id"], "deposit", line="electric_deposit")["id"], "300.00")
    r = _renew(api, A["id"], end_date="2027-06-30", deposit="2000", electric_deposit="500")
    assert r.status_code == 200, r.text
    B = r.json()["data"]
    assert B["start_date"] == "2026-07-01" and B["status"] == "active"
    assert (d2(B["deposit"]), d2(B["electric_deposit"])) == (D("2000.00"), D("500.00"))
    dd = {deposit_line(b): b for b in bills_of(api, B["id"], "deposit")}
    assert (d2(dd["deposit"]["amount_due"]), d2(dd["electric_deposit"]["amount_due"])) == (D("1000.00"), D("200.00"))
    assert dd["deposit"]["due_date"] == dd["electric_deposit"]["due_date"] == "2026-09-29"
    assert "续约押金差额：1000.00→2000.00" in (dd["deposit"]["remark"] or "")
    assert "续约电费押金差额" in (dd["electric_deposit"]["remark"] or "")
    # 旧合同收口
    a = api.lease(A["id"])
    assert (a["status"], a["checkout_date"]) == ("terminated", "2026-06-30")
    # 继承：B 的实收 = A 的 1000/300（+ 差额单已收 0）
    b0 = api.lease(B["id"])
    assert (d2(b0["deposit_paid"]), d2(b0["electric_deposit_paid"])) == (D("1000.00"), D("300.00"))
    api.pay_ok(dd["deposit"]["id"], "1000.00")
    api.pay_ok(dd["electric_deposit"]["id"], "100.00")
    b1 = api.lease(B["id"])
    assert (d2(b1["deposit_paid"]), d2(b1["electric_deposit_paid"]), d2(b1["deposit_total_paid"])) == (D("2000.00"), D("400.00"), D("2400.00"))
    # B 在 9/10 退租：9 月不出账 → 结算单 1000×10÷30 = 333.33（未收）；押金合计 2400 抵扣后应退 2400−333.33 = 2066.67
    api.generate("2026-09")
    res = api.checkout_ok(B["id"], date(2026, 9, 10))
    assert (d2(res["deposit"]), d2(res["electric_deposit"]), d2(res["unpaid_total"]), d2(res["refund"])) == (
        D("2400.00"), D("400.00"), D("333.33"), D("2066.67"))
    # 前驱的押金账单结转到 B 名下（A 名下不再有押金单，退款单开在 B 上）
    assert bills_of(api, A["id"], "deposit", include_voided=True) == []
    assert len(bills_of(api, B["id"], "deposit_refund")) == 1
    assert_invariants_green(api, "续约涨押金链上退租")
    conservation_basic(api, [A["id"], B["id"]])


def test_renew_lower_or_equal_deposit_creates_no_bill_and_checkout_refunds_actual(api):
    """押金下调不自动退：A 押金 2000 + 电费 300 已收，续约 B 押金 500、电费押金 100（下调）→ 无差额单；
    退租按实收 2300 结算：9/20 欠折算 666.67 → 应退 2300−666.67 = 1633.33。"""
    A = new_lease(api, rent="1000", start=date(2026, 1, 1), end=date(2026, 6, 30), deposit="2000", electric_deposit="300", prefix=P)
    api.pay_ok(one_bill(api, A["id"], "deposit", line="deposit")["id"], "2000.00")
    api.pay_ok(one_bill(api, A["id"], "deposit", line="electric_deposit")["id"], "300.00")
    r = _renew(api, A["id"], end_date="2027-06-30", deposit="500", electric_deposit="100")
    B = r.json()["data"]
    assert bills_of(api, B["id"], "deposit") == [], "下调不开差额单"
    assert (d2(B["deposit_paid"]), d2(B["electric_deposit_paid"])) == (D("2000.00"), D("300.00")), "实收仍是前驱收到的"
    api.generate("2026-09")
    res = api.checkout_ok(B["id"], date(2026, 9, 20))
    assert (d2(res["deposit"]), d2(res["unpaid_total"]), d2(res["refund"])) == (D("2300.00"), D("666.67"), D("1633.33"))
    assert_invariants_green(api, "续约下调押金后退租")


def test_renew_with_deposit_zero_does_not_lose_inherited_deposit(api):
    A = new_lease(api, rent="1000", start=date(2026, 1, 1), end=date(2026, 6, 30), deposit="1000", electric_deposit="0", prefix=P)
    api.pay_ok(one_bill(api, A["id"], "deposit")["id"], "1000.00")
    B = _renew(api, A["id"], end_date="2027-06-30", deposit="0").json()["data"]
    assert bills_of(api, B["id"], "deposit") == []
    assert d2(api.lease(B["id"])["deposit_paid"]) == D("1000.00"), "续约填 0 不能让已收押金丢失"
    api.generate("2026-09")
    res = api.checkout_ok(B["id"], date(2026, 9, 29))
    assert d2(res["deposit"]) == D("1000.00")


def test_three_lease_chain_inherits_through_two_renewals(api):
    """A→B→C 连续两次续约（押金 1000，B 涨到 1500，C 涨到 1800）：C 的实收 = 1000 + B 差额单已收 500 + C 差额单已收 300。"""
    A = new_lease(api, rent="1000", start=date(2025, 1, 1), end=date(2025, 12, 31), deposit="1000", electric_deposit="0", prefix=P)
    api.pay_ok(one_bill(api, A["id"], "deposit")["id"], "1000.00")
    B = _renew(api, A["id"], end_date="2026-06-30", deposit="1500").json()["data"]
    api.pay_ok(one_bill(api, B["id"], "deposit")["id"], "500.00")
    C = _renew(api, B["id"], end_date="2027-06-30", deposit="1800").json()["data"]
    assert api.lease(C["id"])["status"] == "active" and B["start_date"] == "2026-01-01" and C["start_date"] == "2026-07-01"
    api.pay_ok(one_bill(api, C["id"], "deposit")["id"], "300.00")
    c = api.lease(C["id"])
    assert d2(c["deposit_paid"]) == D("1800.00")
    api.generate("2026-09")
    res = api.checkout_ok(C["id"], date(2026, 9, 10))
    assert (d2(res["deposit"]), d2(res["unpaid_total"]), d2(res["refund"])) == (D("1800.00"), D("333.33"), D("1466.67"))
    assert_invariants_green(api, "三连续约链退租")
    conservation_basic(api, [A["id"], B["id"], C["id"]])


# ================================================================== 补开电费押金（老合同 NULL）
def _null_lease(api, start, end, rent="1000", deposit="500"):
    """service 层造「上线前老合同」：electric_deposit = NULL（页面接口造不出）。"""
    from app.core.database import SessionLocal
    from app.models.models import Room, Tenant
    from app.services import lease_creation
    room, tenant = new_room(api, rent=rent, prefix=P), new_tenant(api, P)
    db = SessionLocal()
    try:
        lease = lease_creation.create_lease(
            db, room=db.get(Room, room["id"]), tenant=db.get(Tenant, tenant["id"]), start_date=start, end_date=end,
            rent_price=D(rent), deposit=D(deposit), electric_deposit_unset=True,
        )
        db.commit()
        return {"id": lease.id, "room_id": room["id"], "room_no": room["room_no"]}
    finally:
        db.close()


def test_backfill_dry_run_then_execute_is_idempotent_and_chain_gets_latest_only(api, sapi, sc):
    sc29 = sc.lease("SC-29")
    sc29_pending = api.lease(sc29["id"])["electric_deposit"] is None  # 重跑时 SC-29 已被补开过，就不再是候选
    n29 = len(api.bills(sc29["id"]))
    solo = _null_lease(api, date(2026, 6, 1), date(2027, 5, 31))
    chain_a = _null_lease(api, date(2026, 1, 1), date(2026, 6, 30))
    r = _renew(api, chain_a["id"], end_date="2027-06-30")
    chain_b = r.json()["data"]
    assert chain_b["electric_deposit"] is None, "原合同 NULL 时续约合同也是 NULL（仍是补开候选）"
    # 已约定 0 的新签合同与已退租的老合同不是候选
    zero = new_lease(api, rent="1000", start=date(2026, 9, 1), end=date(2027, 8, 31), electric_deposit="0", prefix=P)
    gone = _null_lease(api, date(2026, 5, 1), date(2027, 4, 30))
    api.generate("2026-09")
    api.checkout_ok(gone["id"], date(2026, 9, 10))

    # 默认就是预览（dry_run 缺省 true）：不开单
    d = api.data(api.post("/system/electric-deposit-backfill"))
    assert d["dry_run"] is True and d["amount"] == "300.00"
    ids = {x["lease_id"] for x in d["leases"]}
    expect_ids = {solo["id"], chain_b["id"]} | ({sc29["id"]} if sc29_pending else set())
    assert expect_ids <= ids, d
    assert chain_a["id"] not in ids and zero["id"] not in ids and gone["id"] not in ids, "续约链只给最新一份；填 0 / 已退租不补"
    assert len(api.bills(sc29["id"])) == n29
    # 房管员不能执行
    assert sapi.post("/system/electric-deposit-backfill", dry_run="false").status_code == 403
    assert len(api.bills(sc29["id"])) == n29

    run = api.data(api.post("/system/electric-deposit-backfill", dry_run="false"))
    assert run["dry_run"] is False and run["count"] == len(ids)
    for lease_id in (*( [sc29["id"]] if sc29_pending else []), solo["id"], chain_b["id"]):
        eb = [b for b in api.bills(lease_id) if b["type"] == "deposit" and deposit_line(b) == "electric_deposit"]
        assert len(eb) == 1, lease_id
        assert (d2(eb[0]["amount_due"]), eb[0]["due_date"], eb[0]["period"], eb[0]["status"]) == (D("300.00"), "2026-09-29", "2026-09", "unpaid")
        assert "补开" in (eb[0]["remark"] or "")
        assert d2(api.lease(lease_id)["electric_deposit"]) == D("300.00")
    assert not [b for b in api.bills(chain_a["id"]) if deposit_line(b) == "electric_deposit" and b["type"] == "deposit"]
    # 再执行：幂等
    again = api.data(api.post("/system/electric-deposit-backfill", dry_run="false"))
    assert again["count"] == 0
    assert api.data(api.post("/system/electric-deposit-backfill", dry_run="true"))["count"] == 0
    assert_invariants_green(api, "补开电费押金")


def test_backfill_with_default_zero_creates_nothing(api):
    nl = _null_lease(api, date(2026, 6, 1), date(2027, 5, 31))
    try:
        assert api.config(electric_deposit_default="0").status_code == 200
        d = api.data(api.post("/system/electric-deposit-backfill", dry_run="false"))
        assert d["count"] == 0
        assert not [b for b in api.bills(nl["id"]) if b["type"] == "deposit" and deposit_line(b) == "electric_deposit"]
        assert api.lease(nl["id"])["electric_deposit"] is None, "没开单就不能把合同改成已约定"
    finally:
        assert api.config(electric_deposit_default="300").status_code == 200


def test_null_old_lease_checkout_uses_contract_field_for_house_deposit_when_no_bill(api):
    """没有押金账单的历史合同（直接造数据）：房屋押金一栏回退合同字段（ADR-0010 按种类各自判断）。
    这里造一份押金账单被删的情形不可行（接口不能删账单），改验证：老合同补开电费押金单后，房屋押金仍按其押金单实收。"""
    nl = _null_lease(api, date(2026, 6, 1), date(2027, 5, 31), deposit="800")
    api.pay_ok(one_bill(api, nl["id"], "deposit")["id"], "800.00")
    api.data(api.post("/system/electric-deposit-backfill", dry_run="false"))
    api.generate("2026-09")
    res = api.checkout_ok(nl["id"], date(2026, 9, 29))
    # 房屋押金 800 已收；补开的电费押金 300 没收（作废，不追缴）
    assert d2(res["deposit"]) == D("800.00") and d2(res["electric_deposit"]) == D("0.00")


def test_deposit_end_state_ledger_relationships(api):
    s = api.ledger()
    assert d2(s["holding"]) == d2(s["collected"]) - d2(s["refunded"]) - d2(s["applied"])
    assert d2(s["pending_refund"]) >= 0 and d2(s["pending_overpaid"]) >= 0 and d2(s["holding"]) >= 0
    assert_invariants_green(api, "押金用例结束")
