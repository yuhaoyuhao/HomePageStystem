"""T2-06：退租结算——手算算例（每个用例的数字都写在注释里，来自 README / CONTEXT 规则 + 清单文档公式，不从接口反推）。

日期约定：今天 2026-09-29（9 月 30 天）。占用：自建房间 T2K-*。
覆盖：日期校验 / 重复退租 / 并发退租 / 已交租多缴（不 floor）/ 未交租押金抵扣 / 押金不够 / 刚好为 0 / 赔偿 /
退租前手工赔偿单从押金扣（D3）/ 减免带入 / 超期居住 / 终读与回退（U-09）/ 退租水费 / 手工水电费单（U-01）/
应退超上限拆单（U-23）/ 退租备注。
2026-10 第二轮：规则变化——退租不再 floor（来源单应收 = 公平值、多缴记 detail.overpaid_out）；退租前手工单
从押金扣；季付 / 固定费已取消（对应用例删除）；BUG-02/06/11 已修，xfail 去掉并按新规则断言。
BUG-NEW-01 已修（G3）：终读不得大于后一条读数（checkout_reading_above_next），补办退租不覆盖退租日之后的本段读数。
"""
from datetime import date
from decimal import Decimal as D

import pytest

from t2_util import (  # noqa: F401
    Api, api, sapi, assert_invariants_green, bills_of, conservation_basic, d2, flows, new_lease, one_bill, race, real_cash,
)

P = "T2K"


def lease_with_deposit(api, rent="1000", start=date(2026, 9, 1), deposit="1000", pay_deposit=True, **kw):
    L = new_lease(api, rent=rent, start=start, end=kw.pop("end", date(2027, 8, 31)), deposit=deposit,
                  electric_deposit=kw.pop("electric_deposit", "0"), prefix=P, **kw)
    if pay_deposit and D(str(deposit)) > 0:
        api.pay_ok(one_bill(api, L["id"], "deposit", line="deposit")["id"], str(deposit))
    return L


def gen_and_pay(api, lid, period, amount=None):
    api.generate(period)
    b = one_bill(api, lid, "rent", period)
    if amount is not None:
        api.pay_ok(b["id"], str(amount))
    return b


# ================================================================== 日期 / 状态校验
def test_checkout_date_before_start_and_after_today_rejected_without_side_effects(api):
    L = lease_with_deposit(api, start=date(2026, 9, 10))
    gen_and_pay(api, L["id"], "2026-09")
    before = [(b["id"], b["status"], d2(b["amount_due"])) for b in api.bills(L["id"])]
    r = api.checkout(L["id"], date(2026, 9, 9))
    assert r.status_code == 400 and r.json()["error"] == "checkout_date_invalid" and "早于合同开始" in r.json()["message"], r.text
    r = api.checkout(L["id"], date(2026, 9, 30))
    assert r.status_code == 400 and r.json()["error"] == "checkout_date_invalid" and "晚于今天" in r.json()["message"], r.text
    r = api.checkout(L["id"], date(2027, 1, 1))
    assert r.status_code == 400
    after = [(b["id"], b["status"], d2(b["amount_due"])) for b in api.bills(L["id"])]
    assert before == after, "校验失败不得改动任何账单"
    assert api.lease(L["id"])["status"] in ("active", "expiring")


def test_checkout_on_start_date_is_one_day(api):
    L = lease_with_deposit(api, rent="1000", start=date(2026, 9, 10), deposit="1000")
    res = api.checkout_ok(L["id"], date(2026, 9, 10))
    # 起租当天退租：住 1 天（9 月 30 天）：1000×1÷30 = 33.33；押金 1000 抵扣 → 应退 966.67
    assert (res["occupied_days"], d2(res["prorated_rent"]), d2(res["unpaid_total"]), d2(res["refund"])) == (1, D("33.33"), D("33.33"), D("966.67"))


def test_checkout_default_date_is_today(api):
    L = lease_with_deposit(api, rent="900", start=date(2026, 9, 1), deposit="900")
    res = api.checkout_ok(L["id"])
    assert res["checkout_date"] == "2026-09-29"
    # 住 29 天：900×29÷30 = 870.00；押金 900 抵扣后应退 30.00
    assert (res["occupied_days"], d2(res["prorated_rent"]), d2(res["refund"])) == (29, D("870.00"), D("30.00"))


def test_checkout_pending_lease_rejected(api):
    L = lease_with_deposit(api, start=date(2026, 10, 15))
    assert L["status"] == "pending"
    for d in (None, date(2026, 9, 29), date(2026, 10, 15)):
        r = api.checkout(L["id"], d)
        assert r.status_code == 400 and r.json()["error"] == "checkout_date_invalid", (d, r.text)
    assert api.lease(L["id"])["status"] == "pending"


def test_checkout_twice_rejected_and_single_refund_bill(api):
    L = lease_with_deposit(api, start=date(2026, 9, 1), deposit="1000")
    api.checkout_ok(L["id"], date(2026, 9, 15))
    n = len(bills_of(api, L["id"], "deposit_refund", include_voided=True))
    r = api.checkout(L["id"], date(2026, 9, 20))
    assert r.status_code == 400 and r.json()["error"] == "lease_not_checkoutable", r.text
    assert len(bills_of(api, L["id"], "deposit_refund", include_voided=True)) == n == 1
    assert api.lease(L["id"])["checkout_date"] == "2026-09-15"


def test_concurrent_double_checkout_only_once(api):
    L = lease_with_deposit(api, start=date(2026, 9, 1), deposit="1000")
    gen_and_pay(api, L["id"], "2026-09", "1000.00")
    res = race(5, lambda i: api.checkout(L["id"], date(2026, 9, 10)))
    codes = sorted(r.status_code for r in res)
    assert codes == [200] + [400] * 4, codes
    refunds = bills_of(api, L["id"], "deposit_refund", include_voided=True)
    assert len(refunds) == 1, "并发退租只能开一张退款单（押金不能退两次）"
    # 当月已收整月 1000，折算 333.33，多缴 666.67，应退 1000+666.67
    assert d2(refunds[0]["amount_due"]) == D("1666.67")
    conservation_basic(api, [L["id"]])
    assert_invariants_green(api, "并发退租")


# ================================================================== 手算算例：已交租 / 未交租 / 押金不够
def test_prepaid_month_then_mid_month_checkout_overpaid_goes_back_with_deposit(api):
    """租金 1500，押金 3000，9 月整月已收 1500，9/12 退租：
    折算 1500×12÷30 = 600.00；多缴 1500−600 = 900.00；应退 3000 + 900 = 3900.00；
    租客净付 4500−3900 = 600 = 住 12 天的租金。"""
    L = lease_with_deposit(api, rent="1500", deposit="3000")
    gen_and_pay(api, L["id"], "2026-09", "1500.00")
    res = api.checkout_ok(L["id"], date(2026, 9, 12))
    assert (d2(res["prorated_rent"]), d2(res["unpaid_total"]), d2(res["overpaid"]), d2(res["refund"]), res["occupied_days"]) == (
        D("600.00"), D("0.00"), D("900.00"), D("3900.00"), 12)
    rent = one_bill(api, L["id"], "rent", "2026-09")
    # 新规则（U-04 / E1，不 floor）：来源单应收降到公平值 600，已收 1500 不变，多缴 900 记在 detail.overpaid_out
    assert (d2(rent["amount_due"]), d2(rent["amount_received"]), rent["status"]) == (D("600.00"), D("1500.00"), "paid")
    assert d2(rent["detail"]["overpaid_out"]) == D("900.00")
    assert {l["code"]: d2(l["amount"]) for l in rent["charge_lines"]} == {"rent": D("600.00")}, "行项目改写成真实构成，不留 discount"
    ref = one_bill(api, L["id"], "deposit_refund")
    assert d2(ref["amount_due"]) == D("3900.00") and d2(ref["detail"]["overpaid"]) == D("900.00")
    assert api.lease(L["id"])["unpaid_amount"] == 0
    p, r = real_cash(api, [L["id"]])
    assert p == D("4500.00")
    api.data(api.refund(ref["id"]))
    p, r = real_cash(api, [L["id"]])
    assert p - r == D("600.00")
    assert_invariants_green(api, "已交租退租")


def test_unpaid_month_is_offset_by_deposit_flow(api):
    """租金 1500，押金 3000，9 月未收，9/12 退租：欠 600.00（折算），押金抵扣 600 → 应退 2400.00。
    被扣的单结清（一笔 pay_method=deposit 的流水），租客欠款归零，押金台账 applied +600。"""
    L = lease_with_deposit(api, rent="1500", deposit="3000")
    api.generate("2026-09")
    led0 = api.ledger()
    res = api.checkout_ok(L["id"], date(2026, 9, 12))
    assert (d2(res["unpaid_total"]), d2(res["overpaid"]), d2(res["refund"])) == (D("600.00"), D("0.00"), D("2400.00"))
    sett = [b for b in bills_of(api, L["id"], "rent", "2026-09")]
    assert len(sett) == 1 and d2(sett[0]["amount_due"]) == D("600.00") and sett[0]["status"] == "paid"
    assert sett[0]["due_date"] == "2026-09-12"
    fl = flows(api, sett[0]["id"])
    assert [(f["direction"], d2(f["amount"]), f["pay_method"]) for f in fl] == [("in", D("600.00"), "deposit")]
    assert "押金抵扣" in (fl[0]["remark"] or "")
    voided = [b for b in api.bills(L["id"]) if b["type"] == "rent" and b["status"] == "voided"]
    assert len(voided) == 1 and d2(voided[0]["amount_due"]) == D("1500.00")
    assert api.lease(L["id"])["unpaid_amount"] == 0
    led1 = api.ledger()
    assert d2(led1["applied"]) - d2(led0["applied"]) == D("600.00")
    assert d2(led1["collected"]) - d2(led0["collected"]) == D("0.00")
    # 应退 2400 的押金部分：待退 +2400（没有多缴）
    assert d2(led1["pending_refund"]) - d2(led0["pending_refund"]) == D("2400.00")
    assert d2(led1["pending_overpaid"]) - d2(led0["pending_overpaid"]) == D("0.00")
    assert_invariants_green(api, "押金抵扣")


def test_deposit_not_enough_negative_refund_no_bill_and_debt_chased(api):
    """押金 500，9 月租金 1000 未收，9/20 退租：折算 1000×20÷30 = 666.67；押金抵 500，仍欠 166.67；
    应退 500−666.67 = −166.67（不开退款单，提示另付），欠的 166.67 保留在结算单上并逾期追缴。"""
    L = lease_with_deposit(api, rent="1000", deposit="500")
    api.generate("2026-09")
    res = api.checkout_ok(L["id"], date(2026, 9, 20))
    assert (d2(res["unpaid_total"]), d2(res["refund"]), res["refund_bill_pending"]) == (D("666.67"), D("-166.67"), False)
    assert "另付 166.67" in res["note"]
    assert bills_of(api, L["id"], "deposit_refund", include_voided=True) == []
    sett = one_bill(api, L["id"], "rent", "2026-09")
    assert (d2(sett["amount_due"]), d2(sett["amount_received"]), sett["status"]) == (D("666.67"), D("500.00"), "partial")
    assert sett["effective_status"] == "overdue", "应缴日 9/20 已过，未抵扣完的 166.67 要追缴"
    over = api.data(api.get("/bills", status="overdue", lease_id=L["id"], page_size=20))["items"]
    assert [d2(b["amount_due"]) - d2(b["amount_received"]) for b in over] == [D("166.67")]
    assert api.lease(L["id"])["unpaid_amount"] == 166.67
    assert_invariants_green(api, "押金不够")


def test_refund_exactly_zero_no_bill_no_pay_note(api):
    """押金 1000，9/30 退租（住满 30 天，不折算）9 月租金 1000 未收：欠 1000，押金全抵，应退 0.00；不开单、不提示另付。"""
    L = lease_with_deposit(api, rent="1000", deposit="1000")
    api.generate("2026-09")
    res = api.checkout_ok(L["id"], date(2026, 9, 29))  # 今天=9/29，住 29 天：1000×29÷30=966.67
    # 9/29 退租不是整月：折算 966.67 → 应退 33.33。要「刚好为 0」需要欠缴=押金，改用押金 966.67 的合同
    assert d2(res["refund"]) == D("33.33")
    L2 = lease_with_deposit(api, rent="1000", deposit="966.67")
    api.generate("2026-09")
    res = api.checkout_ok(L2["id"], date(2026, 9, 29))
    assert (d2(res["unpaid_total"]), d2(res["refund"]), res["refund_bill_pending"]) == (D("966.67"), D("0.00"), False)
    assert "另付" not in res["note"]
    assert bills_of(api, L2["id"], "deposit_refund", include_voided=True) == []
    assert api.lease(L2["id"])["unpaid_amount"] == 0


def test_compensation_param_becomes_bill_and_is_offset(api):
    """押金 2000，9 月整月已收 1000，9/10 退租并赔偿 300：折算 1000×10÷30 = 333.33，多缴 666.67；
    赔偿单 300（账期 9 月，应缴日 9/10，备注「退租赔偿」）由押金抵扣；应退 2000−300+666.67 = 2366.67。"""
    L = lease_with_deposit(api, rent="1000", deposit="2000")
    gen_and_pay(api, L["id"], "2026-09", "1000.00")
    res = api.checkout_ok(L["id"], date(2026, 9, 10), compensation="300.00")
    assert (d2(res["compensation"]), d2(res["overpaid"]), d2(res["refund"]), d2(res["unpaid_total"])) == (
        D("300.00"), D("666.67"), D("2366.67"), D("0.00"))
    comp = one_bill(api, L["id"], "compensation")
    assert (d2(comp["amount_due"]), d2(comp["amount_received"]), comp["status"], comp["period"], comp["due_date"]) == (
        D("300.00"), D("300.00"), "paid", "2026-09", "2026-09-10")
    assert "退租赔偿" in (comp["remark"] or "")
    assert [f["pay_method"] for f in flows(api, comp["id"])] == ["deposit"]
    ref = one_bill(api, L["id"], "deposit_refund")
    assert d2(ref["amount_due"]) == D("2366.67") and d2(ref["detail"]["overpaid"]) == D("666.67")
    assert_invariants_green(api, "带赔偿退租")


def test_compensation_with_short_deposit_leaves_compensation_partial(api):
    """押金 800，9 月租金未收，9/20 退租赔偿 300：折算 666.67；押金先抵租金 666.67，再抵赔偿 133.33，
    赔偿单仍欠 166.67（逾期追缴）；应退 800−666.67−300 = −166.67。"""
    L = lease_with_deposit(api, rent="1000", deposit="800")
    api.generate("2026-09")
    res = api.checkout_ok(L["id"], date(2026, 9, 20), compensation="300")
    assert (d2(res["unpaid_total"]), d2(res["compensation"]), d2(res["refund"])) == (D("666.67"), D("300.00"), D("-166.67"))
    rent = one_bill(api, L["id"], "rent", "2026-09")
    comp = one_bill(api, L["id"], "compensation")
    assert (d2(rent["amount_received"]), rent["status"]) == (D("666.67"), "paid")
    assert (d2(comp["amount_received"]), comp["status"]) == (D("133.33"), "partial")
    assert comp["effective_status"] == "overdue"
    assert bills_of(api, L["id"], "deposit_refund", include_voided=True) == []


def test_preexisting_manual_compensation_is_deducted_from_deposit_and_listed(api):
    """D3（推翻上一轮「手工赔偿单不扣押金」）：退租前手工开好的赔偿单也从押金扣，并在 manual_offset_bills 里单独列出。
    押金 1000，9 月整月已收 1000，手工赔偿 300（应缴日 9/5，未收），9/10 退租：
    折算 1000×10÷30 = 333.33，多缴 666.67；欠缴 = 赔偿 300；应退 1000 − 300 + 666.67 = 1366.67。
    赔偿单由押金抵扣 300 结清（流水 pay_method=deposit），合同不再欠款；note 提示「以下手工账单已从押金中扣除」。"""
    L = lease_with_deposit(api, rent="1000", deposit="1000")
    gen_and_pay(api, L["id"], "2026-09", "1000.00")
    comp = api.manual_bill(L["id"], "300.00", date(2026, 9, 5), type_="compensation", period="2026-09", remark="损坏门锁")
    res = api.checkout_ok(L["id"], date(2026, 9, 10))
    assert (d2(res["unpaid_total"]), d2(res["overpaid"]), d2(res["refund"]), d2(res["compensation"])) == (
        D("300.00"), D("666.67"), D("1366.67"), D("0.00"))
    assert [(r["bill_id"], r["type"], d2(r["amount"])) for r in res["manual_offset_bills"]] == [(comp["id"], "compensation", D("300.00"))]
    assert [(r["bill_id"], d2(r["amount"]), r["new"]) for r in res["offset_bills"]] == [(comp["id"], D("300.00"), False)]
    assert "以下手工账单已从押金中扣除" in res["note"] and comp["bill_no"] in res["note"], res["note"]
    after = api.bill(comp["id"])
    assert (d2(after["amount_received"]), after["status"]) == (D("300.00"), "paid")
    assert [(f["pay_method"], d2(f["amount"])) for f in after["payments"]] == [("deposit", D("300.00"))]
    ref = one_bill(api, L["id"], "deposit_refund")
    # 押金部分 1000 − 300 = 700，多缴 666.67 全部随单退回
    assert d2(ref["amount_due"]) == D("1366.67") and d2(ref["detail"]["overpaid"]) == D("666.67")
    assert api.lease(L["id"])["unpaid_amount"] == 0
    assert_invariants_green(api, "手工赔偿单从押金扣")


def test_preexisting_manual_compensation_with_short_deposit_stays_chased(api):
    """押金不够时手工赔偿单只抵一部分，剩余照常追缴（逾期）。押金 200，9 月租金未收，手工赔偿 300（应缴日 9/5），9/10 退租：
    欠缴按 (账期, 应缴日) 从老到新抵扣：9 月整月单作废、新开的结算单 333.33 应缴日 = 退租日 9/10，比赔偿单的 9/5 晚 →
    押金先抵赔偿 200（赔偿仍欠 100），结算租金 333.33 全欠；应退 200 − (300 + 333.33) = −433.33，不开退款单。"""
    L = lease_with_deposit(api, rent="1000", deposit="200")
    api.generate("2026-09")
    comp = api.manual_bill(L["id"], "300.00", date(2026, 9, 5), type_="compensation", period="2026-09")
    res = api.checkout_ok(L["id"], date(2026, 9, 10))
    assert (d2(res["unpaid_total"]), d2(res["refund"]), res["refund_bill_pending"]) == (D("633.33"), D("-433.33"), False)
    assert [(r["bill_id"], d2(r["amount"])) for r in res["offset_bills"]] == [(comp["id"], D("200.00"))]
    assert [(r["bill_id"], d2(r["amount"])) for r in res["manual_offset_bills"]] == [(comp["id"], D("200.00"))]
    after = api.bill(comp["id"])
    assert (d2(after["amount_received"]), after["status"], after["effective_status"]) == (D("200.00"), "partial", "overdue")
    sett = one_bill(api, L["id"], "rent", "2026-09")
    assert (d2(sett["amount_due"]), d2(sett["amount_received"]), sett["due_date"]) == (D("333.33"), D("0.00"), "2026-09-10")
    assert "另付 433.33" in res["note"]
    assert d2(api.lease(L["id"])["unpaid_amount"]) == D("433.33")
    assert_invariants_green(api, "手工赔偿押金不够")


@pytest.mark.parametrize("amount,code", [("-1", 422), ("abc", 422), ("100000000.00", 422), ("1e12", 422)])
def test_compensation_validation(api, amount, code):
    L = lease_with_deposit(api, start=date(2026, 9, 1))
    r = api.post(f"/leases/{L['id']}/checkout", {"checkout_date": "2026-09-10", "compensation": amount})
    assert r.status_code == code, r.text
    assert api.lease(L["id"])["status"] in ("active", "expiring")


def test_compensation_three_decimals_rounds_half_up(api):
    L = lease_with_deposit(api, rent="1000", deposit="2000")
    res = api.checkout_ok(L["id"], date(2026, 9, 10), compensation="777.775")
    assert d2(res["compensation"]) == D("777.78")
    assert d2(one_bill(api, L["id"], "compensation")["amount_due"]) == D("777.78")


def test_checkout_remark_is_appended_and_length_limited(api):
    L = lease_with_deposit(api, start=date(2026, 9, 1))
    r = api.post(f"/leases/{L['id']}/checkout", {"checkout_date": "2026-09-10", "remark": "x" * 201})
    assert r.status_code == 422
    api.checkout_ok(L["id"], date(2026, 9, 10), remark="钥匙已收回")
    assert "钥匙已收回" in api.lease(L["id"])["remark"] and "退租结算 2026-09-10" in api.lease(L["id"])["remark"]


# ================================================================== 减免带入
def test_manual_discount_is_carried_proportionally(api):
    """9 月租金 1000 手工改为 900（discount −100），9/10 退租：折算 333.33 + 减免 −100×333.33÷1000 = −33.33 → 应收 300.00；
    欠 300 由押金抵扣，应退 1000−300 = 700.00（不是不带减免的 333.33 / 666.67）。"""
    L = lease_with_deposit(api, rent="1000", deposit="1000")
    api.generate("2026-09")
    b = one_bill(api, L["id"], "rent", "2026-09")
    assert api.put(f"/bills/{b['id']}", {"amount_due": "900.00"}).status_code == 200
    res = api.checkout_ok(L["id"], date(2026, 9, 10))
    assert (d2(res["unpaid_total"]), d2(res["refund"]), d2(res["prorated_rent"])) == (D("300.00"), D("700.00"), D("333.33"))
    sett = one_bill(api, L["id"], "rent", "2026-09")
    assert d2(sett["amount_due"]) == D("300.00")
    assert sum(d2(l["amount"]) for l in sett["charge_lines"]) == D("300.00")


def test_discount_larger_than_prorated_rent_is_capped(api):
    """月租 1000 的 9 月单手工减到 100（discount −900），9/10 退租：减免带入 −900×333.33÷1000 = −299.997 → −300.00，
    结算 333.33 − 300.00 = 33.33（减免不会把应收压成负数）。"""
    L = lease_with_deposit(api, rent="1000", deposit="1000")
    api.generate("2026-09")
    b = one_bill(api, L["id"], "rent", "2026-09")
    assert api.put(f"/bills/{b['id']}", {"amount_due": "100.00"}).status_code == 200
    res = api.checkout_ok(L["id"], date(2026, 9, 10))
    assert d2(res["unpaid_total"]) == D("33.33") and d2(res["refund"]) == D("966.67")


# ================================================================== 超期居住
def test_overstay_months_billed_full_and_checkout_month_prorated(api):
    """合同 3/1~6/30 到期未退，月租 1200，押金 1200：7、8、9 月各按整月 1200 出账（备注「超期占用」）；
    7 月已收，8、9 月未收；9/15 退租：9 月折算 1200×15÷30 = 600；欠 8 月 1200 + 9 月 600 = 1800；
    押金 1200 先抵 8 月，9 月仍欠 600；应退 1200−1800 = −600。"""
    L = lease_with_deposit(api, rent="1200", start=date(2026, 3, 1), end=date(2026, 6, 30), deposit="1200")
    for m in ("03", "04", "05", "06"):
        api.generate(f"2026-{m}")
        api.pay_ok(one_bill(api, L["id"], "rent", f"2026-{m}")["id"], "1200.00")
    for m in ("07", "08", "09"):
        api.generate(f"2026-{m}")
    assert api.lease(L["id"])["status"] == "expired"
    over = {m: one_bill(api, L["id"], "rent", f"2026-{m}") for m in ("07", "08", "09")}
    for m, b in over.items():
        assert d2(b["amount_due"]) == D("1200.00"), m
        assert "超期占用" in (b["remark"] or ""), (m, b["remark"])
    api.pay_ok(over["07"]["id"], "1200.00")
    res = api.checkout_ok(L["id"], date(2026, 9, 15))
    assert (d2(res["unpaid_total"]), d2(res["refund"]), d2(res["prorated_rent"]), res["occupied_days"]) == (
        D("1800.00"), D("-600.00"), D("600.00"), 15)
    aug = one_bill(api, L["id"], "rent", "2026-08")
    sep = one_bill(api, L["id"], "rent", "2026-09")
    assert (d2(aug["amount_received"]), aug["status"]) == (D("1200.00"), "paid")
    assert (d2(sep["amount_due"]), d2(sep["amount_received"])) == (D("600.00"), D("0.00"))
    assert api.lease(L["id"])["status"] == "terminated"
    assert_invariants_green(api, "超期居住退租")


# ================================================================== 终读 / 回退 / 水费
def _reading(api, room_id, value, day, month):
    return api.post("/meter-readings", {"room_id": room_id, "meter_type": "electric", "reading": str(value),
                                         "reading_date": str(day), "billing_month": month})


def _lease_with_meter(api, rent="1000", deposit="1000", start=date(2026, 8, 1), baseline="500"):
    from t2_util import new_room, new_tenant
    room = new_room(api, rent=rent, prefix=P)
    r = _reading(api, room["id"], baseline, date(2026, 7, 31), "2026-07")
    assert r.status_code == 200, r.text
    L = lease_with_deposit(api, rent=rent, start=start, deposit=deposit, room=room)
    return L, room


def test_final_reading_billed_by_chain_previous_reading(api):
    """电价 1.50。7/31 基准 500（空置期）；8/30 抄 620（用量 120 → 180.00，并入 8 月综合单 1000+180，已收）；
    9/20 退租带终读 700：用量 700−620 = 80 → 120.00；9 月未收：折算 666.67 + 电费 120.00 = 786.67；
    押金 1000 抵扣 → 应退 213.33。"""
    L, room = _lease_with_meter(api)
    assert _reading(api, room["id"], 620, date(2026, 8, 30), "2026-08").status_code == 200
    api.generate("2026-08")
    aug = one_bill(api, L["id"], "rent", "2026-08")
    assert d2(aug["amount_due"]) == D("1180.00"), aug["detail"]
    api.pay_ok(aug["id"], "1180.00")
    api.generate("2026-09")
    res = api.post(f"/leases/{L['id']}/checkout", {"checkout_date": "2026-09-20", "electric_reading": "700"})
    res = api.data(res)
    assert (d2(res["prorated_rent"]), d2(res["unpaid_total"]), d2(res["refund"])) == (D("666.67"), D("786.67"), D("213.33"))
    sett = one_bill(api, L["id"], "rent", "2026-09")
    assert d2(sett["amount_due"]) == D("786.67")
    lines = {l["code"]: d2(l["amount"]) for l in sett["charge_lines"]}
    assert lines == {"rent": D("666.67"), "electric": D("120.00")}
    assert_invariants_green(api, "终读退租")


def test_final_reading_below_already_recorded_mid_month_reading_is_rejected(api):
    """U-09（上一轮 BUG-11，已修）：电价 1.50。7/31 基准 500；8/30 抄 620；9/12 已抄 660（用量 40 → 60.00，同步进 9 月单）。
    9/15 退租填终读 625：低于本月已录 660 → 400 checkout_reading_below_last（预览同样拒绝），整笔回滚、读数不被覆盖。
    终读 = 660（等于已录）可以：9 月 = 租金 1000×15÷30 = 500.00 + 电费 (660−620)×1.5 = 60.00 = 560.00；押金 1000 → 应退 440.00。"""
    L, room = _lease_with_meter(api)
    _reading(api, room["id"], 620, date(2026, 8, 30), "2026-08")
    api.generate("2026-08")
    api.pay_ok(one_bill(api, L["id"], "rent", "2026-08")["id"], "1180.00")
    api.generate("2026-09")
    assert _reading(api, room["id"], 660, date(2026, 9, 12), "2026-09").status_code == 200
    before = [(b["id"], b["status"], d2(b["amount_due"])) for b in api.bills(L["id"])]
    for dry in ("true", "false"):
        r = api.post(f"/leases/{L['id']}/checkout", {"checkout_date": "2026-09-15", "electric_reading": "625"}, dry_run=dry)
        assert r.status_code == 400 and r.json()["error"] == "checkout_reading_below_last", (dry, r.text)
        assert "660" in r.json()["message"], r.text
    assert before == [(b["id"], b["status"], d2(b["amount_due"])) for b in api.bills(L["id"])]
    sep = [x for x in api.data(api.get("/meter-readings", room_id=room["id"], page_size=50))["items"] if x["billing_month"] == "2026-09"]
    assert [(d2(x["reading"]), x["reading_date"]) for x in sep] == [(D("660.00"), "2026-09-12")], "被拒的终读不得覆盖已录读数"
    res = api.data(api.post(f"/leases/{L['id']}/checkout", {"checkout_date": "2026-09-15", "electric_reading": "660"}))
    assert (d2(res["unpaid_total"]), d2(res["refund"])) == (D("560.00"), D("440.00"))
    assert_invariants_green(api, "终读等于已录读数")


def _meter_lease_with_sep12_reading(api):
    L, room = _lease_with_meter(api)
    _reading(api, room["id"], 620, date(2026, 8, 30), "2026-08")
    api.generate("2026-08")
    api.pay_ok(one_bill(api, L["id"], "rent", "2026-08")["id"], "1180.00")
    api.generate("2026-09")
    assert _reading(api, room["id"], 660, date(2026, 9, 12), "2026-09").status_code == 200
    return L, room


def test_backdated_checkout_before_recorded_mid_month_reading_with_plausible_final(api):
    """补办退租：9/12 已录 660，退租日 9/10（早于那条读数）填终读 640（≤ 660，物理上可能）：
    8/30 读数 620 → 9 月电费 (640−620)×1.5 = 30.00；结算：租金 1000×10÷30 = 333.33 + 30.00 = 363.33；押金 1000 → 应退 636.67。"""
    L, room = _meter_lease_with_sep12_reading(api)
    res = api.data(api.post(f"/leases/{L['id']}/checkout", {"checkout_date": "2026-09-10", "electric_reading": "640"}))
    assert (d2(res["unpaid_total"]), d2(res["refund"])) == (D("363.33"), D("636.67")), res
    assert_invariants_green(api, "终读早于已录读数")


def test_backdated_checkout_final_reading_above_later_recorded_reading_is_rejected(api):
    """BUG-NEW-01（已修）：9/12 已录 660（本合同、本月），退租日 9/10 填终读 670：电表不会倒转，9/10 的读数不可能大于 9/12 的 660
    → 400 checkout_reading_above_next（预览同样拒绝），整笔回滚、9/12 的 660 不被覆盖。
    终读 660（等于后一条）可以：电费 (660−620)×1.5 = 60.00；结算 333.33 + 60.00 = 393.33；押金 1000 → 应退 606.67；
    9/12 的 660 原样保留、改记空置期（lease_id 为空），它的上次读数接到 9/10 的终读 660 → 用量 0。"""
    L, room = _meter_lease_with_sep12_reading(api)
    for dry in ("true", "false"):
        r = api.post(f"/leases/{L['id']}/checkout", {"checkout_date": "2026-09-10", "electric_reading": "670"}, dry_run=dry)
        assert r.status_code == 400 and r.json()["error"] == "checkout_reading_above_next", (dry, r.text)
        assert "660" in r.json()["message"], r.text
    sep = [x for x in api.data(api.get("/meter-readings", room_id=room["id"], page_size=50))["items"] if x["billing_month"] == "2026-09"]
    assert [(d2(x["reading"]), x["reading_date"]) for x in sep] == [(D("660.00"), "2026-09-12")], "被拒的终读不得覆盖已录读数"
    res = api.data(api.post(f"/leases/{L['id']}/checkout", {"checkout_date": "2026-09-10", "electric_reading": "660"}))
    assert (d2(res["unpaid_total"]), d2(res["refund"])) == (D("393.33"), D("606.67")), res
    sep = sorted(
        ((x["reading_date"], d2(x["reading"]), x["lease_id"], d2(x["usage_amount"]))
         for x in api.data(api.get("/meter-readings", room_id=room["id"], page_size=50))["items"] if x["billing_month"] == "2026-09"),
    )
    assert sep == [("2026-09-10", D("660.00"), L["id"], D("40.00")), ("2026-09-12", D("660.00"), None, D("0.00"))], sep
    assert_invariants_green(api, "补办退租终读等于后一条读数")


def test_checkout_without_final_reading_falls_back_to_recorded_amount(api):
    """9/12 已抄表 660（上次 620，用量 40 → 60.00，同步进未收的 9 月单）；9/15 退租不带终读：
    结算 租金 1000×15÷30 = 500.00 + 电费 60.00（回退已录金额，不按 0 计）= 560.00；押金 1000 → 应退 440.00。"""
    L, room = _lease_with_meter(api)
    _reading(api, room["id"], 620, date(2026, 8, 30), "2026-08")
    api.generate("2026-08")
    api.pay_ok(one_bill(api, L["id"], "rent", "2026-08")["id"], "1180.00")
    api.generate("2026-09")
    assert _reading(api, room["id"], 660, date(2026, 9, 12), "2026-09").status_code == 200
    res = api.checkout_ok(L["id"], date(2026, 9, 15))
    assert (d2(res["unpaid_total"]), d2(res["refund"]), d2(res["prorated_rent"])) == (D("560.00"), D("440.00"), D("500.00"))


def test_final_reading_below_last_rejected_atomically(api):
    L, room = _lease_with_meter(api)
    _reading(api, room["id"], 620, date(2026, 8, 30), "2026-08")
    api.generate("2026-08")
    api.generate("2026-09")
    before = [(b["id"], b["status"], d2(b["amount_due"])) for b in api.bills(L["id"])]
    r = api.post(f"/leases/{L['id']}/checkout", {"checkout_date": "2026-09-20", "electric_reading": "600"})
    assert r.status_code == 400 and r.json()["error"] == "checkout_reading_below_last", r.text
    assert before == [(b["id"], b["status"], d2(b["amount_due"])) for b in api.bills(L["id"])], "校验失败整笔回滚"
    assert api.lease(L["id"])["status"] in ("active", "expiring")


def test_checkout_water_by_persons_amount_and_validation(api):
    """水费大人 15 / 小孩 5（默认）。2 大 1 小 = 35.00；直接填 7.50；人数与金额同时给 / 只给小孩 / 大人 21 → 422。"""
    for kw, water in (({"water_adults": 2, "water_children": 1}, D("35.00")), ({"water_amount": "7.50"}, D("7.50")),
                      ({"water_adults": 3}, D("45.00"))):
        L = lease_with_deposit(api, rent="1000", deposit="1000")
        api.generate("2026-09")
        res = api.checkout_ok(L["id"], date(2026, 9, 20), **kw)
        # 住 20 天 666.67 + 水费
        assert d2(res["unpaid_total"]) == D("666.67") + water and d2(res["refund"]) == D("1000") - D("666.67") - water, (kw, res)
        sett = one_bill(api, L["id"], "rent", "2026-09")
        assert {l["code"]: d2(l["amount"]) for l in sett["charge_lines"]}["water"] == water
    L = lease_with_deposit(api, rent="1000", deposit="1000")
    for body in ({"water_adults": 1, "water_amount": "5"}, {"water_children": 1}, {"water_adults": 21}, {"water_amount": "-1"}):
        r = api.post(f"/leases/{L['id']}/checkout", {"checkout_date": "2026-09-20", **body})
        assert r.status_code == 422, (body, r.text)
    assert api.lease(L["id"])["status"] in ("active", "expiring")


# ================================================================== 手工开的水费/电费单与退租（U-01，上一轮 BUG-02，已修）
def _manual_utility_case(api, kind="electric"):
    """押金 1000，9 月租金未收；手工开一张 120 的「电费」/「水费」单（应缴日 9/10）。"""
    L = lease_with_deposit(api, rent="1000", deposit="1000")
    api.generate("2026-09")
    m = api.manual_bill(L["id"], "120.00", date(2026, 9, 10), type_=kind, period="2026-09", remark=f"手工{kind}")
    return L, m


@pytest.mark.parametrize("kind", ["electric", "water"])
def test_unpaid_manual_electric_or_water_bill_must_not_vanish_at_checkout(api, kind):
    """手工「电费/水费」单 120 未收，9/20 退租（没有读数）：手工单不是抄表单，不作废、不重算，是普通欠款（U-01 / D3）。
    欠缴 = 折算租金 666.67 + 手工单 120 = 786.67；押金 1000 全抵后应退 213.33。
    抵扣顺序按 (账期, 应缴日)：手工单应缴日 9/10 早于结算单的 9/20 → offset_bills = [手工单 120, 结算租金 666.67]；
    manual_offset_bills 只列手工单。"""
    L, m = _manual_utility_case(api, kind)
    res = api.checkout_ok(L["id"], date(2026, 9, 20))
    after = api.bill(m["id"])
    assert after["status"] == "paid" and d2(after["amount_due"]) == D("120.00"), f"手工{kind}费单：{after['status']} {after['remark']}"
    assert [(f["pay_method"], d2(f["amount"])) for f in after["payments"]] == [("deposit", D("120.00"))]
    assert {l["code"]: d2(l["amount"]) for l in after["charge_lines"]} == {kind: D("120.00")}
    assert (d2(res["unpaid_total"]), d2(res["overpaid"]), d2(res["refund"])) == (D("786.67"), D("0.00"), D("213.33")), res
    sett = one_bill(api, L["id"], "rent", "2026-09")
    assert [(r["bill_id"], d2(r["amount"])) for r in res["offset_bills"]] == [(m["id"], D("120.00")), (sett["id"], D("666.67"))]
    assert [(r["bill_id"], r["type"], d2(r["amount"])) for r in res["manual_offset_bills"]] == [(m["id"], kind, D("120.00"))]
    assert {l["code"]: d2(l["amount"]) for l in sett["charge_lines"]} == {"rent": D("666.67")}, "结算单不得把手工单金额当水电并进来"
    assert_invariants_green(api, f"手工{kind}单退租")


def test_partly_paid_manual_electric_bill_must_keep_its_balance_at_checkout(api):
    """手工电费 120 已收 50，9/20 退租：余额 70 是欠款，不是多缴。欠缴 = 666.67 + 70 = 736.67；应退 1000 − 736.67 = 263.33。
    手工单：现金 50 + 押金抵扣 70 结清，应收仍是 120（不被压成已收额）。"""
    L, m = _manual_utility_case(api, "electric")
    api.pay_ok(m["id"], "50.00")
    res = api.checkout_ok(L["id"], date(2026, 9, 20))
    assert (d2(res["overpaid"]), d2(res["unpaid_total"]), d2(res["refund"])) == (D("0.00"), D("736.67"), D("263.33")), res
    after = api.bill(m["id"])
    assert (d2(after["amount_due"]), d2(after["amount_received"]), after["status"]) == (D("120.00"), D("120.00"), "paid")
    assert sorted((f["pay_method"], d2(f["amount"])) for f in after["payments"]) == [("cash", D("50.00")), ("deposit", D("70.00"))]
    assert [(r["bill_id"], d2(r["amount"])) for r in res["manual_offset_bills"]] == [(m["id"], D("70.00"))]


def test_fully_paid_manual_water_bill_must_not_be_refunded_at_checkout(api):
    """手工水费 120 已全额收清，9/20 退租：租客正当缴纳的费用，不退、不抵扣、不进清单。欠缴 666.67，应退 333.33，多缴 0。"""
    L, m = _manual_utility_case(api, "water")
    api.pay_ok(m["id"], "120.00")
    res = api.checkout_ok(L["id"], date(2026, 9, 20))
    assert (d2(res["overpaid"]), d2(res["unpaid_total"]), d2(res["refund"])) == (D("0.00"), D("666.67"), D("333.33")), res
    assert res["manual_offset_bills"] == []
    after = api.bill(m["id"])
    assert (d2(after["amount_due"]), d2(after["amount_received"]), after["status"]) == (D("120.00"), D("120.00"), "paid")
    assert "overpaid_out" not in (after["detail"] or {})


def test_manual_bill_with_period_after_checkout_is_still_deducted_but_future_rent_voided(api):
    """D3「不论账期」：8/1 起租，9/29 补办退租、退租日 8/20；退租前手工开了一张 9 月的「其他」单 80（应缴日 9/5）：
    它仍是真实债务，从押金扣；而 9 月的出账租金单（未收）随「作废未来账期」作废，不进欠缴。
    8 月未收：结算 1000×20÷31 = 645.16（应缴日 8/20）；欠缴 = 645.16 + 80 = 725.16；应退 1000 − 725.16 = 274.84；
    抵扣顺序按账期：8 月结算单 645.16 在前，9 月手工单 80 在后。"""
    L = lease_with_deposit(api, rent="1000", start=date(2026, 8, 1), deposit="1000")
    api.generate("2026-08")
    api.generate("2026-09")
    sep_rent = one_bill(api, L["id"], "rent", "2026-09")
    m = api.manual_bill(L["id"], "80.00", date(2026, 9, 5), type_="other", period="2026-09")
    res = api.checkout_ok(L["id"], date(2026, 8, 20))
    assert (d2(res["unpaid_total"]), d2(res["refund"])) == (D("725.16"), D("274.84")), res
    sett = one_bill(api, L["id"], "rent", "2026-08")
    assert (d2(sett["amount_due"]), sett["due_date"]) == (D("645.16"), "2026-08-20")
    assert [(r["bill_id"], d2(r["amount"])) for r in res["offset_bills"]] == [(sett["id"], D("645.16")), (m["id"], D("80.00"))]
    assert [r["bill_id"] for r in res["manual_offset_bills"]] == [m["id"]]
    assert api.bill(sep_rent["id"])["status"] == "voided"
    assert api.bill(m["id"])["status"] == "paid"
    assert_invariants_green(api, "未来账期手工单")


def test_manual_other_gas_network_bills_are_treated_as_plain_arrears(api):
    """手工「其他 / 燃气费 / 网费」单不是抄表单：退租时作为普通欠缴由押金抵扣（对照上面的电/水费）。
    押金 1000，9 月租金未收；手工 其他 60 + 燃气 40 + 网费 20（都未收，应缴日 9/10）；9/20 退租：
    欠缴 666.67 + 60 + 40 + 20 = 786.67；应退 213.33。"""
    L = lease_with_deposit(api, rent="1000", deposit="1000")
    api.generate("2026-09")
    for t, amt in (("other", "60.00"), ("gas", "40.00"), ("network", "20.00")):
        api.manual_bill(L["id"], amt, date(2026, 9, 10), type_=t, period="2026-09")
    res = api.checkout_ok(L["id"], date(2026, 9, 20))
    assert (d2(res["unpaid_total"]), d2(res["refund"])) == (D("786.67"), D("213.33"))
    for b in api.bills(L["id"]):
        if b["type"] in ("other", "gas", "network"):
            assert b["status"] == "paid"
    assert_invariants_green(api, "手工杂费退租")


# ================================================================== 退租后的收尾
def test_after_checkout_future_unpaid_bills_voided_and_room_released(api):
    """退租日之后账期的未收单作废；房间释放（空置）；退租后对旧单收款仍按账务规则（已作废不能收）。"""
    L = lease_with_deposit(api, rent="1000", start=date(2026, 8, 1), deposit="1000")
    for p in ("2026-08", "2026-09"):
        api.generate(p)
    api.pay_ok(one_bill(api, L["id"], "rent", "2026-08")["id"], "1000.00")
    sep_before = one_bill(api, L["id"], "rent", "2026-09")
    res = api.checkout_ok(L["id"], date(2026, 8, 20))
    # 8 月已收整月：折算 1000×20÷31 = 645.16，多缴 354.84，应退 1000+354.84 = 1354.84
    assert (d2(res["prorated_rent"]), d2(res["overpaid"]), d2(res["refund"])) == (D("645.16"), D("354.84"), D("1354.84"))
    assert api.bill(sep_before["id"])["status"] == "voided"
    r = api.pay(sep_before["id"], "10.00")
    assert r.status_code == 400 and r.json()["error"] == "bill_already_voided"
    rooms = api.data(api.get("/rooms", keyword=L["_room"]["room_no"], page_size=5))["items"]
    assert [x["status"] for x in rooms if x["room_no"] == L["_room"]["room_no"]] == ["vacant"]
    conservation_basic(api, [L["id"]])
    assert_invariants_green(api, "退租收尾")


# ================================================================== 金额上限：应退超列宽拆单（U-23，上一轮 BUG-06，已修）
def test_checkout_whose_refund_exceeds_money_max_is_split_into_two_refund_bills(api):
    """租金、押金都是上限 99999999.99（清单 SC-61 同形态，用自建房间）：9 月租金整月已收，9/15 退租：
    折算 99999999.99×15÷30 = 49999999.995 → 50000000.00；多缴 99999999.99 − 50000000.00 = 49999999.99；
    应退 = 押金 99999999.99 + 多缴 49999999.99 = 149999999.98 > 上限 → 拆成 99999999.99 + 49999999.99 两张退还单，
    多缴从最后一张往前记：第 2 张 detail.overpaid = 49999999.99，第 1 张 0（CONTEXT「应退拆单」）。
    预览与正式一致；来源单应收 = 50000000.00、overpaid_out = 49999999.99；两张都退完后台账押金部分 +99999999.99、多缴部分 +49999999.99。"""
    L = lease_with_deposit(api, rent="99999999.99", deposit="99999999.99")
    api.generate("2026-09")
    api.pay_ok(one_bill(api, L["id"], "rent", "2026-09")["id"], "99999999.99")
    l0 = api.ledger()
    pre = api.data(api.post(f"/leases/{L['id']}/checkout", {"checkout_date": "2026-09-15"}, dry_run="true"))
    res = api.checkout_ok(L["id"], date(2026, 9, 15))
    assert (d2(res["prorated_rent"]), d2(res["overpaid"]), d2(res["refund"]), res["refund_bill_pending"]) == (
        D("50000000.00"), D("49999999.99"), D("149999999.98"), True)
    assert len(res["bills_created"]) == 2, res["bills_created"]  # 已收的 9 月单原单改写，不新开；只开 2 张退还单
    assert pre["bills_created"] == res["bills_created"] and d2(pre["refund"]) == d2(res["refund"])
    refunds = sorted(bills_of(api, L["id"], "deposit_refund"), key=lambda b: b["id"])
    assert [(d2(b["amount_due"]), d2((b["detail"] or {}).get("overpaid", 0))) for b in refunds] == [
        (D("99999999.99"), D("0.00")), (D("49999999.99"), D("49999999.99"))]
    rent = one_bill(api, L["id"], "rent", "2026-09")
    assert (d2(rent["amount_due"]), d2(rent["amount_received"]), d2(rent["detail"]["overpaid_out"])) == (
        D("50000000.00"), D("99999999.99"), D("49999999.99"))
    for b in refunds:
        api.data(api.refund(b["id"]))
    l1 = api.ledger()
    assert d2(l1["refunded"]) - d2(l0["refunded"]) == D("99999999.99")
    assert d2(l1["refunded_overpaid"]) - d2(l0["refunded_overpaid"]) == D("49999999.99")
    assert d2(l1["holding"]) - d2(l0["holding"]) == D("-99999999.99")
    p, r = real_cash(api, [L["id"]])
    assert p - r == D("50000000.00"), "租客净付 = 住 15 天的租金"
    assert_invariants_green(api, "应退拆单")
