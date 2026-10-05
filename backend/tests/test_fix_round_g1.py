"""修复轮 G1：D-03（同日换租那天被算两次占用）与 D-04（多缴来源单的到账月收入分桶失真）。

缺陷描述与手算期望见 docs/testing/金额场景数据清单.md「疑似缺陷」。每条用例断言**正确期望**，
金额在注释里独立手算，不从被测接口反推。接口用例按 TEST_TODAY=2026-09-29 编排。
"""
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest

from conftest import FROZEN_TODAY, bills_of, deposit_bill_of, pay_off
from app.core.database import SessionLocal
from app.domain import occupancy
from app.services.bill_service import income_payments, split_payment

needs_frozen_today = pytest.mark.skipif(
    FROZEN_TODAY != date(2026, 9, 29), reason="算例按 TEST_TODAY=2026-09-29 编排"
)

API = "/api/v1"
SC38 = {"rent": 666.67, "water": 15, "electric": 60}  # 应收 741.67


# ======================================================== D-04：split_payment 的多缴口径（纯函数）
def test_d04_single_overpaid_payment_excess_goes_to_rent():
    """SC-38：应收 741.67、一笔收 1015。应收以内 741.67 按行项目：租金 666.67 / 水电 75；
    多缴 1015 − 741.67 = 273.33 整笔进租金桶 → (940.00, 75.00, 0)。报表再从租金桶冲回 273.33。"""
    assert split_payment("rent", SC38, "741.67", "1015") == (940.0, 75.0, 0.0)
    assert split_payment("rent", SC38, "741.67", "1015", received_before=0) == (940.0, 75.0, 0.0)


def test_d04_multiple_payments_crossing_due():
    """先收 500（全在应收内）、再收 515（241.67 在应收内、273.33 超出）。
    第 1 笔：租金 666.67×500/741.67 = 449.44，水电 75×500/741.67 = 50.56
    第 2 笔：应收内 241.67 → 租金 217.23、水电 24.44；超出 273.33 进租金 → 490.56
    合计：租金 940.00、水电 75.00，与一次收清相同。"""
    first = split_payment("rent", SC38, "741.67", "500", received_before=0)
    second = split_payment("rent", SC38, "741.67", "515", received_before="500")
    assert first == (449.44, 50.56, 0.0)
    assert second == (490.56, 24.44, 0.0)
    assert round(first[0] + second[0], 2) == 940.0 and round(first[1] + second[1], 2) == 75.0


def test_d04_payment_entirely_after_due_reached_is_all_rent():
    """之前已收满应收，这笔整笔是多缴：全部记租金（哪怕账单是水电类）。"""
    assert split_payment("rent", SC38, "741.67", "100", received_before="741.67") == (100.0, 0.0, 0.0)
    assert split_payment("electric", {"electric": 60}, "60", "40", received_before="60") == (40.0, 0.0, 0.0)


def test_d04_within_due_unchanged_by_received_before():
    """没超过应收时，received_before 不影响结果（与修复前的按比例分摊一致）。"""
    detail = {"rent": 1000, "water": 90, "electric": 60}
    assert split_payment("rent", detail, 1150, 575) == (500.0, 75.0, 0.0)
    assert split_payment("rent", detail, 1150, 575, received_before=575) == (500.0, 75.0, 0.0)


def test_d04_negative_reversal_and_bucket_sum_invariant():
    """负数流水（撤销抵扣）先冲超出部分再冲应收以内部分；三桶之和恒等于这笔金额。"""
    assert split_payment("rent", SC38, "741.67", "-273.33", received_before="1015") == (-273.33, 0.0, 0.0)
    cases = [("1015", 0), ("515", "500"), ("-300", "1015"), ("0.01", "741.66"), ("0.02", "741.66"), ("10", "0")]
    for amount, before in cases:
        parts = split_payment("rent", SC38, "741.67", amount, received_before=before)
        assert Decimal(str(sum(parts))).quantize(Decimal("0.01")) == Decimal(amount), (amount, before, parts)


# ======================================================== D-03：按天并集（纯函数）
def _lease(start, end, checkout=None, status="active"):
    return SimpleNamespace(start_date=start, end_date=end, checkout_date=checkout, status=status)


def test_d03_same_day_handover_counted_once():
    """SC-46：A 7/1 起、9/10 退租（72 天），C 9/10 起仍在住到 9/29（20 天）→ 并集 91 天，不是 92。"""
    a = _lease(date(2026, 7, 1), date(2027, 6, 30), checkout=date(2026, 9, 10), status="terminated")
    c = _lease(date(2026, 9, 10), date(2027, 9, 9))
    today_ = date(2026, 9, 29)
    assert occupancy.occupied_days([a, c], date(2025, 11, 1), today_, today_) == 91
    # 只看 9 月（9/1 ~ 9/29）：A 10 天 + C 20 天 − 重叠 1 天 = 29
    assert occupancy.occupied_days([a, c], date(2026, 9, 1), today_, today_) == 29


def test_d03_non_same_day_and_cancelled_unaffected():
    today_ = date(2026, 9, 29)
    a = _lease(date(2026, 9, 5), date(2027, 9, 4), checkout=date(2026, 9, 10), status="terminated")
    c = _lease(date(2026, 9, 12), date(2027, 9, 11))
    # 9/5 ~ 9/10 = 6 天，9/12 ~ 9/29 = 18 天，中间 9/11 空置 → 24
    assert occupancy.occupied_days([a, c], date(2026, 9, 1), today_, today_) == 24
    # 取消的合同（退租日 = 起租日前一天）不占用
    cancelled = _lease(date(2026, 9, 20), date(2027, 9, 19),
                       checkout=occupancy.never_occupied_checkout(date(2026, 9, 20)), status="terminated")
    assert occupancy.occupied_days([cancelled], date(2026, 9, 1), today_, today_) == 0
    assert occupancy.occupied_days([], date(2026, 9, 1), today_, today_) == 0


# ======================================================== 接口：空置报表与入住率
_phone = iter(range(13700000000, 13799999999))


def _room(client, admin, base_data, room_no, rent="1000"):
    r = client.post(f"{API}/rooms", headers=admin,
                    json={"courtyard_id": base_data["courtyard_id"], "room_no": room_no, "rent_price": rent})
    assert r.status_code == 200, r.text
    return r.json()["data"]["id"]


def _sign(client, admin, room_id, start, end, name):
    tenant = client.post(f"{API}/tenants", headers=admin, json={"name": name, "phone": str(next(_phone))})
    assert tenant.status_code == 200, tenant.text
    r = client.post(f"{API}/leases", headers=admin, json={
        "room_id": room_id, "tenant_id": tenant.json()["data"]["id"], "start_date": start, "end_date": end,
        "rent_price": "1000", "deposit": "0", "electric_deposit": "0"})
    assert r.status_code == 200, r.text
    return r.json()["data"]["id"]


def _checkout(client, admin, lease_id, body):
    r = client.post(f"{API}/leases/{lease_id}/checkout", headers=admin, json=body)
    assert r.status_code == 200, r.text
    return r.json()["data"]


@needs_frozen_today
def test_d03_reports_dedupe_same_day_handover(client, admin, base_data):
    """SC-04 型复现：房间 3 月有过一段租期（让统计窗口从 3/1 开始、9 月初有空置日），
    9/5 签 A、9/10 退租、同日签 C（仍在住）。对照房间：A' 9/5 签、9/10 退租、9/12 签 C'。"""
    same = _room(client, admin, base_data, "G1-S")
    x = _sign(client, admin, same, "2026-03-01", "2027-02-28", "早期")
    _checkout(client, admin, x, {"checkout_date": "2026-03-31"})
    a = _sign(client, admin, same, "2026-09-05", "2027-09-04", "换租A")
    _checkout(client, admin, a, {"checkout_date": "2026-09-10"})
    _sign(client, admin, same, "2026-09-10", "2027-09-09", "换租C")

    gap = _room(client, admin, base_data, "G1-G")
    a2 = _sign(client, admin, gap, "2026-09-05", "2027-09-04", "对照A")
    _checkout(client, admin, a2, {"checkout_date": "2026-09-10"})
    _sign(client, admin, gap, "2026-09-12", "2027-09-11", "对照C")

    rows = {r["room_no"]: r for r in client.get(f"{API}/reports/vacancy", headers=admin,
                                                    params={"months": 12}).json()["data"]["rows"]}
    # 同日换租房：窗口 3/1 ~ 9/29 = 31+30+31+30+31+31+29 = 213 天；
    # 占用 = 3 月 31 天 + 9/5 ~ 9/29 并集 25 天 = 56（修复前 57）；空置 157；损失 1000×157÷30 = 5233.33
    s = rows["G1-S"]
    assert (s["window_days"], s["occupied_days"], s["vacant_days"], s["estimated_loss"]) == (213, 56, 157, 5233.33)
    # 对照房：窗口 9/5 ~ 9/29 = 25 天；占用 6 + 18 = 24、空置 1（9/11），损失 33.33——不受影响
    g = rows["G1-G"]
    assert (g["window_days"], g["occupied_days"], g["vacant_days"], g["estimated_loss"]) == (25, 24, 1, 33.33)

    occ = {r["month"]: r for r in client.get(f"{API}/reports/occupancy", headers=admin,
                                                 params={"months": 12}).json()["data"]["rows"]}
    # 9 月在住房日：同日换租房 25（修复前 26）+ 对照房 24 + base_data 两间空房 0 = 49。
    # 总房日不断言：base_data 两间房的建档时间取数据库服务器时钟（不受 TEST_TODAY 冻结），分母随真实日期变
    assert occ["2026-09"]["occupied_room_days"] == 49
    # 3 月：同日换租房 31/31，对照房尚未进入统计
    assert (occ["2026-03"]["occupied_room_days"], occ["2026-03"]["total_room_days"]) == (31, 31)


# ======================================================== 接口：收入报表 / 工作台趋势
def _overpaid_source_bill(client, admin, base_data):
    """9 月单 1000 分两笔收清（9/2 收 400、9/29 收 600），9/20 带终读 160、水费 30 退租：
    单据改写为 租金 1000×20÷30 = 666.67 + 水 30 + 电 (160−100)×1.20 = 72 → 应收 768.67；
    已收 1000，多缴 231.33（随押金退还单退回，退租账期 9 月从租金桶冲回）。"""
    r = client.post(f"{API}/leases", headers=admin, json={
        "room_id": base_data["room2"], "tenant_id": base_data["tenant_id"], "start_date": "2026-09-01",
        "end_date": "2027-08-31", "rent_price": "1000", "deposit": "1000", "electric_deposit": "0", "payment_day": 1})
    assert r.status_code == 200, r.text
    lease = r.json()["data"]
    pay_off(client, admin, deposit_bill_of(client, admin, lease["id"])["id"], "1000")
    client.post(f"{API}/meter-readings", headers=admin, json={
        "room_id": base_data["room2"], "meter_type": "electric", "reading": "100",
        "reading_date": "2026-08-31", "billing_month": "2026-08"})
    assert client.post(f"{API}/bills/generate", headers=admin, json={"period": "2026-09"}).status_code == 200
    bill = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "rent" and b["period"] == "2026-09")
    r = client.post(f"{API}/bills/{bill['id']}/pay", headers=admin,
                    json={"amount": "400", "pay_method": "cash", "paid_at": "2026-09-02T10:00:00"})
    assert r.status_code == 200, r.text
    pay_off(client, admin, bill["id"], "600")
    s = _checkout(client, admin, lease["id"],
                  {"checkout_date": "2026-09-20", "electric_reading": "160", "water_amount": "30"})
    assert s["overpaid"] == 231.33
    after = next(b for b in bills_of(client, admin, lease["id"]) if b["id"] == bill["id"])
    assert (after["amount_due"], after["amount_received"]) == (768.67, 1000.0)
    return bill["id"]


@needs_frozen_today
def test_d04_income_report_and_dashboard_buckets_follow_real_lines(client, admin, base_data):
    """期望（按真实构成）：9 月到账收入 租金 666.67、水电 102.00、其他 0，合计 768.67。
    逐笔分桶：400 → 租金 346.92 / 水电 53.08；600 → 应收内 368.67 → 租金 319.75 / 水电 48.92，
    超出 231.33 进租金；租金 346.92 + 551.08 − 冲回 231.33 = 666.67，水电 53.08 + 48.92 = 102.00。
    修复前 600 按 600÷768.67 的比例分摊（没截在应收）：水电 132.70、租金 635.97。"""
    _overpaid_source_bill(client, admin, base_data)
    row = next(r for r in client.get(f"{API}/reports/income", headers=admin, params={"months": 1})
               .json()["data"]["rows"] if r["month"] == "2026-09")
    assert row["rent_received"] == 666.67, row
    assert row["utility_received"] == 102.0, row
    assert row["other_received"] == 0.0
    assert row["received"] == 768.67 and row["overpaid_returned"] == 231.33

    trend = client.get(f"{API}/dashboard/stats", headers=admin).json()["data"]["income_trend"]
    i = trend["months"].index("2026-09")
    assert (trend["rent"][i], trend["utility"][i], trend["other"][i]) == (
        row["rent_received"], row["utility_received"], row["other_received"])


@needs_frozen_today
def test_d04_received_before_counts_flows_outside_the_window(client, admin, base_data):
    """窗口从 9/10 开始时 9/2 那笔不在结果里，但 9/29 那笔的「之前已收」仍是 400（按账单全部流水累计）：
    应收内 368.67 → 租金 319.75 / 水电 48.92，超出 231.33 进租金 → (551.08, 48.92, 0)。"""
    _overpaid_source_bill(client, admin, base_data)
    with SessionLocal() as db:
        rows = income_payments(db, date(2026, 9, 10))
    # 9/10 之后的收入流水只有 9/29 收的 600（押金单不是收入）
    assert len(rows) == 1 and rows[0][0] >= datetime(2026, 9, 10)
    _, rent, utility, other = rows[0]
    assert (rent, utility, other) == (551.08, 48.92, 0.0)
