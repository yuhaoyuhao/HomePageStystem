"""工作台统计的账务口径与参数边界。

除现有的押金/入住率回归外，这里用真实 HTTP 串起账单生成、部分收款、退租退款、
作废与历史账期，校验 dashboard 的账期收入过滤和院落汇总共享同一口径。
"""
from datetime import timedelta

import pytest

from conftest import (
    CUR_MONTH_STR,
    PREV_MONTH,
    PREV_MONTH_STR,
    TODAY,
    bills_of,
    deposit_bill_of,
    pay_off,
    travel_to,
)


def _create_lease(
    client,
    admin,
    room_id,
    tenant_id,
    *,
    start_date=None,
    end_date=None,
    rent_price="1000",
    deposit="0",
):
    response = client.post(
        "/api/v1/leases",
        headers=admin,
        json={
            "room_id": room_id,
            "tenant_id": tenant_id,
            "start_date": (start_date or TODAY).isoformat(),
            "end_date": (end_date or (TODAY + timedelta(days=300))).isoformat(),
            "rent_price": rent_price,
            "deposit": deposit,
            "payment_cycle": "monthly",
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]


def _create_courtyard_room(client, admin, *, courtyard_name, room_no, rent_price="1000"):
    courtyard = client.post(
        "/api/v1/courtyards",
        headers=admin,
        json={"name": courtyard_name, "address": f"{courtyard_name}地址"},
    )
    assert courtyard.status_code == 200, courtyard.text
    courtyard_id = courtyard.json()["data"]["id"]
    room = client.post(
        "/api/v1/rooms",
        headers=admin,
        json={"courtyard_id": courtyard_id, "room_no": room_no, "rent_price": rent_price},
    )
    assert room.status_code == 200, room.text
    return courtyard_id, room.json()["data"]["id"]


def _create_tenant(client, admin, *, name, phone, id_card_no):
    response = client.post(
        "/api/v1/tenants",
        headers=admin,
        json={"name": name, "phone": phone, "id_card_no": id_card_no},
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]["id"]


def _dashboard(client, admin, **params):
    response = client.get("/api/v1/dashboard/stats", headers=admin, params=params)
    assert response.status_code == 200, response.text
    return response.json()["data"]


def _bills_in_period(client, admin, period):
    response = client.get(
        "/api/v1/bills",
        headers=admin,
        params={"period": period, "page_size": 100},
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]["items"]


def test_dashboard_pending_deposit_excludes_overpaid(client, admin, base_data):
    """工作台「待退押金」与押金台账必须同源同值：押金 1000、多缴 966.67 时是 1000，不是 1966.67。

    同一笔退租结算在工作台与报表台账给出两个数，房管员按任一边去退款都会差多缴那部分。
    """
    # 当月整月租金收清后月初（起租日当天）退租：折算到 1 天，多出来的是多缴
    start = TODAY.replace(day=1)
    r = client.post("/api/v1/leases", headers=admin, json={
        "room_id": base_data["room1"], "tenant_id": base_data["tenant_id"],
        "start_date": start.isoformat(),
        "end_date": (start + timedelta(days=300)).isoformat(),
        "rent_price": "1000", "deposit": "1000",
    })
    assert r.status_code == 200, r.text
    lease = r.json()["data"]
    pay_off(client, admin, deposit_bill_of(client, admin, lease["id"])["id"], "1000")
    client.post("/api/v1/bills/generate", headers=admin, json={"period": lease["start_date"][:7]})
    rent = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "rent")
    pay_off(client, admin, rent["id"], "1000")

    settlement = client.post(
        f"/api/v1/leases/{lease['id']}/checkout", headers=admin,
        json={"compensation": "0", "checkout_date": start.isoformat()},
    ).json()["data"]
    overpaid = settlement["overpaid"]
    assert overpaid > 0, "整月租金收清、起租日当天退租必然产生多缴，否则这个用例没测到东西"

    kpi = client.get("/api/v1/dashboard/stats", headers=admin).json()["data"]["kpi"]
    summary = client.get("/api/v1/reports/deposit", headers=admin).json()["data"]["summary"]

    assert kpi["deposit_refund_pending"] == summary["pending_refund"] == 1000.0, (
        f"工作台待退押金含了多缴：{kpi}"
    )
    assert kpi["deposit_overpaid_pending"] == summary["pending_overpaid"] == float(overpaid), (
        f"多缴没有独立成一栏：{kpi}"
    )
    # 旧写法（手写 sum(amount_due - amount_received) 过滤退款单）会把两者加在一起。
    # 用退款单本身复算一遍，把「旧代码会给出的数」钉在这里，改回去就会红。
    refund_bill = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "deposit_refund")
    legacy = refund_bill["amount_due"] - refund_bill["amount_received"]
    assert legacy == kpi["deposit_refund_pending"] + kpi["deposit_overpaid_pending"] > kpi["deposit_refund_pending"]


def test_dashboard_occupancy_denominator_is_rentable_rooms(client, admin, base_data):
    """入住率的分母是可出租房间数，停用房不算。

    停用 1 间、共 2 间、在租 1 间时：入住率 100%，而总房数做分母会算成 50%，
    前端副行若也用总房数就与主数字互相推不出来。
    """
    kpi = client.get("/api/v1/dashboard/stats", headers=admin).json()["data"]["kpi"]
    assert kpi["total_rooms"] == 2 and kpi["rentable_rooms"] == 2
    assert kpi["occupancy_rate"] == 0.0

    r = client.put(
        f"/api/v1/rooms/{base_data['room2']}/status", headers=admin, json={"status": "disabled"}
    )
    assert r.status_code == 200, r.text

    client.post(
        "/api/v1/leases",
        headers=admin,
        json={
            "room_id": base_data["room1"], "tenant_id": base_data["tenant_id"],
            "start_date": TODAY.isoformat(),
            "end_date": (TODAY + timedelta(days=300)).isoformat(),
            "rent_price": "800", "deposit": "800", "payment_cycle": "monthly",
        },
    )

    kpi = client.get("/api/v1/dashboard/stats", headers=admin).json()["data"]["kpi"]
    assert kpi["total_rooms"] == 2, "停用房仍在总房数里"
    assert kpi["rentable_rooms"] == 1, "停用房不可出租，不该进分母"
    assert kpi["occupancy_rate"] == 100.0
    # 前端副行是「在租 N / rentable_rooms 间」，用 total_rooms 会显示成 1 / 2
    assert kpi["occupancy_rate"] == round(1 / kpi["rentable_rooms"] * 100, 1)


def test_dashboard_courtyard_collection_aligns_with_period_kpi(client, admin, base_data):
    """院落汇总与账期 KPI 共用排除押金/作废的口径，并保留零账单院落。"""
    other_courtyard_id, other_room_id = _create_courtyard_room(
        client, admin, courtyard_name="南院", room_no="201", rent_price="800"
    )
    empty_courtyard = client.post(
        "/api/v1/courtyards",
        headers=admin,
        json={"name": "空账院", "address": "暂无账单"},
    )
    assert empty_courtyard.status_code == 200, empty_courtyard.text
    empty_courtyard_id = empty_courtyard.json()["data"]["id"]

    lease1 = _create_lease(
        client,
        admin,
        base_data["room1"],
        base_data["tenant_id"],
        start_date=TODAY - timedelta(days=5),
        rent_price="1200",
    )
    tenant2_id = _create_tenant(
        client,
        admin,
        name="李四",
        phone="13800000002",
        id_card_no="110101199001011235",
    )
    lease2 = _create_lease(
        client,
        admin,
        other_room_id,
        tenant2_id,
        start_date=TODAY - timedelta(days=5),
        rent_price="800",
    )
    generated = client.post(
        "/api/v1/bills/generate", headers=admin, json={"period": CUR_MONTH_STR}
    )
    assert generated.status_code == 200, generated.text

    rent1 = next(b for b in bills_of(client, admin, lease1["id"]) if b["type"] == "rent" and b["period"] == CUR_MONTH_STR)
    rent2 = next(b for b in bills_of(client, admin, lease2["id"]) if b["type"] == "rent" and b["period"] == CUR_MONTH_STR)
    partial = round(rent1["amount_due"] / 2, 2)
    assert partial > 0
    pay_off(client, admin, rent1["id"], partial)
    pay_off(client, admin, rent2["id"], rent2["amount_due"])

    stats = _dashboard(client, admin, period=CUR_MONTH_STR)
    collection = {row["id"]: row for row in stats["courtyard_collection"]}
    assert set(collection) == {base_data["courtyard_id"], other_courtyard_id, empty_courtyard_id}

    first = collection[base_data["courtyard_id"]]
    second = collection[other_courtyard_id]
    empty = collection[empty_courtyard_id]
    assert first["amount_due"] == pytest.approx(rent1["amount_due"])
    assert first["amount_received"] == pytest.approx(partial)
    # 规则变化（U-29，2026-10）：回收率向下取（不足 100 不进位到 100），传输精度六位小数
    assert first["recovery_rate"] == _rate_floor6(partial, rent1["amount_due"])
    assert second["amount_due"] == pytest.approx(rent2["amount_due"])
    assert second["amount_received"] == pytest.approx(rent2["amount_due"])
    assert second["recovery_rate"] == 100.0
    assert empty["amount_due"] == 0.0
    assert empty["amount_received"] == 0.0
    assert empty["recovery_rate"] is None

    assert stats["kpi"]["month_due"] == pytest.approx(
        sum(row["amount_due"] for row in collection.values())
    )
    assert stats["kpi"]["month_received"] == pytest.approx(
        sum(row["amount_received"] for row in collection.values())
    )
    assert stats["kpi"]["recovery_rate"] == _rate_floor6(stats["kpi"]["month_received"], stats["kpi"]["month_due"])


def test_dashboard_income_excludes_deposit_refund_and_voided_bill(client, admin, base_data):
    """押金收取、押金退款和作废账单都不能改变经营收入 KPI 或收入趋势。"""
    lease = _create_lease(
        client,
        admin,
        base_data["room1"],
        base_data["tenant_id"],
        start_date=TODAY.replace(day=1),
        rent_price="1000",
        deposit="1000",
    )
    generated = client.post(
        "/api/v1/bills/generate", headers=admin, json={"period": CUR_MONTH_STR}
    )
    assert generated.status_code == 200, generated.text
    deposit = deposit_bill_of(client, admin, lease["id"])
    rent = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "rent" and b["period"] == CUR_MONTH_STR)
    pay_off(client, admin, deposit["id"], deposit["amount_due"])
    pay_off(client, admin, rent["id"], rent["amount_due"])

    manual = client.post(
        "/api/v1/bills",
        headers=admin,
        json={
            "lease_id": lease["id"],
            "type": "other",
            "period": CUR_MONTH_STR,
            "amount_due": "777",
            "due_date": TODAY.isoformat(),
        },
    )
    assert manual.status_code == 200, manual.text
    voided = client.post(f"/api/v1/bills/{manual.json()['data']['id']}/void", headers=admin)
    assert voided.status_code == 200, voided.text

    checkout = client.post(
        f"/api/v1/leases/{lease['id']}/checkout",
        headers=admin,
        json={"compensation": "0"},
    )
    assert checkout.status_code == 200, checkout.text
    refund = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "deposit_refund")
    refund_amount = refund["amount_due"] - refund["amount_received"]
    assert refund_amount > 0
    refunded = client.post(
        f"/api/v1/bills/{refund['id']}/refund",
        headers=admin,
        json={"amount": str(refund_amount), "pay_method": "cash"},
    )
    assert refunded.status_code == 200, refunded.text

    bills = _bills_in_period(client, admin, CUR_MONTH_STR)
    income_bills = [
        bill for bill in bills
        if bill["type"] not in {"deposit", "deposit_refund"} and bill["status"] != "voided"
    ]
    expected_due = sum(bill["amount_due"] for bill in income_bills)
    # 规则变化（U-04 / E1，2026-10）：退租后多缴来源单「已收 > 应收」，账期实收按 least(已收, 应收)
    expected_received = sum(min(bill["amount_received"], bill["amount_due"]) for bill in income_bills)
    stats = _dashboard(client, admin, period=CUR_MONTH_STR)
    assert stats["kpi"]["month_due"] == pytest.approx(expected_due)
    assert stats["kpi"]["month_received"] == pytest.approx(expected_received)
    assert stats["kpi"]["deposit_refund_pending"] == 0.0
    assert stats["kpi"]["deposit_overpaid_pending"] == 0.0

    income_payment_total = 0.0
    for bill in income_bills:
        detail = client.get(f"/api/v1/bills/{bill['id']}", headers=admin)
        assert detail.status_code == 200, detail.text
        income_payment_total += sum(
            payment["amount"]
            for payment in detail.json()["data"]["payments"]
            if payment["direction"] == "in"
        )
    trend_total = sum(sum(stats["income_trend"][key]) for key in ("rent", "utility", "other"))
    # 随押金退还单退回的多缴不是收入，在退租当月冲回（ADR-0005 补充）
    returned_overpaid = (refund.get("detail") or {}).get("overpaid", 0)
    assert trend_total == pytest.approx(income_payment_total - returned_overpaid)


def test_dashboard_historical_period_switches_kpi_and_trend_anchor(client, admin, base_data):
    """选择历史账期时 KPI、应收趋势和收入趋势都锚到所选月份。"""
    lease = _create_lease(
        client,
        admin,
        base_data["room1"],
        base_data["tenant_id"],
        start_date=PREV_MONTH.replace(day=1),
        rent_price="900",
    )
    for period in (PREV_MONTH_STR, CUR_MONTH_STR):
        generated = client.post(
            "/api/v1/bills/generate", headers=admin, json={"period": period}
        )
        assert generated.status_code == 200, generated.text

    previous_bill = next(
        bill for bill in bills_of(client, admin, lease["id"])
        if bill["type"] == "rent" and bill["period"] == PREV_MONTH_STR
    )
    current_bill = next(
        bill for bill in bills_of(client, admin, lease["id"])
        if bill["type"] == "rent" and bill["period"] == CUR_MONTH_STR
    )
    with travel_to(PREV_MONTH):
        pay_off(client, admin, previous_bill["id"], previous_bill["amount_due"])
    with travel_to(TODAY):
        pay_off(client, admin, current_bill["id"], current_bill["amount_due"])

    previous = _dashboard(client, admin, period=PREV_MONTH_STR)
    current = _dashboard(client, admin, period=CUR_MONTH_STR)
    assert previous["period"] == PREV_MONTH_STR
    assert current["period"] == CUR_MONTH_STR
    assert previous["kpi"]["month_due"] == pytest.approx(previous_bill["amount_due"])
    assert current["kpi"]["month_due"] == pytest.approx(current_bill["amount_due"])
    assert previous["kpi"]["month_received"] == pytest.approx(previous_bill["amount_due"])
    assert current["kpi"]["month_received"] == pytest.approx(current_bill["amount_due"])
    assert previous["income_trend"]["months"][-1] == PREV_MONTH_STR
    assert current["income_trend"]["months"][-1] == CUR_MONTH_STR
    assert previous["due_vs_received"]["months"][-1] == PREV_MONTH_STR
    assert current["due_vs_received"]["months"][-1] == CUR_MONTH_STR
    previous_trend_index = previous["income_trend"]["months"].index(PREV_MONTH_STR)
    current_trend_index = current["income_trend"]["months"].index(CUR_MONTH_STR)
    assert previous["income_trend"]["rent"][previous_trend_index] == pytest.approx(previous_bill["amount_due"])
    assert current["income_trend"]["rent"][current_trend_index] == pytest.approx(current_bill["amount_due"])


@pytest.mark.parametrize("period", ["2026-9", "2026-00", "2026-13", "0000-01"])
def test_dashboard_rejects_invalid_period(period, client, admin):
    """账期必须是真实的 YYYY-MM 月份，非法格式与月份在 HTTP 边界返回 422。"""
    response = client.get("/api/v1/dashboard/stats", headers=admin, params={"period": period})
    assert response.status_code == 422, response.text


def _rate_floor6(received, due) -> float:
    """回收率口径（U-29）：六位小数向下取，独立用 Decimal 复算。

    独立复算而不是调被测的 recovery_rate——自己判自己卷子等于没判。
    """
    from decimal import ROUND_DOWN, Decimal

    return float((Decimal(str(received)) * 100 / Decimal(str(due))).quantize(Decimal("0.000001"), rounding=ROUND_DOWN))
