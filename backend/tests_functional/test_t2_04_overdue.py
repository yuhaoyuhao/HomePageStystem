"""T2-04：逾期与账龄。

做法：全局数字（工作台 KPI / 账龄分桶）用「前后差」断言，只看我自己造的账单带来的变化；
逾期天数 = 今天(2026-09-29) − 应缴日 − 宽限天数；应缴日 < 今天 − 宽限 才算逾期；桶：1-30 / 31-60 / 61-90 / 90 天以上。
宽限天数会被改成 3 做对照，每个用例 finally 里还原为 0。
"""
from datetime import date, timedelta
from decimal import Decimal as D

import pytest

from conftest import TODAY
from t2_util import (  # noqa: F401
    Api, api, sapi, assert_invariants_green, d2, new_lease, one_bill, bills_of, conservation_basic,
)

BUCKETS = ["1-30天", "31-60天", "61-90天", "90天以上"]


def snap(api: Api):
    d = api.dash("2026-09")
    return {
        "count": d["kpi"]["overdue_count"], "amount": d2(d["kpi"]["overdue_amount"]),
        "aging": {b["label"]: (b["count"], d2(b["amount"])) for b in d["aging"]},
    }


def diff(a, b):
    out = {"count": b["count"] - a["count"], "amount": b["amount"] - a["amount"], "aging": {}}
    for k in BUCKETS:
        out["aging"][k] = (b["aging"][k][0] - a["aging"][k][0], b["aging"][k][1] - a["aging"][k][1])
    return out


@pytest.fixture(scope="module")
def lease(api):
    return new_lease(api, rent="1000", start=date(2026, 9, 1), end=date(2027, 8, 31))


def mk(api, lease, amount, days_overdue, type_="other"):
    due = TODAY - timedelta(days=days_overdue)
    return api.manual_bill(lease["id"], amount, due, type_=type_, period=due.strftime("%Y-%m"))


@pytest.fixture()
def grace3(api):
    r = api.config(overdue_grace_days=3)
    assert r.status_code == 200, r.text
    yield
    r = api.config(overdue_grace_days=0)
    assert r.status_code == 200, r.text
    assert api.dash()["kpi"]["overdue_count"] >= 0


def test_boundaries_with_grace_0_bucket_deltas(api, lease):
    """逾期 1/30/31/60/61/90/91 天各一张；应缴日=今天、明天各一张（不逾期）。"""
    before = snap(api)
    amounts = {1: "1.01", 30: "2.30", 31: "3.31", 60: "4.60", 61: "5.61", 90: "6.90", 91: "7.91", 0: "8.00", -1: "9.00"}
    made = {d: mk(api, lease, a, d) for d, a in amounts.items()}
    got = diff(before, snap(api))
    assert got["count"] == 7
    assert got["amount"] == D("1.01") + D("2.30") + D("3.31") + D("4.60") + D("5.61") + D("6.90") + D("7.91")
    assert got["aging"]["1-30天"] == (2, D("1.01") + D("2.30"))
    assert got["aging"]["31-60天"] == (2, D("3.31") + D("4.60"))
    assert got["aging"]["61-90天"] == (2, D("5.61") + D("6.90"))
    assert got["aging"]["90天以上"] == (1, D("7.91"))
    for d, b in made.items():
        assert api.bill(b["id"])["effective_status"] == ("overdue" if d > 0 else "unpaid"), (d, b["due_date"])
    rows = api.data(api.get("/bills", status="overdue", lease_id=lease["id"], page_size=200))["items"]
    # 本合同下所有逾期单里应包含这 7 张（按金额认）
    over_amounts = {d2(r["amount_due"]) for r in rows}
    for d in (1, 30, 31, 60, 61, 90, 91):
        assert d2(amounts[d]) in over_amounts, d
    for d in (0, -1):
        assert d2(amounts[d]) not in over_amounts, d
    # 状态过滤 unpaid 仍包含不逾期的（待收 = unpaid + partial，不论逾期与否）
    unpaid_rows = api.data(api.get("/bills", status="unpaid", lease_id=lease["id"], page_size=200))["items"]
    assert {d2(amounts[0]), d2(amounts[-1])} <= {d2(r["amount_due"]) for r in unpaid_rows}


def test_grace_3_days_shifts_boundaries_and_restores(api, lease, grace3):
    """宽限 3 天：应缴日 ≥ 今天−3 的不算逾期；逾期天数各减 3，桶随之移动。"""
    before = snap(api)
    amounts = {3: "1.03", 4: "1.04", 33: "1.33", 34: "1.34", 63: "1.63", 64: "1.64", 93: "1.93", 94: "1.94"}
    for d, a in amounts.items():
        mk(api, lease, a, d)
    got = diff(before, snap(api))
    # d=3 不逾期；d=4 → 逾期 1 天(1-30)；d=33 → 30(1-30)；d=34 → 31(31-60)；d=63 → 60(31-60)；d=64 → 61(61-90)；
    # d=93 → 90(61-90)；d=94 → 91(90+)
    assert got["count"] == 7
    assert got["aging"]["1-30天"] == (2, D("1.04") + D("1.33"))
    assert got["aging"]["31-60天"] == (2, D("1.34") + D("1.63"))
    assert got["aging"]["61-90天"] == (2, D("1.64") + D("1.93"))
    assert got["aging"]["90天以上"] == (1, D("1.94"))
    rows = api.data(api.get("/bills", status="overdue", lease_id=lease["id"], page_size=200))["items"]
    over_amounts = {d2(r["amount_due"]) for r in rows}
    assert D("1.03") not in over_amounts and D("1.04") in over_amounts


def test_dashboard_days_overdue_respects_grace(api, lease, grace3):
    """同一个响应里：账龄分桶与逾期明细行对同一张单要给同一个逾期天数（宽限天数只减一次）。"""
    ancient = api.manual_bill(lease["id"], "11.11", date(2026, 1, 1), type_="other", period="2026-01")
    d = api.dash("2026-09")
    mine = [b for b in d["overdue_bills"] if b["bill_no"] == ancient["bill_no"]]
    assert mine, "应缴日最早的逾期单应出现在逾期明细（按应缴日升序前 10 条）里"
    first = d["overdue_bills"][0]
    assert first["due_date"] == "2026-01-01"
    for b in d["overdue_bills"]:
        assert b["days_overdue"] == (TODAY - date.fromisoformat(b["due_date"])).days - 3, b  # 宽限 3 天只减一次
    assert d2(mine[0]["amount_remaining"]) == D("11.11")


def test_partial_payment_only_remaining_counts_as_overdue(api, lease):
    before = snap(api)
    b = mk(api, lease, "1000.00", 40)
    mid = snap(api)
    g = diff(before, mid)
    assert g["count"] == 1 and g["amount"] == D("1000.00") and g["aging"]["31-60天"] == (1, D("1000.00"))
    api.pay_ok(b["id"], "300.00")
    g = diff(before, snap(api))
    assert g["count"] == 1 and g["amount"] == D("700.00"), "部分收款后，逾期金额只算未收的 700"
    assert g["aging"]["31-60天"] == (1, D("700.00"))
    nb = api.bill(b["id"])
    assert nb["status"] == "partial" and nb["effective_status"] == "overdue"
    api.pay_ok(b["id"], "700.00")
    g = diff(before, snap(api))
    assert g["count"] == 0 and g["amount"] == D("0.00"), "结清后不再计入逾期"
    assert api.bill(b["id"])["effective_status"] == "paid"


def test_voided_bill_leaves_overdue_immediately(api, lease):
    before = snap(api)
    b = mk(api, lease, "55.55", 10)
    assert diff(before, snap(api))["count"] == 1
    assert api.post(f"/bills/{b['id']}/void").status_code == 200
    g = diff(before, snap(api))
    assert g["count"] == 0 and g["amount"] == D("0.00")
    assert api.data(api.get("/bills", status="overdue", lease_id=lease["id"], page_size=200))["items"] == [] or all(
        d2(r["amount_due"]) != D("55.55") for r in api.data(api.get("/bills", status="overdue", lease_id=lease["id"], page_size=200))["items"])


def test_deposit_bill_counts_as_overdue_but_not_as_income(api):
    """押金单（应缴日=起租日）未收也进逾期（文档 SC-26）；但押金不是收入，不进本账期应收/实收。"""
    before = snap(api)
    dash0 = api.dash("2026-09")["kpi"]
    L = new_lease(api, rent="1000", start=date(2026, 6, 1), end=date(2027, 5, 31), deposit="500", electric_deposit="0")
    dep = one_bill(api, L["id"], "deposit")
    assert dep["due_date"] == "2026-06-01"
    g = diff(before, snap(api))
    assert g["count"] == 1 and g["amount"] == D("500.00") and g["aging"]["90天以上"] == (1, D("500.00"))
    dash1 = api.dash("2026-09")["kpi"]
    assert d2(dash1["month_due"]) == d2(dash0["month_due"]), "押金单不进收入口径的本账期应收"
    api.pay_ok(dep["id"], "500.00")
    assert diff(before, snap(api))["count"] == 0
    assert d2(api.dash("2026-09")["kpi"]["month_received"]) == d2(dash0["month_received"]), "收押金不计入实收（负债不是收入）"


def test_refund_bill_not_overdue(api):
    """退款单（待退）应缴日再老也不进逾期。"""
    from test_t2_03_refund import make_refund_case
    api.generate("2026-09")
    before = snap(api)
    lease, ref = make_refund_case(api, prefix="T2O")
    api.put(f"/bills/{ref['id']}", {"due_date": "2026-01-01"})
    # 退租后 9 月租金单已 paid，押金已 paid：除退款单外无未收款，逾期汇总不应变
    g = diff(before, snap(api))
    assert g["count"] == 0 and g["amount"] == D("0.00")


def test_terminated_lease_stops_chasing_cycle_bills_but_chases_manual_bills(api):
    """已退租合同：退租账期之后的**周期单**（部分收款而被保留的 9 月租金单）不再追缴——
    退租把它的应收调到已收（300），单子结清；退租后手工开的赔偿单照常追缴（文档 CONTEXT「逾期」）。"""
    api.generate("2026-08"), api.generate("2026-09")  # 先让之前用例遗留的合同把账出完，快照才干净
    before = snap(api)
    L = new_lease(api, rent="1000", start=date(2026, 8, 1), end=date(2027, 7, 31), deposit="5000", electric_deposit="0")
    lid = L["id"]
    api.pay_ok(one_bill(api, lid, "deposit")["id"], "5000.00")
    api.generate("2026-08")
    api.generate("2026-09")
    api.pay_ok(one_bill(api, lid, "rent", "2026-08")["id"], "1000.00")
    sep = one_bill(api, lid, "rent", "2026-09")
    api.pay_ok(sep["id"], "300.00")  # 9 月单预收一部分，退租时不会被作废
    mid = snap(api)
    assert diff(before, mid)["count"] == 1, "退租前：9 月单(应缴日 9/1，部分已收)逾期 1 张，余额 700"
    api.checkout_ok(lid, date(2026, 8, 20))
    kept = api.bill(sep["id"])
    assert (kept["status"], d2(kept["amount_due"]), d2(kept["amount_received"])) == ("paid", D("300.00"), D("300.00"))
    assert kept["effective_status"] == "paid", "退租取消未收的未来应收，预收周期单不再展示逾期"
    g = diff(before, snap(api))
    assert g["count"] == 0 and g["amount"] == D("0.00"), "退租后 9 月周期单不进逾期汇总"
    # 退租后补开一张赔偿单（账期 2026-09，应缴日 9/5）：这是真实债务，照常追缴
    comp = api.manual_bill(lid, "400.00", date(2026, 9, 5), type_="compensation", period="2026-09", remark="退租后发现损坏")
    assert api.bill(comp["id"])["effective_status"] == "overdue"
    g = diff(before, snap(api))
    assert g["count"] == 1 and g["amount"] == D("400.00")
    rows = api.data(api.get("/bills", status="overdue", lease_id=lid, page_size=50))["items"]
    assert [d2(r["amount_due"]) for r in rows] == [D("400.00")]
    assert_invariants_green(api, "退租后补开赔偿单")


def test_checkout_deposit_offset_removes_arrears_from_overdue(api):
    """退租结算把押金抵扣记成流水核销欠缴：被扣的账单结清、不再进逾期（文档 REPORT-003b）。"""
    api.generate("2026-08"), api.generate("2026-09")
    before = snap(api)
    L = new_lease(api, rent="1000", start=date(2026, 8, 1), end=date(2027, 7, 31), deposit="1000", electric_deposit="0")
    lid = L["id"]
    api.pay_ok(one_bill(api, lid, "deposit")["id"], "1000.00")
    api.generate("2026-08")
    api.generate("2026-09")
    # 8、9 月租金都没收：此时 2 张逾期（8/1: 59 天, 9/1: 28 天）共 2000
    g = diff(before, snap(api))
    assert g["count"] == 2 and g["amount"] == D("2000.00")
    res = api.checkout_ok(lid, date(2026, 9, 15))
    # 8 月 1000 欠 + 9 月折算 500 = 1500；押金 1000 先抵 8 月 1000，9 月 500 仍欠 → 应退 −500
    assert (d2(res["unpaid_total"]), d2(res["refund"])) == (D("1500.00"), D("-500.00"))
    g = diff(before, snap(api))
    assert g["count"] == 1 and g["amount"] == D("500.00"), "8 月已被押金抵扣，只剩 9 月结算单欠 500 在逾期里"
    assert_invariants_green(api, "押金抵扣后")


def test_grace_config_validation(api):
    for bad in ("-1", "91", "abc", "3.5", ""):
        r = api.config(overdue_grace_days=bad)
        assert r.status_code == 400, f"{bad!r} → {r.status_code} {r.text}"
    assert api.config(overdue_grace_days="90").status_code == 200
    assert api.config(overdue_grace_days=0).status_code == 200
    assert api.data(api.get("/config"))["overdue_grace_days"]["value"] == "0"


def test_grace_90_means_only_over_90_days_are_overdue(api, lease):
    before = snap(api)
    try:
        assert api.config(overdue_grace_days=90).status_code == 200
        base = snap(api)
        mk(api, lease, "2.50", 90)   # 应缴日 = 今天−90：不逾期
        mk(api, lease, "3.50", 91)   # 逾期 1 天
        g = diff(base, snap(api))
        assert g["count"] == 1 and g["amount"] == D("3.50") and g["aging"]["1-30天"] == (1, D("3.50"))
    finally:
        assert api.config(overdue_grace_days=0).status_code == 200


def test_list_filter_overdue_equals_dashboard_count(api):
    """列表 status=overdue 的 total 与工作台逾期张数是同一个口径。"""
    d = api.dash("2026-09")["kpi"]["overdue_count"]
    r = api.data(api.get("/bills", status="overdue", page_size=1))
    assert r["total"] == d
    assert r["summary"]["status_counts"]["overdue"] == d


def test_overdue_end_state(api):
    assert_invariants_green(api, "逾期用例结束")
    assert api.data(api.get("/config"))["overdue_grace_days"]["value"] == "0"
