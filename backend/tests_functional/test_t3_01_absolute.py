"""T3-01 绝对值核对：场景清单「0. 全局汇总期望」逐项断言（第二轮：按 2026-10 修复轮后的新清单重取）。

**必须在任何改动数据的用例之前跑**（文件名 01 保证排在前面；本库只有 T3 在用，SC 数据干净）。
本文件只读（唯一的写：宽限天数临时改 3、立刻还原），不占用任何 SC 场景。
期望值全部抄自 docs/testing/金额场景数据清单.md §0（手算，62 个场景），或由那里的数字用 Decimal 独立推出，
不从接口输出反推。
"""
import io
import datetime as dt
from decimal import ROUND_DOWN, Decimal

import pytest

from conftest import API, invariants, money
from t3_common import D, all_bills, get

# ---------------- §0.1 工作台（账期 2026-09） ----------------
EXP_KPI = {
    "month_due": "150044943.01",
    "month_received": "150026389.17",
    "overdue_amount": "23033.51",
    "deposit_refund_pending": "411.78",
    "deposit_overpaid_pending": "50000229.88",
}
EXP_OVERDUE_COUNT = 42
EXP_ROOM_STATUS = {"rented": 34, "vacant": 27, "booked": 1}
EXP_AGING = [("1-30天", 30, "18533.84"), ("31-60天", 6, "2457.67"), ("61-90天", 5, "1851.00"), ("90天以上", 1, "191.00")]

# ---------------- §0.2 押金台账 ----------------
EXP_DEPOSIT = {
    "collected": "200045734.53", "refunded": "100016448.71", "refunded_overpaid": "2744.64",
    "applied": "11239.50", "holding": "100018046.32", "pending_refund": "411.78",
    "pending_overpaid": "50000229.88", "unpaid_deposit": "2800.00",
}
# applied 的构成（清单 §0.2 来源列），用来独立加总核对 11239.50
APPLIED_PARTS = {
    "SC-04": "645.16", "SC-12": "500.00", "SC-13": "881.67", "SC-14": "650.00", "SC-15": "150.00",
    "SC-36": "500.00", "SC-37": "300.00", "SC-39": "720.16", "SC-40": "500.00", "SC-41": "500.00",
    "SC-42": "861.67", "SC-43": "560.00", "SC-44": "701.67", "SC-45": "674.17", "SC-46": "423.33",
    "SC-47": "666.67", "SC-50": "100.00", "SC-52": "33.33", "SC-55": "400.00", "SC-56": "371.67",
    "SC-58": "300.00", "SC-59": "800.00",
}
# 已退多缴构成：SC-05 642.86 + SC-12 333.33 + SC-15 439.56 + SC-37 666.67 + SC-38 273.33 + SC-48 22.22 + SC-60 366.67
REFUNDED_OVERPAID_PARTS = ["642.86", "333.33", "439.56", "666.67", "273.33", "22.22", "366.67"]

# ---------------- §0.3 收入报表 (month, due, period_received, received) ----------------
EXP_INCOME = [
    ("2025-10", "0.00", "0.00", "0.00"), ("2025-11", "0.00", "0.00", "0.00"),
    ("2025-12", "1000.00", "1000.00", "1000.00"), ("2026-01", "2000.00", "2000.00", "2000.00"),
    ("2026-02", "1857.14", "1857.14", "1857.14"), ("2026-03", "5645.16", "5645.16", "5645.16"),
    ("2026-04", "5000.00", "5000.00", "5000.00"), ("2026-05", "5850.00", "5850.00", "5000.00"),
    ("2026-06", "14496.00", "14305.00", "14050.00"), ("2026-07", "36081.13", "35470.13", "28105.00"),
    ("2026-08", "47879.79", "46752.12", "40793.69"), ("2026-09", "150044943.01", "150026389.17", "150040817.73"),
]
# 退回多缴（退还单 detail.overpaid）按退租账期：2 月 SC-05 642.86；9 月 = SC-12 333.33 + SC-15 666.67 + SC-37 666.67
# + SC-38 273.33 + SC-48 25.00 + SC-60 366.67 + SC-61 49999999.99（退还单开出即冲回，含待退部分）
EXP_OVERPAID_RETURNED = {
    "2026-02": D("642.86"),
    "2026-09": sum(map(D, ["333.33", "666.67", "666.67", "273.33", "25.00", "366.67", "49999999.99"])),
}

# ---------------- §0.4 入住率 (month, 在住房日, 总房日, 入住率) ----------------
EXP_OCC = [
    ("2025-10", 0, 0, None), ("2025-11", 0, 1860, 0.0), ("2025-12", 31, 1922, 1.6), ("2026-01", 62, 1922, 3.2),
    ("2026-02", 52, 1736, 3.0), ("2026-03", 175, 1922, 9.1), ("2026-04", 150, 1860, 8.1),
    ("2026-05", 186, 1922, 9.7), ("2026-06", 450, 1860, 24.2), ("2026-07", 1116, 1922, 58.1),
    ("2026-08", 1469, 1922, 76.4), ("2026-09", 1306, 1798, 72.6),
]

# 各房空置（标价, 在住天数, 空置天数, 估算损失），清单 §0.4 表
VACANCY = {
    "SC-01": ("1000.00", 121, 212, "7066.67"), "SC-02": ("1000.00", 19, 314, "10466.67"),
    "SC-03": ("1000.00", 30, 303, "10100.00"), "SC-04": ("1000.00", 34, 299, "9966.67"),
    "SC-05": ("1000.00", 72, 261, "8700.00"), "SC-06": ("1000.00", 0, 333, "11100.00"),
    "SC-07": ("1234.56", 51, 282, "11604.86"), "SC-08": ("999.99", 23, 310, "10333.23"),
    "SC-09": ("1000.01", 14, 319, "10633.44"), "SC-10": ("1000.00", 60, 273, "9100.00"),
    "SC-11": ("1000.00", 60, 273, "9100.00"), "SC-12": ("1000.00", 82, 251, "8366.67"),
    "SC-13": ("1000.00", 82, 251, "8366.67"), "SC-14": ("1000.00", 77, 256, "8533.33"),
    "SC-15": ("1000.00", 72, 261, "8700.00"), "SC-16": ("1000.00", 91, 242, "8066.67"),
    "SC-17": ("800.00", 91, 242, "6453.33"), "SC-18": ("700.00", 60, 273, "6370.00"),
    "SC-19": ("900.00", 29, 304, "9120.00"), "SC-20": ("600.00", 91, 242, "4840.00"),
    "SC-21": ("1000.00", 14, 319, "10633.33"), "SC-22": ("1000.00", 60, 273, "9100.00"),
    "SC-23": ("800.00", 152, 181, "4826.67"), "SC-24": ("1000.00", 60, 273, "9100.00"),
    "SC-57": ("800.00", 60, 273, "7280.00"), "SC-25": ("1000.00", 91, 242, "8066.67"),
    "SC-26": ("1000.00", 91, 242, "8066.67"), "SC-27": ("1000.00", 60, 273, "9100.00"),
    "SC-28": ("1000.00", 60, 273, "9100.00"), "SC-29": ("900.00", 121, 212, "6360.00"),
    "SC-30": ("1000.00", 213, 120, "4000.00"), "SC-53": ("1000.00", 213, 120, "4000.00"),
    "SC-31": ("1000.00", 60, 273, "9100.00"), "SC-32": ("500.00", 121, 212, "3533.33"),
    "SC-33": ("800.00", 29, 304, "8106.67"), "SC-34": ("1000.00", 91, 242, "8066.67"),
    "SC-35": ("1000.00", 91, 242, "8066.67"), "SC-54": ("1000.00", 60, 273, "9100.00"),
    "SC-62": ("1000.00", 60, 273, "9100.00"), "SC-36": ("1000.00", 112, 221, "7366.67"),
    "SC-37": ("1000.00", 72, 261, "8700.00"), "SC-38": ("1000.00", 82, 251, "8366.67"),
    "SC-39": ("1000.00", 81, 252, "8400.00"), "SC-40": ("1000.00", 107, 226, "7533.33"),
    "SC-41": ("1000.00", 199, 134, "4466.67"), "SC-42": ("1000.00", 82, 251, "8366.67"),
    "SC-43": ("1000.00", 77, 256, "8533.33"), "SC-44": ("1000.00", 82, 251, "8366.67"),
    "SC-45": ("1000.00", 82, 251, "8366.67"), "SC-46": ("1000.00", 91, 242, "8066.67"),
    "SC-47": ("1000.00", 263, 70, "2333.33"), "SC-48": ("1200.00", 0, 333, "13320.00"),
    "SC-50": ("1000.00", 107, 226, "7533.33"), "SC-51": ("1000.00", 92, 241, "8033.33"),
    "SC-52": ("1000.00", 1, 332, "11066.67"), "SC-55": ("1000.00", 77, 256, "8533.33"),
    "SC-56": ("1000.00", 82, 251, "8366.67"), "SC-58": ("1000.00", 112, 221, "7366.67"),
    "SC-59": ("1000.00", 82, 251, "8366.67"), "SC-60": ("1000.00", 204, 129, "4300.00"),
    "SC-49": ("99999999.99", 29, 304, "1013333333.23"), "SC-61": ("99999999.99", 15, 318, "1059999999.89"),
}


def floor_rate(received, due):
    """回收率口径（U-29）：实收 ÷ 应收 × 100，六位小数向下取；应收为 0 → None。

    向下取的语义不变；量化位数是传输精度（让很小的正数不被抹成 0），
    显示层再截到两位——向下取幂等，两次截断结果相同。
    """
    due, received = D(due), D(received)
    if due <= 0:
        return None
    return float((received * 100 / due).quantize(D("0.000001"), rounding=ROUND_DOWN))


# ======================================================================================
def test_doc_numbers_are_self_consistent():
    """先核对清单自身：§0.2 的构成相加 = 汇总（防止抄错数）。"""
    assert sum(map(D, APPLIED_PARTS.values())) == D(EXP_DEPOSIT["applied"])
    assert sum(map(D, REFUNDED_OVERPAID_PARTS)) == D(EXP_DEPOSIT["refunded_overpaid"])
    assert D(EXP_DEPOSIT["collected"]) - D(EXP_DEPOSIT["refunded"]) - D(EXP_DEPOSIT["applied"]) == D(EXP_DEPOSIT["holding"])
    assert sum((D(a) for _, _, a in EXP_AGING), D(0)) == D(EXP_KPI["overdue_amount"])
    assert sum(c for _, c, _ in EXP_AGING) == EXP_OVERDUE_COUNT
    assert sum(EXP_OVERPAID_RETURNED.values()) == D(EXP_DEPOSIT["refunded_overpaid"]) + D(EXP_DEPOSIT["pending_overpaid"])
    assert len(VACANCY) == 62


def test_dashboard_kpi_absolute(client, admin):
    st = get(client, admin, "/dashboard/stats")
    k = st["kpi"]
    assert st["period"] == "2026-09"
    for key, exp in EXP_KPI.items():
        assert money(k[key]) == D(exp), f"kpi.{key}: {k[key]} != {exp}"
    assert k["overdue_count"] == EXP_OVERDUE_COUNT
    assert st["room_status"] == EXP_ROOM_STATUS
    assert k["total_rooms"] == 62 and k["rentable_rooms"] == 62 and k["vacant_rooms"] == 27
    # 入住率 = 在租 34 / 可租 62 = 54.838…% → 一位小数 54.8
    assert k["occupancy_rate"] == round(34 / 62 * 100, 1) == 54.8
    # 回收率 = 150026389.17 / 150044943.01 = 99.987634…% → 六位小数向下取 99.987634（显示层截成 99.98%）
    assert k["recovery_rate"] == floor_rate(EXP_KPI["month_received"], EXP_KPI["month_due"]) == 99.987634


def test_dashboard_recovery_rate_not_overstated(client, admin):
    """未收齐（还差 18553.84）时回收率不得显示成 100（上一轮 BUG-T3-01，U-29 已修：向下取）。"""
    k = get(client, admin, "/dashboard/stats")["kpi"]
    assert money(k["month_received"]) < money(k["month_due"])
    assert k["recovery_rate"] < 100.0


def test_dashboard_aging_absolute(client, admin):
    ag = get(client, admin, "/dashboard/stats")["aging"]
    assert [(b["label"], b["count"], money(b["amount"])) for b in ag] == [(l, c, D(a)) for l, c, a in EXP_AGING]


def test_dashboard_courtyard_collection_absolute(client, admin):
    """各院落收款（账期 2026-09）：
    - 场景三院（极值）= SC-49 应收 99999999.99 / 实收 99999999.98 + SC-61 应收 50000000.00（退租折算公平值）/
      实收 min(99999999.99, 50000000.00) = 50000000.00 → 149999999.99 / 149999999.98，回收率 99.99（向下取，不是 100）
    - 场景二院 = SC-57 9 月 840.02 未收 → 回收率 0
    - 场景一院 = 全局 − 另两个院落 = 44103.00 / 26389.19 → 59.83
    """
    rows = {r["name"]: r for r in get(client, admin, "/dashboard/stats")["courtyard_collection"]}
    y3, y2, y1 = rows["场景三院（极值）"], rows["场景二院"], rows["场景一院"]
    assert (money(y3["amount_due"]), money(y3["amount_received"])) == (D("149999999.99"), D("149999999.98"))
    assert y3["recovery_rate"] == floor_rate("149999999.98", "149999999.99") == 99.999999
    assert (money(y2["amount_due"]), money(y2["amount_received"])) == (D("840.02"), D("0.00"))
    assert y2["recovery_rate"] == 0.0
    due1 = D(EXP_KPI["month_due"]) - D("840.02") - D("149999999.99")
    rec1 = D(EXP_KPI["month_received"]) - D("0.00") - D("149999999.98")
    assert (due1, rec1) == (D("44103.00"), D("26389.19"))
    assert (money(y1["amount_due"]), money(y1["amount_received"])) == (due1, rec1)
    assert y1["recovery_rate"] == floor_rate(rec1, due1) == 59.835362


def test_deposit_ledger_absolute(client, admin):
    s = get(client, admin, "/reports/deposit")["summary"]
    for key, exp in EXP_DEPOSIT.items():
        assert money(s[key]) == D(exp), f"deposit.{key}: {s[key]} != {exp}"


@pytest.mark.parametrize("month,due,period_received,received", EXP_INCOME)
def test_income_report_absolute(client, admin, month, due, period_received, received):
    rows = get(client, admin, "/reports/income", months=12)["rows"]
    r = next(x for x in rows if x["month"] == month)
    assert money(r["due"]) == D(due)
    assert money(r["period_received"]) == D(period_received)
    assert money(r["received"]) == D(received)


def test_income_report_total_absolute(client, admin):
    d = get(client, admin, "/reports/income", months=12)
    assert [r["month"] for r in d["rows"]] == [m for m, *_ in EXP_INCOME]
    t = d["total"]
    assert money(t["due"]) == sum((D(x[1]) for x in EXP_INCOME), D(0)) == D("150164752.23")
    assert money(t["period_received"]) == sum((D(x[2]) for x in EXP_INCOME), D(0)) == D("150144268.72")
    assert money(t["received"]) == sum((D(x[3]) for x in EXP_INCOME), D(0)) == D("150144268.72")


def test_income_report_overpaid_returned_absolute(client, admin):
    """退回多缴冲回（按退租账期）：2 月 642.86、9 月 50002331.66、其余月 0；总计 = 台账已退多缴 + 待退多缴 = 50002974.52。"""
    d = get(client, admin, "/reports/income", months=12)
    for r in d["rows"]:
        assert money(r["overpaid_returned"]) == EXP_OVERPAID_RETURNED.get(r["month"], D("0.00")), r["month"]
    assert money(d["total"]["overpaid_returned"]) == D("50002974.52")


def test_income_report_three_buckets_and_net_formula(client, admin):
    """E3：租金 + 水电 + 其他 = 到账月实收；净收入 = 租金 + 水电 + 其他 − 维修成本（清单数据里没有房东承担的维修 → 成本 0）。"""
    d = get(client, admin, "/reports/income", months=12)
    for r, (m, _, _, recv) in zip(d["rows"], EXP_INCOME):
        buckets = money(r["rent_received"]) + money(r["utility_received"]) + money(r["other_received"])
        assert buckets == D(recv), m
        assert money(r["net"]) == buckets - money(r["cost"]), m
        assert money(r["cost"]) == 0
    t = d["total"]
    assert money(t["rent"]) + money(t["utility"]) + money(t["other"]) == D("150144268.72")
    assert money(t["net"]) == money(t["rent"]) + money(t["utility"]) + money(t["other"]) - money(t["cost"])


@pytest.mark.parametrize("month,occ,total,rate", EXP_OCC)
def test_occupancy_absolute(client, admin, month, occ, total, rate):
    rows = get(client, admin, "/reports/occupancy", months=12)["rows"]
    r = next(x for x in rows if x["month"] == month)
    assert r["occupied_room_days"] == occ
    assert r["total_room_days"] == total
    assert r["rate"] == rate


def test_vacancy_absolute(client, admin):
    d = get(client, admin, "/reports/vacancy", months=12)
    # 窗口：2025-10-01 ~ 2026-09-29 = 364 天（每间房从 2025-11-01 建档起统计 = 333 天）
    assert d["window_days"] == 364
    rows = {r["room_no"]: r for r in d["rows"]}
    assert set(rows) == set(VACANCY)
    for no, (price, occ, vac, loss) in VACANCY.items():
        r = rows[no]
        assert money(r["rent_price"]) == D(price), no
        assert (r["occupied_days"], r["vacant_days"]) == (occ, vac), no
        assert r["window_days"] == 333, no
        assert money(r["estimated_loss"]) == D(loss), f"{no} 空置损失 {r['estimated_loss']} != {loss}"
    losses = [money(r["estimated_loss"]) for r in d["rows"]]
    assert losses == sorted(losses, reverse=True)


def test_vacancy_same_day_swap_counts_one_day(client, admin):
    """D-03 修复后：SC-46 同日换租（A 7/1~9/10 = 72 天、C 9/10~9/29 = 20 天），9/10 只算一天 → 在住 91、空置 242、损失 8066.67。"""
    a_days = (dt.date(2026, 9, 10) - dt.date(2026, 7, 1)).days + 1
    c_days = (dt.date(2026, 9, 29) - dt.date(2026, 9, 10)).days + 1
    union = a_days + c_days - 1
    assert (a_days, c_days, union) == (72, 20, 91)
    r = next(x for x in get(client, admin, "/reports/vacancy", months=12)["rows"] if x["room_no"] == "SC-46")
    assert (r["occupied_days"], r["vacant_days"]) == (union, 333 - union)
    assert money(r["estimated_loss"]) == (D(1000) * (333 - union) / 30).quantize(D("0.01")) == D("8066.67")


def test_vacancy_total_loss_equals_sum_of_rows(client, admin):
    d = get(client, admin, "/reports/vacancy", months=12)
    exp = sum((D(v[3]) for v in VACANCY.values()), D(0))
    assert sum((money(r["estimated_loss"]) for r in d["rows"]), D(0)) == exp


def test_overdue_list_absolute(client, admin):
    """逾期 Tab：42 张、待收合计 23033.51，与工作台一致。"""
    items = all_bills(client, admin, status="overdue", page_size=100)
    assert len(items) == EXP_OVERDUE_COUNT
    assert sum((money(b["amount_due"]) - money(b["amount_received"]) for b in items), D(0)) == D(EXP_KPI["overdue_amount"])
    assert all(b["effective_status"] == "overdue" for b in items)


def test_invariants_green(client, admin):
    d = invariants(client, admin)
    assert d["ok"], [c for c in d["checks"] if not c["ok"]]


def test_income_export_total_row_absolute(client, admin):
    """收入报表导出的「合计」行 = 清单 §0.3 逐月之和（应收 150164752.23 / 账期实收 150144268.72 / 到账月实收 150144268.72）。"""
    from openpyxl import load_workbook
    r = client.get(f"{API}/reports/income/export", headers=admin, params={"months": 12})
    assert r.status_code == 200
    ws = load_workbook(io.BytesIO(r.content)).active
    last = [c.value for c in list(ws.iter_rows())[-1]]
    assert last[0] == "合计"
    assert D(str(last[1])) == D("150164752.23")
    assert D(str(last[2])) == D("150144268.72")
    assert D(str(last[3])) == D("150144268.72")


def test_bill_counts_absolute(client, admin):
    """账单张数（由清单各场景「期望：账单」表逐行数出：共 310 张，其中作废 22 张；押金/退还类未作废 83 张）。"""
    d = get(client, admin, "/bills", page_size=1)
    assert d["total"] == d["summary"]["status_counts"][""] == 310
    assert d["summary"]["status_counts"]["voided"] == 22
    assert get(client, admin, "/reports/deposit")["total_count"] == 83


# ---------------- 宽限 3 天（清单 §0.1 注）：临时改参数核对后立即还原 ----------------
EXP_AGING_GRACE3 = [("1-30天", 29, "17563.84"), ("31-60天", 6, "2487.67"), ("61-90天", 5, "1881.00"), ("90天以上", 0, "0.00")]


def test_overdue_with_grace_3_days_absolute(client, admin):
    """宽限 3 天：overdue_count=40，overdue_amount=21932.51，账龄桶见清单；逾期天数 = 今天 − 应缴日 − 宽限。"""
    cur = get(client, admin, "/config")["overdue_grace_days"]["value"]
    assert cur == "0"
    try:
        r = client.put(f"{API}/config", headers=admin, json={"items": {"overdue_grace_days": "3"}})
        assert r.status_code == 200, r.text
        st = get(client, admin, "/dashboard/stats")
        assert st["kpi"]["overdue_count"] == 40 and money(st["kpi"]["overdue_amount"]) == D("21932.51")
        assert [(b["label"], b["count"], money(b["amount"])) for b in st["aging"]] == [(l, c, D(a)) for l, c, a in EXP_AGING_GRACE3]
        lst = all_bills(client, admin, status="overdue", page_size=200)
        assert len(lst) == 40
        assert sum((money(b["amount_due"]) - money(b["amount_received"]) for b in lst), D(0)) == D("21932.51")
        assert get(client, admin, "/bills", page_size=1)["summary"]["status_counts"]["overdue"] == 40
        for b in st["overdue_bills"]:
            assert b["days_overdue"] == (dt.date(2026, 9, 29) - dt.date.fromisoformat(b["due_date"])).days - 3
    finally:
        r = client.put(f"{API}/config", headers=admin, json={"items": {"overdue_grace_days": "0"}})
        assert r.status_code == 200
    assert get(client, admin, "/dashboard/stats")["kpi"]["overdue_count"] == EXP_OVERDUE_COUNT
