"""HTTP read-model contracts consumed by the rebuilt UI.

These tests deliberately build data through the public APIs so the assertions cover
the same lease, payment, refund and repair paths used by the application.
"""
from datetime import timedelta

import pytest

from conftest import CUR_MONTH_STR, TODAY, bills_of, deposit_bill_of, pay_off


def test_room_detail_exposes_effective_prices_without_changing_overrides(client, admin, base_data):
    response = client.get(f"/api/v1/rooms/{base_data['room1']}/detail", headers=admin)
    assert response.status_code == 200, response.text
    room = response.json()["data"]["room"]
    assert room["water_price"] is None
    assert room["effective_water_price"] == 4.5
    assert room["effective_electric_price"] == 1.2
    created = client.post("/api/v1/rooms", headers=admin, json={
        "courtyard_id": base_data["courtyard_id"], "room_no": "free-price", "rent_price": "800",
        "water_price": "0", "electric_price": "0",
    })
    assert created.status_code == 200, created.text
    free = client.get(f"/api/v1/rooms/{created.json()['data']['id']}/detail", headers=admin).json()["data"]["room"]
    assert free["effective_water_price"] == 0.0
    assert free["effective_electric_price"] == 0.0


def test_tenant_detail_retains_current_lease_without_revealing_identity(client, admin, base_data):
    lease = _create_lease(client, admin, room_id=base_data["room1"], tenant_id=base_data["tenant_id"],
                          start_date=TODAY, end_date=TODAY + timedelta(days=300), rent_price="1000")
    assert lease["water_price"] == 4.5
    assert lease["electric_price"] == 1.2
    detail = client.get(f"/api/v1/tenants/{base_data['tenant_id']}", headers=admin).json()["data"]
    assert detail["current_lease"]["id"] == lease["id"]
    assert detail["current_lease"]["status"] == "active"
    assert detail["current_lease"]["courtyard_name"] == "测试小院"
    assert detail["id_card_no"] is None


def _create_tenant(client, admin, *, name, phone, id_card_no):
    response = client.post(
        "/api/v1/tenants",
        headers=admin,
        json={"name": name, "phone": phone, "id_card_no": id_card_no},
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]["id"]


def _create_courtyard_room(client, admin, *, name, room_no, rent_price="1000"):
    courtyard = client.post(
        "/api/v1/courtyards",
        headers=admin,
        json={"name": name, "address": f"{name}地址"},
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


def _create_lease(client, admin, *, room_id, tenant_id, start_date, end_date, rent_price, deposit="0"):
    response = client.post(
        "/api/v1/leases",
        headers=admin,
        json={
            "room_id": room_id,
            "tenant_id": tenant_id,
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "rent_price": rent_price,
            "deposit": deposit,
            # 规则变化（ADR-0010）：签约默认另开电费押金单。这里的汇总断言按单数精确核对，
            # 明确不收电费押金，保持原场景
            "electric_deposit": "0",
            "payment_cycle": "monthly",
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]


def _list_bills(client, admin, **params):
    response = client.get("/api/v1/bills", headers=admin, params={"page_size": 100, **params})
    assert response.status_code == 200, response.text
    return response.json()["data"]


def test_bills_summary_splits_income_deposit_refund_and_preserves_legacy_totals(client, admin, base_data):
    """经营收入、押金负债、退款出账各自汇总，作废单只保留在旧列表口径。"""
    lease = _create_lease(
        client,
        admin,
        room_id=base_data["room1"],
        tenant_id=base_data["tenant_id"],
        start_date=TODAY.replace(day=1),
        end_date=TODAY + timedelta(days=300),
        rent_price="1000",
        deposit="500",
    )
    generated = client.post(
        "/api/v1/bills/generate", headers=admin, json={"period": CUR_MONTH_STR}
    )
    assert generated.status_code == 200, generated.text

    deposit = deposit_bill_of(client, admin, lease["id"])
    rent = next(
        bill for bill in bills_of(client, admin, lease["id"])
        if bill["type"] == "rent" and bill["period"] == CUR_MONTH_STR
    )
    assert deposit["amount_due"] == 500.0
    assert rent["amount_due"] == 1000.0
    pay_off(client, admin, deposit["id"], "500")
    pay_off(client, admin, rent["id"], "1000")

    void_candidate = client.post(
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
    assert void_candidate.status_code == 200, void_candidate.text
    voided = client.post(
        f"/api/v1/bills/{void_candidate.json()['data']['id']}/void", headers=admin
    )
    assert voided.status_code == 200, voided.text

    checkout = client.post(
        f"/api/v1/leases/{lease['id']}/checkout",
        headers=admin,
        json={"compensation": "0"},
    )
    assert checkout.status_code == 200, checkout.text
    settlement = checkout.json()["data"]
    assert settlement["overpaid"] == pytest.approx(33.33)

    bills_after_checkout = bills_of(client, admin, lease["id"])
    refund = next(bill for bill in bills_after_checkout if bill["type"] == "deposit_refund")
    assert refund["amount_due"] == pytest.approx(533.33)
    refunded = client.post(
        f"/api/v1/bills/{refund['id']}/refund",
        headers=admin,
        json={"amount": "100", "pay_method": "cash"},
    )
    assert refunded.status_code == 200, refunded.text

    result = _list_bills(client, admin, period=CUR_MONTH_STR)
    summary = result["summary"]
    # 规则变化（U-04 / E1，2026-10）：退租重算不再把应收 floor 到已收，租金单应收降到公平值
    # 966.67（多缴 33.33 记 overpaid_out 随押金退还），经营已收按 least(已收, 应收) 计
    assert summary["income_due"] == pytest.approx(966.67)
    assert summary["income_received"] == pytest.approx(966.67)
    assert summary["income_remaining"] == 0.0
    assert summary["deposit_due"] == 500.0
    assert summary["deposit_received"] == 500.0
    assert summary["refund_due"] == pytest.approx(533.33)
    assert summary["refund_received"] == 100.0
    assert summary["refund_remaining"] == pytest.approx(433.33)
    # Legacy totals intentionally include all live bill kinds, while the voided row
    # remains in the paginated list and status count for audit visibility.
    # 规则变化（U-04 / E1，2026-10）：租金单应收降到 966.67，全部账单应收 = 966.67 + 500 + 533.33
    assert summary["total_due"] == pytest.approx(2000.00)
    assert summary["total_received"] == pytest.approx(1600.0)
    assert summary["status_counts"]["voided"] == 1
    assert summary["count"] == 3

    by_type = {bill["type"]: bill for bill in result["items"] if bill["type"] in {"rent", "deposit", "deposit_refund"}}
    assert by_type["rent"]["counts_as_income"] is True
    assert by_type["deposit"]["counts_as_income"] is False
    assert by_type["deposit_refund"]["counts_as_income"] is False
    assert next(bill for bill in result["items"] if bill["status"] == "voided")["counts_as_income"] is True


def test_lease_summary_counts_ignore_page_and_status_but_follow_scope(client, admin, base_data):
    """租约 summary 统计完整筛选范围，不能被分页或选中 status 截断。"""
    tenant2 = _create_tenant(
        client,
        admin,
        name="李四",
        phone="13800000002",
        id_card_no="110101199001011235",
    )
    tenant3 = _create_tenant(
        client,
        admin,
        name="王五",
        phone="13800000003",
        id_card_no="110101199001011236",
    )
    other_courtyard_id, other_room_id = _create_courtyard_room(
        client, admin, name="南院", room_no="201", rent_price="800"
    )
    _create_lease(
        client,
        admin,
        room_id=base_data["room1"],
        tenant_id=base_data["tenant_id"],
        start_date=TODAY - timedelta(days=10),
        end_date=TODAY + timedelta(days=300),
        rent_price="1000",
    )
    _create_lease(
        client,
        admin,
        room_id=base_data["room2"],
        tenant_id=tenant2,
        start_date=TODAY + timedelta(days=30),
        end_date=TODAY + timedelta(days=330),
        rent_price="900",
    )
    _create_lease(
        client,
        admin,
        room_id=other_room_id,
        tenant_id=tenant3,
        start_date=TODAY - timedelta(days=5),
        end_date=TODAY + timedelta(days=300),
        rent_price="800",
    )

    all_rows = client.get("/api/v1/leases", headers=admin, params={"page": 2, "page_size": 1})
    assert all_rows.status_code == 200, all_rows.text
    all_summary = all_rows.json()["data"]["summary"]["status_counts"]
    assert all_summary["active"] == 2
    assert all_summary["pending"] == 1
    assert len(all_rows.json()["data"]["items"]) == 1

    active_page = client.get(
        "/api/v1/leases", headers=admin, params={"status": "active", "page": 2, "page_size": 1}
    )
    assert active_page.status_code == 200, active_page.text
    active_summary = active_page.json()["data"]["summary"]["status_counts"]
    assert active_summary == all_summary
    assert len(active_page.json()["data"]["items"]) == 1

    courtyard_page = client.get(
        "/api/v1/leases", headers=admin, params={"courtyard_id": base_data["courtyard_id"], "page_size": 100}
    )
    assert courtyard_page.status_code == 200, courtyard_page.text
    courtyard_summary = courtyard_page.json()["data"]["summary"]["status_counts"]
    assert courtyard_summary["active"] == 1
    assert courtyard_summary["pending"] == 1

    room_keyword = client.get(
        "/api/v1/leases", headers=admin, params={"keyword": "201", "page_size": 100}
    )
    assert room_keyword.status_code == 200, room_keyword.text
    keyword_data = room_keyword.json()["data"]
    assert [item["room_no"] for item in keyword_data["items"]] == ["201"]
    assert keyword_data["summary"]["status_counts"]["active"] == 1
    assert keyword_data["summary"]["status_counts"]["pending"] == 0
    assert keyword_data["items"][0]["courtyard_id"] == other_courtyard_id


def test_room_detail_repairs_are_scoped_and_limited_to_latest_20(client, admin, base_data):
    """房间详情只返回本房间工单，且按最新 20 条截断并回传总数。"""
    for index in range(25):
        response = client.post(
            "/api/v1/repairs",
            headers=admin,
            json={"room_id": base_data["room1"], "category": "other", "title": f"房间1工单{index:02d}"},
        )
        assert response.status_code == 200, response.text
    other = client.post(
        "/api/v1/repairs",
        headers=admin,
        json={"room_id": base_data["room2"], "category": "other", "title": "房间2工单"},
    )
    assert other.status_code == 200, other.text

    room_one = client.get(f"/api/v1/rooms/{base_data['room1']}/detail", headers=admin)
    assert room_one.status_code == 200, room_one.text
    repairs_data = room_one.json()["data"]
    assert repairs_data["repairs_total"] == 25
    assert len(repairs_data["repairs"]) == 20
    assert [item["title"] for item in repairs_data["repairs"]] == [
        f"房间1工单{index:02d}" for index in range(24, 4, -1)
    ]
    assert all(item["title"] != "房间2工单" for item in repairs_data["repairs"])

    room_two = client.get(f"/api/v1/rooms/{base_data['room2']}/detail", headers=admin)
    assert room_two.status_code == 200, room_two.text
    assert room_two.json()["data"]["repairs_total"] == 1
    assert [item["title"] for item in room_two.json()["data"]["repairs"]] == ["房间2工单"]


def test_tenant_current_lease_uses_latest_occupying_contract_without_identity_leak(client, admin, base_data):
    """到期旧合同与新 active 接续并存时，列表/详情都指向最新合同且不泄露证件原文。"""
    old = _create_lease(
        client,
        admin,
        room_id=base_data["room1"],
        tenant_id=base_data["tenant_id"],
        start_date=TODAY - timedelta(days=300),
        end_date=TODAY - timedelta(days=1),
        rent_price="1000",
    )
    new = _create_lease(
        client,
        admin,
        room_id=base_data["room2"],
        tenant_id=base_data["tenant_id"],
        start_date=TODAY,
        end_date=TODAY + timedelta(days=300),
        rent_price="1100",
    )
    assert old["status"] == "expired"
    assert new["status"] == "active"

    listed = client.get("/api/v1/tenants", headers=admin, params={"page_size": 100})
    assert listed.status_code == 200, listed.text
    tenant_row = next(item for item in listed.json()["data"]["items"] if item["id"] == base_data["tenant_id"])
    assert tenant_row["current_lease"]["id"] == new["id"]
    assert tenant_row["current_lease"]["status"] == "active"
    assert tenant_row["id_card_no"] is None

    detail = client.get(f"/api/v1/tenants/{base_data['tenant_id']}", headers=admin)
    assert detail.status_code == 200, detail.text
    data = detail.json()["data"]
    assert data["current_lease"]["id"] == new["id"]
    assert data["current_lease"]["status"] == "active"
    assert data["id_card_no"] is None
    assert "110101199001011234" not in detail.text
