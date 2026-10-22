"""T3-02 口径互相一致性（性质测试）：工作台 / 收入报表 / 押金台账 / 账单列表 / 逾期，互相对账。

第二轮（2026-10 修复轮后）新规则：账期口径 = Σ least(已收, 应收) 且应收为公平值（E1，不 floor）；
工作台 = 报表 = 账单列表 summary；收入报表 Σ 三桶 = 合计；净收入 = 租金 + 水电 + 其他 − 维修成本（E3）；
回收率向下取、未收齐不显示 100（U-29）；金额无浮点噪声（U-28）。

只读，不改数据，不占用 SC。期望值都用「账单列表里逐张账单 + 流水」在测试里**独立重算**（Decimal），
不是拿一个接口去核另一个接口的同一实现。
"""
from collections import defaultdict
from decimal import ROUND_DOWN, Decimal

import pytest

from conftest import API, TODAY, money
from t3_common import D, all_bills, expect_summary, get

MONTHS12 = ["2025-10", "2025-11", "2025-12", "2026-01", "2026-02", "2026-03",
            "2026-04", "2026-05", "2026-06", "2026-07", "2026-08", "2026-09"]
# 「多缴挪去抵欠」流水的备注：退租结算 apply_offsets 写「退租结算：多缴抵扣欠缴」，
# 押金退还单改低（D4）写「退租后追加扣款：多缴抵扣」——都含「多缴」二字。这类流水是同一笔钱的转账，不是新收入，也不是押金抵扣
def _is_overpaid_transfer(p) -> bool:
    return "多缴" in (p.get("remark") or "")


def floor_rate(received, due):
    """回收率（U-29）：实收 ÷ 应收 × 100，六位小数向下取；应收 ≤ 0 → None。

    向下取的语义不变；量化位数是传输精度（让很小的正数不被抹成 0），
    显示层再截到两位——向下取幂等，两次截断结果相同。
    """
    received, due = D(received), D(due)
    if due <= 0:
        return None
    return float((received * 100 / due).quantize(D("0.000001"), rounding=ROUND_DOWN))


# ---------------- 独立重算所需的数据 ----------------
def _live(b):
    return b["status"] != "voided"


def _income(b):
    return b["counts_as_income"]


@pytest.fixture()
def ledger_data(client, admin):
    """全部账单 + 每张账单的收付流水（走详情接口）。"""
    bills = all_bills(client, admin, page_size=200)
    payments = {}
    for b in bills:
        payments[b["id"]] = get(client, admin, f"/bills/{b['id']}")["payments"]
    return bills, payments


def recompute_income(bills, payments, months):
    """按报表口径独立重算（口径来自 ADR-0005 与 CONTEXT「押金/多缴」）：
    due[月]   = Σ 应收（未作废、收入类、账期=月）
    per[月]   = Σ min(已收, 应收)
    recv[月]  = Σ 收款流水（direction=in，未作废收入类账单，到账月=月，剔除「多缴挪抵」）− 该账期退款单里的 overpaid
    （应收已是退租折算的公平值，所以 per 里的 min 自动扣掉将退还 / 挪去抵欠的多缴，E1）
    """
    due, per, recv = defaultdict(D0 := (lambda: Decimal(0))), defaultdict(D0), defaultdict(D0)
    for b in bills:
        if not (_live(b) and _income(b)):
            continue
        if b["period"] in months:
            due[b["period"]] += D(b["amount_due"])
            per[b["period"]] += min(D(b["amount_received"]), D(b["amount_due"]))
        for p in payments[b["id"]]:
            if p["direction"] != "in" or _is_overpaid_transfer(p):
                continue
            m = p["paid_at"][:7]
            if m in months:
                recv[m] += D(p["amount"])
    for b in bills:
        if b["is_refund"] and _live(b) and b["period"] in months:
            recv[b["period"]] -= D((b.get("detail") or {}).get("overpaid") or 0)
    return due, per, recv


# ======================================================================================
# 1. 工作台 vs 收入报表
# ======================================================================================
@pytest.mark.parametrize("period", MONTHS12)
def test_dashboard_kpi_equals_income_report_same_period(client, admin, period):
    st = get(client, admin, "/dashboard/stats", period=period)
    inc = get(client, admin, "/reports/income", months=12)
    row = next(r for r in inc["rows"] if r["month"] == period)
    assert money(st["kpi"]["month_due"]) == money(row["due"])
    assert money(st["kpi"]["month_received"]) == money(row["period_received"])
    assert st["kpi"]["recovery_rate"] == floor_rate(row["period_received"], row["due"])
    if D(row["due"]) > 0 and D(row["period_received"]) < D(row["due"]):
        assert st["kpi"]["recovery_rate"] < 100, f"{period} 未收齐却显示 100"


@pytest.mark.parametrize("period", MONTHS12)
def test_courtyard_collection_sums_to_kpi(client, admin, period):
    st = get(client, admin, "/dashboard/stats", period=period)
    rows = st["courtyard_collection"]
    assert sum((money(r["amount_due"]) for r in rows), D(0)) == money(st["kpi"]["month_due"])
    assert sum((money(r["amount_received"]) for r in rows), D(0)) == money(st["kpi"]["month_received"])
    for r in rows:     # 院落行回收率同一口径：向下取，未收齐不显示 100
        assert r["recovery_rate"] == floor_rate(r["amount_received"], r["amount_due"]), r["name"]
        assert money(r["amount_received"]) <= money(r["amount_due"]), f"{r['name']} 实收超过应收（多缴没冲回）"


def test_dashboard_trend_equals_income_report(client, admin):
    st = get(client, admin, "/dashboard/stats")
    inc = get(client, admin, "/reports/income", months=12)
    t = st["income_trend"]
    assert t["months"] == [r["month"] for r in inc["rows"]]
    for i, r in enumerate(inc["rows"]):
        assert money(t["rent"][i]) == money(r["rent_received"]), r["month"]
        assert money(t["utility"][i]) == money(r["utility_received"]), r["month"]
        assert money(t["other"][i]) == money(r["other_received"]), r["month"]


def test_dashboard_due_vs_received_equals_income_report(client, admin):
    st = get(client, admin, "/dashboard/stats")
    inc = {r["month"]: r for r in get(client, admin, "/reports/income", months=12)["rows"]}
    d = st["due_vs_received"]
    assert d["months"] == MONTHS12[-6:]
    for i, m in enumerate(d["months"]):
        assert money(d["due"][i]) == money(inc[m]["due"])
        assert money(d["received"][i]) == money(inc[m]["period_received"])


# ======================================================================================
# 2. 收入报表内部一致 + 与逐账单独立重算一致
# ======================================================================================
def test_income_rows_internal_sums(client, admin):
    d = get(client, admin, "/reports/income", months=12)
    rows, t = d["rows"], d["total"]
    for r in rows:
        assert money(r["rent_received"]) + money(r["utility_received"]) + money(r["other_received"]) == money(r["received"]), r["month"]
        # E3：净收入 = 租金 + 水电 + 其他 − 维修成本
        assert money(r["rent_received"]) + money(r["utility_received"]) + money(r["other_received"]) - money(r["cost"]) == money(r["net"]), r["month"]
        assert money(r["period_received"]) <= money(r["due"]), f"{r['month']} 账期实收超过应收"
    for rk, tk in [("due", "due"), ("period_received", "period_received"), ("received", "received"),
                   ("rent_received", "rent"), ("utility_received", "utility"), ("other_received", "other"),
                   ("overpaid_returned", "overpaid_returned"), ("cost", "cost"), ("net", "net")]:
        assert sum((money(r[rk]) for r in rows), D(0)) == money(t[tk]), tk
    assert money(t["rent"]) + money(t["utility"]) + money(t["other"]) == money(t["received"])


def test_income_report_matches_independent_recompute(client, admin, ledger_data):
    bills, payments = ledger_data
    due, per, recv = recompute_income(bills, payments, set(MONTHS12))
    rows = {r["month"]: r for r in get(client, admin, "/reports/income", months=12)["rows"]}
    for m in MONTHS12:
        assert money(rows[m]["due"]) == due[m].quantize(D("0.01")), f"{m} due"
        assert money(rows[m]["period_received"]) == per[m].quantize(D("0.01")), f"{m} 账期实收"
        assert money(rows[m]["received"]) == recv[m].quantize(D("0.01")), f"{m} 到账月实收"


@pytest.mark.parametrize("n", [1, 3, 6, 24, 36])
def test_income_months_window_is_consistent(client, admin, n):
    """不同 months 窗口下，同一个月的数字必须一样；超出范围夹到 [1,36]。"""
    base = {r["month"]: r for r in get(client, admin, "/reports/income", months=12)["rows"]}
    d = get(client, admin, "/reports/income", months=n)
    assert len(d["rows"]) == n
    assert d["rows"][-1]["month"] == "2026-09"
    for r in d["rows"]:
        if r["month"] in base:
            for k in ("due", "period_received", "received", "rent_received", "utility_received", "other_received", "overpaid_returned"):
                assert money(r[k]) == money(base[r["month"]][k]), (n, r["month"], k)
    # 合计只统计窗口内
    assert money(d["total"]["due"]) == sum((money(r["due"]) for r in d["rows"]), D(0))


@pytest.mark.parametrize("n,expect", [(0, 1), (-3, 1), (37, 36), (999, 36)])
def test_income_months_clamped(client, admin, n, expect):
    assert len(get(client, admin, "/reports/income", months=n)["rows"]) == expect


def test_income_excludes_deposit_and_refund(client, admin, ledger_data):
    """押金不计入任何收入口径：押金单/退款单再大，也不进 due / received。"""
    bills, payments = ledger_data
    dep_due = sum((D(b["amount_due"]) for b in bills if b["type"] == "deposit" and _live(b)), D(0))
    assert dep_due > D("100000000")     # SC-49 的 9999 万押金在库里
    inc = get(client, admin, "/reports/income", months=12)
    assert money(inc["total"]["due"]) < D("200000000")
    due, per, recv = recompute_income(bills, payments, set(MONTHS12))
    # 把押金/退款单也算进去会差出 dep_due 这个量级
    assert money(inc["total"]["due"]) == sum(due.values(), D(0)).quantize(D("0.01"))


# ======================================================================================
# 3. 逾期 / 账龄
# ======================================================================================
def test_overdue_amount_equals_overdue_list_and_aging(client, admin):
    st = get(client, admin, "/dashboard/stats")
    k = st["kpi"]
    items = all_bills(client, admin, status="overdue", page_size=200)
    assert k["overdue_count"] == len(items)
    rem = sum((money(b["amount_due"]) - money(b["amount_received"]) for b in items), D(0))
    assert money(k["overdue_amount"]) == rem
    assert sum(b["count"] for b in st["aging"]) == k["overdue_count"]
    assert sum((money(b["amount"]) for b in st["aging"]), D(0)) == money(k["overdue_amount"])
    # 逐张按天数独立分桶
    exp = defaultdict(lambda: [0, D(0)])
    for b in items:
        days = (TODAY - __import__("datetime").date.fromisoformat(b["due_date"])).days
        assert days >= 1
        lab = "1-30天" if days <= 30 else "31-60天" if days <= 60 else "61-90天" if days <= 90 else "90天以上"
        exp[lab][0] += 1
        exp[lab][1] += money(b["amount_due"]) - money(b["amount_received"])
    for bucket in st["aging"]:
        c, a = exp[bucket["label"]]
        assert (bucket["count"], money(bucket["amount"])) == (c, a.quantize(D("0.01"))), bucket["label"]


def test_overdue_independent_definition(client, admin):
    """独立定义：未结清（unpaid/partial）、非退款单、应缴日 < 今天 → 逾期（宽限 0，已退租合同的周期单另议，
    本数据集里这类单的数量由下面的差集给出，必须是「已退租合同退租账期之后的出账周期单」）。"""
    bills = all_bills(client, admin, page_size=200)
    cand = [b for b in bills if b["status"] in ("unpaid", "partial") and not b["is_refund"] and b["due_date"] < str(TODAY)]
    overdue_ids = {b["id"] for b in all_bills(client, admin, status="overdue", page_size=200)}
    excluded = [b for b in cand if b["id"] not in overdue_ids]
    assert overdue_ids <= {b["id"] for b in cand}
    for b in excluded:
        assert b["type"] in ("rent", "utility"), f"{b['bill_no']} {b['type']} 不该被排出逾期"


def test_dashboard_overdue_bills_sorted_and_days(client, admin):
    st = get(client, admin, "/dashboard/stats")
    ob = st["overdue_bills"]
    assert len(ob) == 10
    dues = [b["due_date"] for b in ob]
    assert dues == sorted(dues)
    import datetime as dt
    for b in ob:
        assert b["days_overdue"] == (TODAY - dt.date.fromisoformat(b["due_date"])).days
    # 全部逾期单里最早的 10 张
    allo = sorted(all_bills(client, admin, status="overdue", page_size=200), key=lambda b: b["due_date"])
    assert [b["due_date"] for b in allo[:10]] == dues


# ======================================================================================
# 4. 账单列表 summary vs 分页累加
# ======================================================================================
FILTERS = [
    {}, {"period": "2026-09"}, {"period": "2026-08"}, {"status": "overdue"}, {"status": "unpaid"}, {"status": "partial"},
    {"status": "paid"}, {"status": "voided"}, {"status": "refund"}, {"courtyard_id": 1}, {"courtyard_id": 2},
    {"courtyard_id": 3}, {"type": "rent"}, {"type": "deposit"}, {"type": "utility"}, {"type": "compensation"},
    {"keyword": "SC-3"}, {"keyword": "租客A"}, {"period": "2026-09", "status": "unpaid"},
    {"period": "2026-09", "courtyard_id": 1, "type": "rent"},
]


def _fid(f):
    return "-".join(f"{k}={v}" for k, v in f.items()) or "no-filter"


@pytest.mark.parametrize("flt", FILTERS, ids=_fid)
@pytest.mark.parametrize("page_size", [1, 7, 50, 200, 100000])
def test_summary_equals_paged_accumulation(client, admin, flt, page_size):
    first = get(client, admin, "/bills", page=1, page_size=page_size, **flt)
    eff = first["page_size"]                       # 服务端会把超大 page_size 夹到 200
    assert 1 <= eff <= 200
    items, page = list(first["items"]), 1
    while len(items) < first["total"]:
        page += 1
        d = get(client, admin, "/bills", page=page, page_size=eff, **flt)
        assert d["summary"] == first["summary"], "翻页后 summary 变了"
        assert d["total"] == first["total"]
        items += d["items"]
        assert page < 5000
    assert len(items) == first["total"]
    assert len({b["id"] for b in items}) == len(items), "分页重复/漏行"
    exp = expect_summary(items)
    s = first["summary"]
    for k, v in exp.items():
        assert D(str(s[k])).quantize(D("0.01")) == v.quantize(D("0.01")), f"summary.{k} {s[k]} != 逐页累加 {v}"


def test_summary_count_vs_total_with_voided(client, admin):
    d = get(client, admin, "/bills", page_size=1)
    assert d["summary"]["status_counts"][""] == d["total"] == 310        # 清单「期望：账单」逐行数出
    assert d["summary"]["count"] == d["total"] - d["summary"]["status_counts"]["voided"]


@pytest.mark.parametrize("flt", [{}, {"period": "2026-09"}, {"courtyard_id": 1}, {"type": "rent"}, {"keyword": "SC-0"},
                                 {"period": "2026-08", "type": "rent"}], ids=_fid)
def test_status_counts_match_actual_rows(client, admin, flt):
    """tab 徽标 = 点进去的真实条数（含「待收」含部分已收、「逾期」「押金退还」两个特殊口径）。"""
    base = get(client, admin, "/bills", page_size=1, **flt)
    sc = base["summary"]["status_counts"]
    for tab in ("unpaid", "overdue", "partial", "paid", "voided", "refund"):
        d = get(client, admin, "/bills", page_size=1, status=tab, **flt)
        assert d["total"] == sc[tab], f"{flt} tab={tab}: 徽标 {sc[tab]} vs 实际 {d['total']}"
    assert sc[""] == base["total"]
    # 作废 + 其余 = 全部（refund/overdue 是交叉口径，不能直接加）
    assert sc["unpaid"] + sc["paid"] + sc["voided"] == sc[""]


@pytest.mark.parametrize("tab", ["unpaid", "overdue", "partial", "paid", "refund"])
def test_summary_follows_tab_filter(client, admin, tab):
    """切 tab 后 summary 的 total_due/total_received 随之变，且等于该 tab 里逐张之和。"""
    items = all_bills(client, admin, page_size=200, status=tab)
    d = get(client, admin, "/bills", page_size=1, status=tab)
    live = [b for b in items if _live(b)]
    assert money(d["summary"]["total_due"]) == sum((D(b["amount_due"]) for b in live), D(0)).quantize(D("0.01"))
    assert money(d["summary"]["total_received"]) == sum((D(b["amount_received"]) for b in live), D(0)).quantize(D("0.01"))
    assert d["summary"]["count"] == len(live)


def test_summary_voided_tab_is_zero(client, admin):
    """已作废 tab：作废单不计入财务汇总 → 应收/已收为 0；徽标条数仍是 22（清单里标「作废」的行数）。"""
    d = get(client, admin, "/bills", page_size=1, status="voided")
    assert d["total"] == 22
    s = d["summary"]
    assert (money(s["total_due"]), money(s["total_received"]), s["count"]) == (D(0), D(0), 0)
    assert money(s["income_due"]) == 0


def test_page_beyond_last_returns_empty_items_same_summary(client, admin):
    first = get(client, admin, "/bills", page=1, page_size=200)
    d = get(client, admin, "/bills", page=99, page_size=200)
    assert d["items"] == []
    assert d["summary"] == first["summary"]


def test_empty_result_summary_all_zero(client, admin):
    d = get(client, admin, "/bills", keyword="根本不存在的关键字xyz")
    assert d["items"] == [] and d["total"] == 0
    s = d["summary"]
    for k, v in s.items():
        if k != "status_counts":
            assert v == 0, k
    assert all(v == 0 for v in s["status_counts"].values())


@pytest.mark.parametrize("flt", [{"courtyard_id": 999}, {"room_id": 999999}, {"lease_id": 999999}, {"period": "1999-01"},
                                 {"period": "2026-09", "type": "deposit_refund", "status": "paid", "keyword": "zzz"}], ids=_fid)
def test_empty_filters_do_not_error(client, admin, flt):
    d = get(client, admin, "/bills", **flt)
    assert d["total"] == 0 and d["summary"]["total_due"] == 0


def test_courtyard_split_sums_to_whole(client, admin):
    whole = get(client, admin, "/bills", page_size=1)["summary"]
    parts = [get(client, admin, "/bills", page_size=1, courtyard_id=c)["summary"] for c in (1, 2, 3)]
    for k in ("income_due", "income_received", "income_remaining", "deposit_due", "deposit_received",
              "refund_due", "refund_received", "refund_remaining", "total_due", "total_received", "count"):
        assert sum((D(str(p[k])) for p in parts), D(0)).quantize(D("0.01")) == D(str(whole[k])).quantize(D("0.01")), k


def test_period_split_sums_to_whole(client, admin):
    """按账期切开：每个账期的汇总之和 + 无账期（押金/退款等 period=null 或其它账期）= 全部。"""
    bills = all_bills(client, admin, page_size=200)
    periods = sorted({b["period"] for b in bills if b["period"]})
    tot = defaultdict(lambda: D(0))
    for p in periods:
        s = get(client, admin, "/bills", page_size=1, period=p)["summary"]
        tot["due"] += D(str(s["total_due"]))
    no_period_due = sum((D(b["amount_due"]) for b in bills if _live(b) and not b["period"]), D(0))
    whole = get(client, admin, "/bills", page_size=1)["summary"]
    assert (tot["due"] + no_period_due).quantize(D("0.01")) == D(str(whole["total_due"])).quantize(D("0.01"))


# ======================================================================================
# 5. 押金台账
# ======================================================================================
def test_deposit_ledger_internal_identity(client, admin):
    s = get(client, admin, "/reports/deposit")["summary"]
    assert money(s["collected"]) - money(s["refunded"]) - money(s["applied"]) == money(s["holding"])
    assert money(s["holding"]) >= 0
    for k in s:
        assert money(s[k]) >= 0, k


def test_deposit_ledger_matches_independent_recompute(client, admin, ledger_data):
    bills, payments = ledger_data
    s = get(client, admin, "/reports/deposit")["summary"]
    live = [b for b in bills if _live(b)]
    collected = sum((D(b["amount_received"]) for b in live if b["type"] == "deposit"), D(0))
    assert money(s["collected"]) == collected.quantize(D("0.01"))
    # 抵扣 = 全部 pay_method=deposit 流水之和（押金抵扣，含退租后追加扣款；多缴挪抵不是押金，不计）。
    # 追加扣款被撤销（D4 改高）时，扣款单作废、记一笔等额负数流水冲回：作废单上的抵扣流水必须正负相抵
    applied = D(0)
    for b in bills:
        dep_flows = [p for p in payments[b["id"]] if p["pay_method"] == "deposit"]
        if not _live(b):
            pos = sorted(D(p["amount"]) for p in dep_flows if D(p["amount"]) > 0)
            neg = sorted(-D(p["amount"]) for p in dep_flows if D(p["amount"]) < 0)
            assert pos == neg, f"作废单 {b['bill_no']} 上的抵扣流水没有被完整冲回: {dep_flows}"
            continue
        for p in dep_flows:
            assert D(p["amount"]) > 0, f"未作废单 {b['bill_no']} 上出现负数抵扣流水"
            if not _is_overpaid_transfer(p):
                applied += D(p["amount"])
    assert money(s["applied"]) == applied.quantize(D("0.01"))
    # 退款单：已退(押金)+已退(多缴) = Σ 退款单已退；待退(押金)+待退(多缴) = Σ 退款单待退
    refunds = [b for b in live if b["is_refund"]]
    got = sum((D(b["amount_received"]) for b in refunds), D(0))
    assert money(s["refunded"]) + money(s["refunded_overpaid"]) == got.quantize(D("0.01"))
    pend = sum((max(D(b["amount_due"]) - D(b["amount_received"]), D(0)) for b in refunds), D(0))
    assert money(s["pending_refund"]) + money(s["pending_overpaid"]) == pend.quantize(D("0.01"))
    # 未收押金 = 押金单（未作废、unpaid/partial）应收 − 已收
    unpaid = sum((D(b["amount_due"]) - D(b["amount_received"]) for b in live
                  if b["type"] == "deposit" and b["status"] in ("unpaid", "partial")), D(0))
    assert money(s["unpaid_deposit"]) == unpaid.quantize(D("0.01"))
    # 每张退款单的 overpaid 不超过单额
    for b in refunds:
        assert D((b.get("detail") or {}).get("overpaid") or 0) <= D(b["amount_due"])


def test_deposit_report_rows_consistent(client, admin):
    d = get(client, admin, "/reports/deposit")
    assert d["total_count"] == 83                 # 清单：押金 49 + 电费押金 8 + 退还 26（未作废）
    assert len(d["rows"]) == 83 <= 200
    s = d["summary"]
    got = sum((money(r["amount_received"]) for r in d["rows"] if r["kind"] == "收取"), D(0))
    assert got == money(s["collected"])
    ref = sum((money(r["amount_received"]) for r in d["rows"] if r["kind"] == "退还"), D(0))
    assert ref == money(s["refunded"]) + money(s["refunded_overpaid"])
    assert sum((money(r["overpaid"]) for r in d["rows"]), D(0)) == money(d["summary"]["refunded_overpaid"]) + money(s["pending_overpaid"])


def test_dashboard_pending_equals_deposit_report(client, admin):
    k = get(client, admin, "/dashboard/stats")["kpi"]
    s = get(client, admin, "/reports/deposit")["summary"]
    assert money(k["deposit_refund_pending"]) == money(s["pending_refund"])
    assert money(k["deposit_overpaid_pending"]) == money(s["pending_overpaid"])


# ======================================================================================
# 6. 所有金额字段至多两位小数（浮点噪声）
# ======================================================================================
def _float_noise(obj, path=""):
    bad = []
    if isinstance(obj, float):
        if D(repr(obj)).as_tuple().exponent < -2 and "rate" not in path:
            bad.append((path, obj))
    elif isinstance(obj, dict):
        for k, v in obj.items():
            bad += _float_noise(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            bad += _float_noise(v, f"{path}[{i}]")
    return bad


def test_dashboard_no_float_noise(client, admin):
    st = get(client, admin, "/dashboard/stats")
    assert _float_noise(st) == []


def test_reports_and_lists_no_float_noise(client, admin):
    for path, params in [("/reports/income", {"months": 12}), ("/reports/deposit", {}), ("/reports/vacancy", {}),
                         ("/reports/occupancy", {}), ("/bills", {"page_size": 200})]:
        assert _float_noise(get(client, admin, path, **params)) == [], path


# ======================================================================================
# 7. 账单页汇总 vs 工作台 / 报表（同一账期）
# ======================================================================================
@pytest.mark.parametrize("period", MONTHS12)
def test_bill_list_income_summary_equals_dashboard_for_same_period(client, admin, period):
    s = get(client, admin, "/bills", page_size=1, period=period)["summary"]
    k = get(client, admin, "/dashboard/stats", period=period)["kpi"]
    assert money(s["income_due"]) == money(k["month_due"])
    assert money(s["income_received"]) == money(k["month_received"]), f"{period}: 账单页经营已收 {s['income_received']} vs 工作台账期已收 {k['month_received']}"
    # 页面上三个数应自洽：应收 − 已收 = 待收
    assert money(s["income_due"]) - money(s["income_received"]) == money(s["income_remaining"])


def test_bill_list_summary_without_period_equals_sum_of_periods(client, admin):
    """不筛账期时，经营应收 / 经营已收 = 各账期之和（收入类单都有账期）。"""
    whole = get(client, admin, "/bills", page_size=1)["summary"]
    bills = all_bills(client, admin, page_size=200)
    periods = sorted({b["period"] for b in bills if b["period"]})
    due = rec = D(0)
    for p in periods:
        s = get(client, admin, "/bills", page_size=1, period=p)["summary"]
        due += money(s["income_due"])
        rec += money(s["income_received"])
    assert (money(whole["income_due"]), money(whole["income_received"])) == (due, rec)


@pytest.mark.parametrize("flt", FILTERS, ids=_fid)
def test_summary_income_identity(client, admin, flt):
    """经营三个数自洽：应收 − 已收 = 待收（已收按 least 计，所以不会出现「已收 > 应收」）。"""
    s = get(client, admin, "/bills", page_size=1, **flt)["summary"]
    assert money(s["income_due"]) - money(s["income_received"]) == money(s["income_remaining"]), flt
    assert money(s["income_received"]) <= money(s["income_due"])


def test_overpaid_source_bills_shape(client, admin):
    """E1 数据形态：多缴来源单 = 应收公平值、已收原值、status=paid、detail.overpaid_out = 已收 − 应收（不 floor）。
    清单里的来源单：SC-05/12/15/37/38/58/60/61（以及 SC-48 取消后应收 0、已收 25）。"""
    src = [b for b in all_bills(client, admin, page_size=200)
           if _live(b) and b["counts_as_income"] and D(b["amount_received"]) > D(b["amount_due"])]
    rooms = sorted({b["room_no"] for b in src})
    assert rooms == ["SC-05", "SC-12", "SC-15", "SC-37", "SC-38", "SC-48", "SC-58", "SC-60", "SC-61"], rooms
    for b in src:
        assert b["status"] == "paid", b["bill_no"]
        over = D(str((b.get("detail") or {}).get("overpaid_out") or 0))
        if b["room_no"] != "SC-48":         # SC-48 取消合同：应收调到 0，已收 25 全额作为多缴退回（detail 另记）
            assert over == D(b["amount_received"]) - D(b["amount_due"]), (b["bill_no"], over)
