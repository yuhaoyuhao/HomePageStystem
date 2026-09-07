"""付款周期、固定费用、逾期宽限：账单形态随合同条款走。"""
from datetime import timedelta

from conftest import CUR_MONTH_STR, TODAY, bills_of, month_str

from app.services.bill_service import prorate


def _sign(client, admin, room_id, tenant_id, **over):
    payload = {
        "room_id": room_id,
        "tenant_id": tenant_id,
        # 从三个月前的 1 号起租，让周期锚点落在整月上，断言不受当月天数干扰
        "start_date": (TODAY.replace(day=1) - timedelta(days=1)).replace(day=1).isoformat(),
        "end_date": (TODAY + timedelta(days=400)).isoformat(),
        "rent_price": "1000",
        "deposit": "0",
        "payment_day": 1,
    }
    payload.update(over)
    r = client.post("/api/v1/leases", headers=admin, json=payload)
    assert r.status_code == 200, r.text
    return r.json()["data"]


def test_quarterly_rent_bills_only_on_cycle_start(client, admin, base_data):
    """季付：周期起始月出一张覆盖三个月的租金账单，其余月份不重复出租金。"""
    anchor = month_str(-3)
    lease = _sign(
        client,
        admin,
        base_data["room1"],
        base_data["tenant_id"],
        start_date=f"{anchor}-01",
        payment_cycle="quarterly",
    )
    for offset in range(-3, 1):
        client.post("/api/v1/bills/generate", headers=admin, json={"period": month_str(offset)})

    rent_bills = [b for b in bills_of(client, admin, lease["id"]) if b["type"] == "rent"]
    assert len(rent_bills) == 2, f"三个月一期，四个账期应出 2 张租金账单，实际 {len(rent_bills)}"
    first = next(b for b in rent_bills if b["period"] == anchor)
    assert first["amount_due"] == 3000.0, "季付租金 = 月租 × 3"
    assert first["detail"]["cycle_months"] == 3
    assert first["detail"]["cycle_end"] == month_str(-1)
    assert first["type_label"] == "周期租金"
    assert month_str(0) in [b["period"] for b in rent_bills]


def test_quarterly_utility_billed_monthly(client, admin, base_data):
    """水电只有抄表后才知道，不能跟着季度租金提前收，必须按月单独出。"""
    lease = _sign(
        client, admin, base_data["room1"], base_data["tenant_id"], start_date=f"{month_str(-3)}-01", payment_cycle="quarterly"
    )
    client.post(
        "/api/v1/meter-readings",
        headers=admin,
        json={"room_id": base_data["room1"], "meter_type": "water", "reading": "100", "billing_month": month_str(-1)},
    )
    client.post(
        "/api/v1/meter-readings",
        headers=admin,
        json={"room_id": base_data["room1"], "meter_type": "water", "reading": "120", "billing_month": CUR_MONTH_STR},
    )
    client.post("/api/v1/bills/generate", headers=admin, json={"period": CUR_MONTH_STR})

    utility = [b for b in bills_of(client, admin, lease["id"]) if b["type"] == "utility"]
    assert len(utility) == 1 and utility[0]["period"] == CUR_MONTH_STR
    assert utility[0]["detail"]["water"] == 90.0  # 用量 20 吨 × 院落水价 4.50
    assert utility[0]["amount_due"] == 90.0
    # 当月正好是新一期的起始月：租金和水电是两张独立账单，水电没有被卷进季度租金里
    rent_in_period = [b for b in bills_of(client, admin, lease["id"]) if b["type"] == "rent" and b["period"] == CUR_MONTH_STR]
    assert len(rent_in_period) == 1 and rent_in_period[0]["amount_due"] == 3000.0
    assert "water" not in (rent_in_period[0]["detail"] or {})


def test_fixed_fees_charged_every_month(client, admin, base_data):
    """网费这类固定费用按月收，月付并入综合账单。"""
    lease = _sign(
        client,
        admin,
        base_data["room1"],
        base_data["tenant_id"],
        start_date=f"{month_str(-1)}-01",
        fixed_fees=[{"name": "网费", "amount": "50"}, {"name": "垃圾清运", "amount": "10"}],
    )
    assert lease["fixed_fee_total"] == 60.0

    client.post("/api/v1/bills/generate", headers=admin, json={"period": CUR_MONTH_STR})
    rent = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "rent" and b["period"] == CUR_MONTH_STR)
    assert rent["detail"]["fixed"] == 60.0
    assert rent["amount_due"] == 1060.0
    assert "固定费用60.00" in rent["remark"]


def test_fixed_fees_prorated_on_checkout(client, admin, base_data):
    """退租当月的固定费用按住满天数折算，和租金同口径。"""
    start = TODAY.replace(day=1)
    lease = _sign(
        client,
        admin,
        base_data["room1"],
        base_data["tenant_id"],
        start_date=start.isoformat(),
        fixed_fees=[{"name": "网费", "amount": "30"}],
    )
    settlement = client.post(f"/api/v1/leases/{lease['id']}/checkout", headers=admin, json={}).json()["data"]
    days = (TODAY - start).days + 1
    days_in_month = ((TODAY.replace(day=28) + timedelta(days=4)).replace(day=1) - start).days
    # 期望值走生产同一个折算函数，精度断言到分（以前只能用 abs(...) < 0.02 的容差）
    bill = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "rent" and b["status"] != "voided")
    assert bill["detail"].get("fixed", 0) == float(prorate(30, days, days_in_month))
    assert settlement["occupied_days"] == days


def test_overdue_grace_days(client, admin, base_data):
    """逾期宽限天数是系统参数：宽限期内不该被标成逾期去催缴。"""
    lease = _sign(client, admin, base_data["room1"], base_data["tenant_id"], start_date=f"{month_str(-1)}-01")
    bill = client.post(
        "/api/v1/bills",
        headers=admin,
        json={
            "lease_id": lease["id"],
            "type": "other",
            "amount_due": "100",
            "due_date": (TODAY - timedelta(days=3)).isoformat(),
            "period": CUR_MONTH_STR,
        },
    ).json()["data"]
    assert bill["effective_status"] == "overdue"

    assert client.put("/api/v1/config", headers=admin, json={"items": {"overdue_grace_days": "5"}}).status_code == 200
    fresh = client.get(f"/api/v1/bills/{bill['id']}", headers=admin).json()["data"]
    assert fresh["effective_status"] == "unpaid", "宽限期内不算逾期"
    assert client.get("/api/v1/dashboard/stats", headers=admin).json()["data"]["kpi"]["overdue_count"] == 0

    client.put("/api/v1/config", headers=admin, json={"items": {"overdue_grace_days": "0"}})
    assert client.get(f"/api/v1/bills/{bill['id']}", headers=admin).json()["data"]["effective_status"] == "overdue"


def test_bill_no_sequence_is_unique_per_day(client, admin, base_data):
    """单据编号来自序列表，连开多张不会撞号。"""
    lease = _sign(client, admin, base_data["room1"], base_data["tenant_id"], start_date=f"{month_str(-1)}-01")
    numbers = []
    for i in range(5):
        r = client.post(
            "/api/v1/bills",
            headers=admin,
            json={"lease_id": lease["id"], "type": "other", "amount_due": "10", "due_date": TODAY.isoformat()},
        )
        assert r.status_code == 200, r.text
        numbers.append(r.json()["data"]["bill_no"])
    assert len(set(numbers)) == 5, f"编号重复: {numbers}"
    assert all(n.startswith("ZD") for n in numbers)
