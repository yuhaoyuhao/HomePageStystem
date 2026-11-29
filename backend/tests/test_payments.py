"""资金流水接口：收款/退款/作废的状态推进、幂等、越权与权限边界。

账务规则单点在 services/payment_service.py（E 组前是 API 层两份副本）；这里锁的是
HTTP 层行为与权限：收款房管员可做，退款（钱出）仅管理员（ADR 0007）。
"""
from datetime import timedelta

from conftest import (
    ADMIN_PASSWORD,
    STAFF_PASSWORD,
    TODAY,
    bills_of,
    deposit_bill_of,
    pay_off,
    travel_to,
)


def _staff_headers(client, admin, username="pay_staff"):
    client.post(
        "/api/v1/users",
        headers=admin,
        json={"username": username, "real_name": "收款员", "password": STAFF_PASSWORD, "role": "staff"},
    )
    r = client.post("/api/v1/auth/login", json={"username": username, "password": STAFF_PASSWORD})
    h = {"Authorization": f"Bearer {r.json()['data']['access_token']}"}
    client.put(
        "/api/v1/auth/password",
        headers=h,
        json={"old_password": STAFF_PASSWORD, "new_password": "Staff#Paypass2026"},
    )
    r = client.post("/api/v1/auth/login", json={"username": username, "password": "Staff#Paypass2026"})
    return {"Authorization": f"Bearer {r.json()['data']['access_token']}"}


def _signed_lease(client, admin, base_data, rent="1000", deposit="1000"):
    r = client.post(
        "/api/v1/leases",
        headers=admin,
        json={
            "room_id": base_data["room2"],
            "tenant_id": base_data["tenant_id"],
            "start_date": (TODAY - timedelta(days=40)).isoformat(),
            "end_date": (TODAY + timedelta(days=340)).isoformat(),
            "rent_price": rent,
            "deposit": deposit,
            "payment_cycle": "monthly",
            "payment_day": 1,
        },
    )
    assert r.status_code == 200, r.text
    return r.json()["data"]


def test_pay_partial_then_full(client, admin, base_data):
    lease = _signed_lease(client, admin, base_data)
    deposit = deposit_bill_of(client, admin, lease["id"])
    assert deposit["status"] == "unpaid" and deposit["amount_due"] == 1000.0
    assert deposit["amount_received"] == 0

    r = client.post(
        f"/api/v1/bills/{deposit['id']}/pay", headers=admin, json={"amount": "600", "pay_method": "wechat"}
    )
    assert r.status_code == 200, r.text
    body = r.json()["data"]
    assert body["bill"]["status"] == "partial" and body["bill"]["amount_received"] == 600.0
    assert body["payment"]["voucher_no"]

    r = client.post(f"/api/v1/bills/{deposit['id']}/pay", headers=admin, json={"amount": "400", "pay_method": "cash"})
    assert r.status_code == 200
    bill = r.json()["data"]["bill"]
    assert bill["status"] == "paid" and bill["amount_received"] == 1000.0 and bill["paid_at"]

    # 结清后再收：挡下
    r = client.post(f"/api/v1/bills/{deposit['id']}/pay", headers=admin, json={"amount": "1", "pay_method": "cash"})
    assert r.status_code == 400 and r.json()["error"] == "bill_settled"


def test_pay_rejects_overpay_and_zero(client, admin, base_data):
    lease = _signed_lease(client, admin, base_data)
    bill = deposit_bill_of(client, admin, lease["id"])

    r = client.post(f"/api/v1/bills/{bill['id']}/pay", headers=admin, json={"amount": "1000.01", "pay_method": "cash"})
    assert r.status_code == 400 and "剩余应缴" in r.json()["message"] and r.json()["error"] == "pay_over_remaining"
    r = client.post(f"/api/v1/bills/{bill['id']}/pay", headers=admin, json={"amount": "0", "pay_method": "cash"})
    assert r.status_code == 400 and r.json()["error"] == "pay_amount_invalid"
    r = client.post(f"/api/v1/bills/{bill['id']}/pay", headers=admin, json={"amount": "-5", "pay_method": "cash"})
    assert r.status_code == 400 and r.json()["error"] == "pay_amount_invalid"


def test_pay_idempotency_key_returns_same_payment(client, admin, base_data):
    lease = _signed_lease(client, admin, base_data)
    bill = deposit_bill_of(client, admin, lease["id"])
    payload = {"amount": "1000", "pay_method": "cash", "idempotency_key": "idem-pay-001"}

    first = client.post(f"/api/v1/bills/{bill['id']}/pay", headers=admin, json=payload).json()["data"]
    assert "duplicated" not in first

    # 换个金额重放：幂等键优先，返回既有流水而不是再入一笔
    second = client.post(
        f"/api/v1/bills/{bill['id']}/pay", headers=admin, json={**payload, "amount": "800"}
    ).json()["data"]
    assert second["duplicated"] is True
    assert second["payment"]["id"] == first["payment"]["id"] and second["payment"]["amount"] == 1000.0
    assert client.get(f"/api/v1/bills/{bill['id']}", headers=admin).json()["data"]["amount_received"] == 1000.0


def test_refund_is_admin_only_and_staff_gets_403(client, admin, base_data):
    # 待退押金 = 押金 − 当月按天折算的已住租金，月底会趋近 0（9/22 只剩 266.67，
    # 硬编码「退一半 300」每月 22 号起必红）。固定到每月 5 号跑：折算约 161，
    # 待退约 839，退 300 恒成立，与运行日期无关。
    with travel_to(TODAY.replace(day=5)):
        staff = _staff_headers(client, admin)
        lease = _signed_lease(client, admin, base_data)

        # 收款是房管员的日常业务：允许
        deposit = deposit_bill_of(client, admin, lease["id"])
        assert client.post(
            f"/api/v1/bills/{deposit['id']}/pay", headers=staff, json={"amount": "1000", "pay_method": "cash"}
        ).status_code == 200

        # 生成退款单需要先退租（结算会产生 deposit_refund 账单）
        settlement = client.post(
            f"/api/v1/leases/{lease['id']}/checkout", headers=admin, json={"compensation": "0"}
        ).json()["data"]
        assert settlement["refund_bill_pending"] is True
        refund_bill = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "deposit_refund")

        # 退款是钱出，仅管理员：房管员 403
        r = client.post(f"/api/v1/bills/{refund_bill['id']}/refund", headers=staff, json={"pay_method": "cash"})
        assert r.status_code == 403 and r.json()["error"] == "admin_required"

        # 管理员退一半，再退剩余
        r = client.post(
            f"/api/v1/bills/{refund_bill['id']}/refund", headers=admin, json={"amount": "300", "pay_method": "cash"}
        )
        assert r.status_code == 200, r.text
        assert r.json()["data"]["bill"]["status"] == "partial"
        r = client.post(f"/api/v1/bills/{refund_bill['id']}/refund", headers=admin, json={"pay_method": "cash"})
        assert r.status_code == 200, "amount 缺省按待退金额全额退还"
        bill = r.json()["data"]["bill"]
        assert bill["status"] == "paid" and bill["amount_received"] == bill["amount_due"]


def test_refund_idempotency_and_direction_rules(client, admin, base_data):
    # 待退押金 = 押金 − 当月按天折算已住租金：月末折算追平押金时待退为 0，
    # 结算不再生成 deposit_refund 单，下面的 next() 必炸。固定到每月 5 号跑，
    # 折算约 161、待退约 839 恒大于 0，与运行日期无关。
    with travel_to(TODAY.replace(day=5)):
        lease = _signed_lease(client, admin, base_data)
        deposit = deposit_bill_of(client, admin, lease["id"])

        # 退款单才能登记退款：押金单不行
        r = client.post(f"/api/v1/bills/{deposit['id']}/refund", headers=admin, json={"pay_method": "cash"})
        assert r.status_code == 400 and r.json()["error"] == "not_a_refund_bill"

        client.post(f"/api/v1/bills/{deposit['id']}/pay", headers=admin, json={"amount": "1000", "pay_method": "cash"})
        client.post(f"/api/v1/leases/{lease['id']}/checkout", headers=admin, json={"compensation": "0"})
        refund_bill = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "deposit_refund")

        payload = {"pay_method": "cash", "idempotency_key": "idem-refund-001"}
        first = client.post(f"/api/v1/bills/{refund_bill['id']}/refund", headers=admin, json=payload).json()["data"]
        assert "duplicated" not in first
        second = client.post(f"/api/v1/bills/{refund_bill['id']}/refund", headers=admin, json=payload).json()["data"]
        assert second["duplicated"] is True and second["payment"]["id"] == first["payment"]["id"]


def test_void_rules_and_permission(client, admin, base_data):
    staff = _staff_headers(client, admin, username="void_staff")
    lease = _signed_lease(client, admin, base_data)
    bill = deposit_bill_of(client, admin, lease["id"])

    # 作废是管理员的动作
    assert client.post(f"/api/v1/bills/{bill['id']}/void", headers=staff).status_code == 403

    # 有收款的账单不能作废
    pay_off(client, admin, bill["id"], "1000")
    r = client.post(f"/api/v1/bills/{bill['id']}/void", headers=admin)
    assert r.status_code == 400 and r.json()["error"] == "bill_void_has_payments"

    # 未收的账单可以作废，作废后不能再收
    manual = client.post(
        "/api/v1/bills",
        headers=admin,
        json={"lease_id": lease["id"], "type": "other", "amount_due": "50", "due_date": TODAY.isoformat(), "remark": "网费"},
    ).json()["data"]
    assert client.post(f"/api/v1/bills/{manual['id']}/void", headers=admin).status_code == 200
    r = client.post(f"/api/v1/bills/{manual['id']}/pay", headers=admin, json={"amount": "50", "pay_method": "cash"})
    assert r.status_code == 400 and r.json()["error"] == "bill_already_voided"


def test_password_reset_bumps_token_version(client, admin):
    """管理员重置密码后，被重置者手里的令牌要立刻失效（token_version 的用户侧入口）。"""
    staff = _staff_headers(client, admin, username="reset_staff")
    uid = client.get("/api/v1/auth/me", headers=staff).json()["data"]["id"]
    client.put(f"/api/v1/users/{uid}/reset-password", headers=admin, json={"new_password": "Reset#Paypass2026"})
    assert client.get("/api/v1/auth/me", headers=staff).status_code == 401
    r = client.post("/api/v1/auth/login", json={"username": "reset_staff", "password": ADMIN_PASSWORD})
    assert r.status_code == 400, "重置密码后旧密码不能再用"
