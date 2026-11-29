"""合同列表必须带 `deposit_paid`，口径与详情接口一致。

背景：`_serialize(lease, unpaid)` 只传两个参数时 `deposit_paid` 恒为 null，
而详情接口传了 `deposit_held(db, lease)`。列表页打开的退租弹窗拿不到实收押金，
显示的只能是合同上的 `deposit` 字段——续约沿用押金时那个数字并没有真的收到手。

同时守住「批量」这个约束：列表用 `deposit_settlement.index()` 建一次索引回答整页，
不能退回逐份调 `held()`（那会把建索引重复 page_size 次）。
"""
from datetime import timedelta

from conftest import TODAY, deposit_bill_of, pay_off


def _sign(client, admin, base_data, room_key="room1", tenant_key="tenant_id", start_days_ago=10):
    r = client.post(
        "/api/v1/leases",
        headers=admin,
        json={
            "room_id": base_data[room_key],
            "tenant_id": base_data[tenant_key],
            "start_date": (TODAY - timedelta(days=start_days_ago)).isoformat(),
            "end_date": (TODAY + timedelta(days=355)).isoformat(),
            "rent_price": "1200",
            "deposit": "1200",
            "payment_cycle": "monthly",
            "payment_day": 1,
        },
    )
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _in_list(client, admin, lease_id):
    items = client.get("/api/v1/leases", headers=admin, params={"page_size": 100}).json()["data"]["items"]
    return next(i for i in items if i["id"] == lease_id)


def test_list_returns_deposit_paid_unpaid_then_paid(client, admin, base_data):
    lease = _sign(client, admin, base_data)
    item = _in_list(client, admin, lease["id"])

    # 押金账单开了但一分没收：必须给 0.0，不能是 null（null 与「没有押金账单」同义）
    assert item["deposit_paid"] == 0.0
    assert item["deposit"] == 1200.0

    deposit = deposit_bill_of(client, admin, lease["id"])
    pay_off(client, admin, deposit["id"], "1200")

    item = _in_list(client, admin, lease["id"])
    assert item["deposit_paid"] == 1200.0


def test_list_deposit_paid_matches_detail_endpoint(client, admin, base_data):
    lease = _sign(client, admin, base_data, room_key="room2")
    deposit = deposit_bill_of(client, admin, lease["id"])
    pay_off(client, admin, deposit["id"], "1200")

    listed = _in_list(client, admin, lease["id"])
    detail = client.get(f"/api/v1/leases/{lease['id']}", headers=admin).json()["data"]
    assert listed["deposit_paid"] == detail["deposit_paid"] == 1200.0
    for key in ("unpaid_amount", "overdue_amount", "electric_deposit_paid", "deposit_total_paid", "successor"):
        assert listed[key] == detail[key]


def test_list_deposit_paid_follows_renewal_chain(client, admin, base_data):
    """续约合同自身没有押金账单，实收押金要从前驱继承——不能回退成合同上的数字。"""
    old = _sign(client, admin, base_data)
    pay_off(client, admin, deposit_bill_of(client, admin, old["id"])["id"], "1200")

    r = client.post(
        f"/api/v1/leases/{old['id']}/renew",
        headers=admin,
        json={"end_date": (TODAY + timedelta(days=700)).isoformat()},
    )
    assert r.status_code == 200, r.text
    new_id = r.json()["data"]["id"]

    # 接续合同自己的押金账单不存在，但列表要报出沿链继承来的 1200
    assert deposit_bill_of(client, admin, new_id) is None
    listed = _in_list(client, admin, new_id)
    assert listed["deposit_paid"] == 1200.0

    detail = client.get(f"/api/v1/leases/{new_id}", headers=admin).json()["data"]
    assert listed["deposit_paid"] == detail["deposit_paid"]


def test_list_deposit_paid_after_refund_matches_detail(client, admin, base_data):
    """退租退款后列表仍要与详情同口径（金额由结算算术决定，这里只锁一致性）。"""
    lease = _sign(client, admin, base_data, start_days_ago=400)
    pay_off(client, admin, deposit_bill_of(client, admin, lease["id"])["id"], "1200")

    r = client.post(
        f"/api/v1/leases/{lease['id']}/checkout",
        headers=admin,
        json={"checkout_date": TODAY.isoformat()},
    )
    assert r.status_code == 200, r.text

    listed = _in_list(client, admin, lease["id"])
    detail = client.get(f"/api/v1/leases/{lease['id']}", headers=admin).json()["data"]
    # 列表曾是 null、详情有值——修的正是这个分叉
    assert listed["deposit_paid"] is not None
    assert listed["deposit_paid"] == detail["deposit_paid"]
