"""QA 回归：参数校验缺口、退租未来账单追缴、退租后房间状态、收款金额精度。"""
from datetime import timedelta

from conftest import CUR_MONTH_STR, DAYS_IN_CUR_MONTH, NEXT_MONTH_STR, PREV_MONTH, TODAY, bills_of

from app.domain.periods import prorate


def _lease_payload(room_id, tenant_id, **over):
    payload = {
        "room_id": room_id,
        "tenant_id": tenant_id,
        "start_date": (TODAY - timedelta(days=100)).isoformat(),
        "end_date": (TODAY + timedelta(days=200)).isoformat(),
        "rent_price": "1000",
        "deposit": "1000",
    }
    payload.update(over)
    return payload


def test_lease_input_validation(client, admin, base_data):
    room, tenant = base_data["room1"], base_data["tenant_id"]
    assert client.post("/api/v1/leases", headers=admin, json=_lease_payload(room, tenant, rent_price="-500")).status_code in (400, 422)
    assert client.post("/api/v1/leases", headers=admin, json=_lease_payload(room, tenant, deposit="-100")).status_code in (400, 422)
    assert client.post("/api/v1/leases", headers=admin, json=_lease_payload(room, tenant, payment_cycle="weekly")).status_code == 422
    # 既没选老租客也没填新租客
    bad = _lease_payload(room, tenant)
    bad.pop("tenant_id")
    assert client.post("/api/v1/leases", headers=admin, json=bad).status_code == 400


def test_meter_reading_cannot_go_backwards(client, admin, base_data):
    room = base_data["room2"]
    # 规则变化（ADR-0010）：水表不再新录，读数倒退规则用电表验证
    r = client.post(
        "/api/v1/meter-readings",
        headers=admin,
        json={"room_id": room, "meter_type": "electric", "reading": "100", "reading_date": PREV_MONTH.replace(day=1).isoformat()},
    )
    assert r.status_code == 200
    r = client.post(
        "/api/v1/meter-readings",
        headers=admin,
        json={"room_id": room, "meter_type": "electric", "reading": "90", "reading_date": TODAY.isoformat()},
    )
    assert r.status_code == 400, "读数倒退必须被拒绝"


def test_checkout_voids_future_bills(client, admin, base_data):
    """提前退租：未来账期的未收账单应作废，欠款只含当期折算。"""
    lease = client.post(
        "/api/v1/leases", headers=admin, json=_lease_payload(base_data["room1"], base_data["tenant_id"])
    ).json()["data"]
    assert client.post("/api/v1/bills/generate", headers=admin, json={"period": CUR_MONTH_STR}).status_code == 200
    assert client.post("/api/v1/bills/generate", headers=admin, json={"period": NEXT_MONTH_STR}).status_code == 200

    # 折算金额用生产同一个函数算，不再在测试里抄一遍公式
    occupied = (TODAY - max(TODAY.replace(day=1), TODAY - timedelta(days=100))).days + 1
    prorated = float(prorate(1000, occupied, DAYS_IN_CUR_MONTH))

    settlement = client.post(f"/api/v1/leases/{lease['id']}/checkout", headers=admin, json={}).json()["data"]
    assert settlement["unpaid_total"] == prorated, f"欠款不应包含未来账单: {settlement['unpaid_total']}"
    # 押金没实收过，退租时不该凭空退钱
    assert settlement["deposit"] == 0.0 and settlement["refund"] <= 0

    next_bills = [b for b in bills_of(client, admin, lease["id"]) if b["period"] == NEXT_MONTH_STR]
    assert next_bills and all(b["status"] == "voided" for b in next_bills)
    unpaid_deposit = [b for b in bills_of(client, admin, lease["id"]) if b["type"] == "deposit"]
    assert unpaid_deposit and unpaid_deposit[0]["status"] == "voided", "未收的押金账单应随退租作废，避免被当成欠款"

    room = client.get("/api/v1/rooms", headers=admin, params={"keyword": "101"}).json()["data"]["items"][0]
    assert room["status"] == "vacant"


def test_checkout_with_pending_renewal_marks_room_booked(client, admin, base_data):
    lease = client.post(
        "/api/v1/leases",
        headers=admin,
        json=_lease_payload(base_data["room2"], base_data["tenant_id"], rent_price="800", deposit="800", end_date=(TODAY + timedelta(days=100)).isoformat()),
    ).json()["data"]
    r = client.post(
        f"/api/v1/leases/{lease['id']}/renew", headers=admin, json={"end_date": (TODAY + timedelta(days=465)).isoformat()}
    )
    assert r.status_code == 200, r.text
    assert client.post(f"/api/v1/leases/{lease['id']}/checkout", headers=admin, json={}).status_code == 200
    room = client.get("/api/v1/rooms", headers=admin, params={"keyword": "102"}).json()["data"]["items"][0]
    assert room["status"] == "booked", f"有未生效续约时房间应为已预订，实际 {room['status']}"


def test_payment_rounds_to_cent(client, admin, base_data):
    lease = client.post(
        "/api/v1/leases", headers=admin, json=_lease_payload(base_data["room1"], base_data["tenant_id"])
    ).json()["data"]
    bill = client.post(
        "/api/v1/bills",
        headers=admin,
        json={"lease_id": lease["id"], "type": "other", "amount_due": "10", "due_date": TODAY.isoformat(), "period": CUR_MONTH_STR},
    ).json()["data"]
    r = client.post(f"/api/v1/bills/{bill['id']}/pay", headers=admin, json={"amount": "0.005", "pay_method": "cash"})
    assert r.status_code == 200 and r.json()["data"]["bill"]["amount_received"] == 0.01


def test_negative_compensation_rejected(client, admin, base_data):
    lease = client.post(
        "/api/v1/leases",
        headers=admin,
        json=_lease_payload(base_data["room1"], base_data["tenant_id"], start_date=(TODAY - timedelta(days=5)).isoformat(), rent_price="600", deposit="600"),
    ).json()["data"]
    assert client.post(f"/api/v1/leases/{lease['id']}/checkout", headers=admin, json={"compensation": "-50"}).status_code in (400, 422)


def test_manual_bill_cannot_be_rent(client, admin, base_data):
    """手工插一张 rent 账单会挡住自动出账、并让抄表同步用错租金基数。"""
    lease = client.post(
        "/api/v1/leases", headers=admin, json=_lease_payload(base_data["room1"], base_data["tenant_id"])
    ).json()["data"]
    for bad_type in ("rent", "utility", "deposit", "deposit_refund"):
        r = client.post(
            "/api/v1/bills",
            headers=admin,
            json={"lease_id": lease["id"], "type": bad_type, "amount_due": "100", "due_date": TODAY.isoformat()},
        )
        assert r.status_code == 422, f"{bad_type} 不应允许手工创建"


def test_decimal_overflow_rejected_as_422_not_500(client, admin, base_data):
    """DECIMAL 列值域必须在 pydantic 层前置拦成 422，落到 MySQL 都是 500。

    列宽口径：金额类 DECIMAL(10,2) 上限 99,999,999.99，抄表读数 DECIMAL(12,2) 上限
    999,999,999,999.99——超限是 DataError；下限对齐迁移 0006 的 CHECK（rent/deposit/
    amount_due ≥ 0）——CHECK 违规是 3819 OperationalError。两者都以 500 收场。
    """
    cases = [
        ("房间月租超 10,2 上限", client.post("/api/v1/rooms", headers=admin, json={
            "courtyard_id": base_data["courtyard_id"], "room_no": "OVF1", "rent_price": "100000000"})),
        ("房间月租为负撞 CHECK", client.post("/api/v1/rooms", headers=admin, json={
            "courtyard_id": base_data["courtyard_id"], "room_no": "NEG1", "rent_price": "-1"})),
        ("院落水价超 10,2 上限", client.post("/api/v1/courtyards", headers=admin, json={
            "name": "超限院落", "address": "测试地址", "water_price": "100000000"})),
        ("合同月租超 10,2 上限", client.post("/api/v1/leases", headers=admin,
            json=_lease_payload(base_data["room1"], base_data["tenant_id"], rent_price="100000000"))),
        ("抄表读数超 12,2 上限", client.post("/api/v1/meter-readings", headers=admin, json={
            "room_id": base_data["room1"], "meter_type": "water", "reading": "1000000000000"})),
    ]
    for name, r in cases:
        assert r.status_code == 422, f"{name}：应前置拦成 422，实际 {r.status_code}（{r.text[:160]}）"

    # 手工开单负数撞 bill.amount_due 的 CHECK（le 已有、ge 缺失）
    lease = client.post(
        "/api/v1/leases", headers=admin, json=_lease_payload(base_data["room1"], base_data["tenant_id"])
    ).json()["data"]
    r = client.post(
        "/api/v1/bills",
        headers=admin,
        json={"lease_id": lease["id"], "type": "compensation", "amount_due": "-1", "due_date": TODAY.isoformat()},
    )
    assert r.status_code == 422, f"手工开单负数：应前置拦成 422，实际 {r.status_code}（{r.text[:160]}）"
