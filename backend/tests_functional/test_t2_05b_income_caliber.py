"""T2-05b：退租相关的收入口径（押金抵扣转收入、退回的多缴冲回、多缴挪抵不重复计收入）。

用 /reports/income 的「前后差」：只看自己造的合同带来的变化。
- received（到账月，收付实现制）：收入类流水之和，减去退租账期退回给租客的多缴；押金抵扣流水计入，多缴挪抵流水不计。
- due / period_received（按账期，E1）：每张单 应收 / least(已收, 应收)。退租不再 floor：多缴来源单应收 = 公平值，
  所以「将随押金退还的多缴」与「挪去抵欠的多缴」在账期口径里都自动不计（CONTEXT「多缴」、ADR-0005 补充 E1）。
- 分桶（D-04 已修）：多缴来源单的收款落在应收以内的部分按行项目比例分桶，超出应收的多缴记租金桶，与冲回对称。
2026-10 第二轮：上一轮把「应收不降」记成特征用例（口径待确认），现按 E1 改为断言正确口径。
"""
from datetime import date
from decimal import Decimal as D

from t2_util import api, assert_invariants_green, d2, new_lease, one_bill  # noqa: F401

P = "T2I"


def inc(api, month):
    rows = api.data(api.get("/reports/income", months=12))["rows"]
    row = [r for r in rows if r["month"] == month][0]
    return {k: d2(v) for k, v in row.items() if k not in ("month",)}


def delta(a, b):
    return {k: b[k] - a[k] for k in a}


def test_prepaid_month_checkout_overpaid_is_reversed_in_cash_basis_only(api):
    """租金 1500，押金 3000，9 月整月已收 1500，9/12 退租：折算 600，多缴 900 退给租客。
    到账月：收租金 +1500 再冲回多缴 −900 → rent_received/received +600，overpaid_returned +900；
    按账期（E1）：来源单应收降到 600 → due +600、period_received = least(1500, 600) = +600。押金单不进收入。"""
    api.generate("2026-09")
    a = inc(api, "2026-09")
    L = new_lease(api, rent="1500", start=date(2026, 9, 1), end=date(2027, 8, 31), deposit="3000", electric_deposit="0", prefix=P)
    api.pay_ok(one_bill(api, L["id"], "deposit")["id"], "3000.00")
    api.generate("2026-09")
    api.pay_ok(one_bill(api, L["id"], "rent", "2026-09")["id"], "1500.00")
    api.checkout_ok(L["id"], date(2026, 9, 12))
    d = delta(a, inc(api, "2026-09"))
    assert d["rent_received"] == D("600.00") and d["utility_received"] == D("0.00") and d["other_received"] == D("0.00")
    assert d["overpaid_returned"] == D("900.00") and d["received"] == D("600.00")
    assert d["due"] == D("600.00") and d["period_received"] == D("600.00")
    # 三桶之和 == received（精确到分）
    now = inc(api, "2026-09")
    assert now["rent_received"] + now["utility_received"] + now["other_received"] == now["received"]


def test_unpaid_month_deposit_offset_counts_as_income_once(api):
    """租金 1500 未收，押金 3000，9/12 退租：欠 600 由押金抵扣 → 到账月 +600（押金转收入）；
    整月单 1500 作废、结算单 600：due +600，period_received +600；无多缴。"""
    api.generate("2026-09")
    a = inc(api, "2026-09")
    L = new_lease(api, rent="1500", start=date(2026, 9, 1), end=date(2027, 8, 31), deposit="3000", electric_deposit="0", prefix=P)
    api.pay_ok(one_bill(api, L["id"], "deposit")["id"], "3000.00")
    api.generate("2026-09")
    api.checkout_ok(L["id"], date(2026, 9, 12))
    d = delta(a, inc(api, "2026-09"))
    assert d["received"] == D("600.00") and d["rent_received"] == D("600.00") and d["overpaid_returned"] == D("0.00")
    assert d["due"] == D("600.00") and d["period_received"] == D("600.00")


def test_overpaid_moved_to_pay_arrears_is_not_new_income_in_cash_basis(api):
    """押金 300；8 月租金 1000 未收；9 月整月 1000 已收；9/20 退租：折算 666.67，多缴 333.33；
    押金先抵 8 月 300，多缴再抵 8 月 333.33（挪抵不是新收入）。真实现金收入 = 租金 1000（9 月）+ 押金转收入 300 = 1300。
    到账月（9 月）received +1300；8 月到账月 +0；overpaid_returned 0（没有退款单，多缴被抵欠用掉）。
    按账期（E1）：8 月 due +1000 / period_received +633.33（押金 300 + 挪抵 333.33）；9 月来源单应收降到 666.67：
    due +666.67 / period_received = least(1000, 666.67) = +666.67；两期合计 1300 = 现金，不重复计。"""
    api.generate("2026-08"), api.generate("2026-09")
    a8, a9 = inc(api, "2026-08"), inc(api, "2026-09")
    L = new_lease(api, rent="1000", start=date(2026, 8, 1), end=date(2027, 7, 31), deposit="300", electric_deposit="0", prefix=P)
    api.pay_ok(one_bill(api, L["id"], "deposit")["id"], "300.00")
    api.generate("2026-08"), api.generate("2026-09")
    api.pay_ok(one_bill(api, L["id"], "rent", "2026-09")["id"], "1000.00")
    res = api.checkout_ok(L["id"], date(2026, 9, 20))
    assert (d2(res["unpaid_total"]), d2(res["overpaid"]), d2(res["refund"])) == (D("1000.00"), D("333.33"), D("-366.67"))
    d8, d9 = delta(a8, inc(api, "2026-08")), delta(a9, inc(api, "2026-09"))
    assert d9["received"] == D("1300.00") and d9["overpaid_returned"] == D("0.00")
    assert d8["received"] == D("0.00")
    assert d8["due"] == D("1000.00") and d8["period_received"] == D("633.33")
    assert d9["due"] == D("666.67") and d9["period_received"] == D("666.67")
    assert d8["period_received"] + d9["period_received"] == d9["received"] + d8["received"] == D("1300.00")
    assert_invariants_green(api, "多缴挪抵")


def test_overpaid_source_bill_with_water_line_income_buckets(api):
    """D-04（G1 已修）：9 月综合单 = 租金 1000 + 水费 15（录 1 个大人）= 1015，已收清；9/20 退租不带终读：
    公平值 = 666.67 + 15 = 681.67，多缴 333.33（全是预收租金）随押金退回。
    到账月 9 月：rent_received +666.67、utility_received +15.00、other 0、overpaid_returned +333.33、received +681.67；
    按账期：due +681.67、period_received +681.67。（旧算法按 收款÷应收 放大每一行，再从租金桶冲回，水电桶会被高估。）"""
    api.generate("2026-09")
    a = inc(api, "2026-09")
    L = new_lease(api, rent="1000", start=date(2026, 9, 1), end=date(2027, 8, 31), deposit="1000", electric_deposit="0", prefix=P)
    api.pay_ok(one_bill(api, L["id"], "deposit")["id"], "1000.00")
    r = api.post("/water-charges/batch", {"period": "2026-09", "items": [{"lease_id": L["id"], "adults": 1}]})
    assert r.status_code == 200 and not r.json()["data"]["errors"], r.text
    api.generate("2026-09")
    b = one_bill(api, L["id"], "rent", "2026-09")
    assert d2(b["amount_due"]) == D("1015.00"), b["detail"]
    api.pay_ok(b["id"], "1015.00")
    res = api.checkout_ok(L["id"], date(2026, 9, 20))
    assert (d2(res["overpaid"]), d2(res["refund"])) == (D("333.33"), D("1333.33"))
    after = api.bill(b["id"])
    assert {l["code"]: d2(l["amount"]) for l in after["charge_lines"]} == {"rent": D("666.67"), "water": D("15.00")}
    d = delta(a, inc(api, "2026-09"))
    assert (d["rent_received"], d["utility_received"], d["other_received"]) == (D("666.67"), D("15.00"), D("0.00")), d
    assert (d["overpaid_returned"], d["received"], d["due"], d["period_received"]) == (
        D("333.33"), D("681.67"), D("681.67"), D("681.67")), d
    assert_invariants_green(api, "多缴来源单分桶")
