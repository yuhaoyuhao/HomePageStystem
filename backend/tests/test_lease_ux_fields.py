"""合同接口下发给页面的「判断」：系统能判断的不留给用户。

- 已续约的合同不再放「续约」入口（再续会被 lease_creation 拒），并带出接续 / 前驱合同；
- 未收里已逾期的部分单列 `overdue_amount`（口径 services/overdue），页面只把它标红；
- 已退租的合同说清是怎么结束的（退租 / 取消 / 续约接续）；
- 列表摘要给「N 天内到期、还没续约」的份数（口径 succession，与工作台同数）；
- 退租预览带出末月电费与来源，留空终读时人能看到这笔电费没算。
"""
from datetime import timedelta

from conftest import TODAY, deposit_bill_of, electric_deposit_bill_of, pay_off


def _sign(client, admin, base_data, start, end, room_key="room1", tenant_id=None, **over):
    body = {
        "room_id": base_data[room_key],
        "tenant_id": tenant_id or base_data["tenant_id"],
        "start_date": start.isoformat(),
        "end_date": end.isoformat(),
        "rent_price": "1200",
        "deposit": "1200",
        "electric_deposit": "0",
        "payment_cycle": "monthly",
        "payment_day": 1,
        **over,
    }
    r = client.post("/api/v1/leases", headers=admin, json=body)
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _detail(client, admin, lease_id):
    return client.get(f"/api/v1/leases/{lease_id}", headers=admin).json()["data"]


def _listed(client, admin, lease_id, **params):
    data = client.get("/api/v1/leases", headers=admin, params={"page_size": 100, **params}).json()["data"]
    return next(i for i in data["items"] if i["id"] == lease_id), data["summary"]


def test_renewed_lease_hides_renew_and_links_both_ways(client, admin, base_data):
    old = _sign(client, admin, base_data, TODAY - timedelta(days=20), TODAY + timedelta(days=20))
    assert old["can_renew"] is True
    assert old["successor"] is None

    r = client.post(f"/api/v1/leases/{old['id']}/renew", headers=admin, json={"end_date": (TODAY + timedelta(days=400)).isoformat()})
    assert r.status_code == 200, r.text
    new = r.json()["data"]

    listed, summary = _listed(client, admin, old["id"])
    assert listed["can_renew"] is False
    assert listed["can_checkout"] is True  # 已续约照样能退租（A-07）
    assert listed["successor"]["lease_no"] == new["lease_no"]
    # 已续约的不算「要跟进续约」
    assert summary["renewal_follow_up"] == 0

    detail = _detail(client, admin, new["id"])
    assert detail["predecessor"]["id"] == old["id"]
    assert detail["successor"] is None


def test_follow_up_counts_unrenewed_expiring(client, admin, base_data):
    lease = _sign(client, admin, base_data, TODAY - timedelta(days=200), TODAY + timedelta(days=10))
    _, summary = _listed(client, admin, lease["id"])
    assert summary["renewal_follow_up"] == 1
    assert summary["reminder_days"] >= 10


def test_overdue_amount_is_only_the_overdue_part(client, admin, base_data):
    # 已经起租 10 天：押金单应缴日 = 起租日，已过 → 逾期
    started = _sign(client, admin, base_data, TODAY - timedelta(days=10), TODAY + timedelta(days=300))
    item, _ = _listed(client, admin, started["id"])
    assert item["unpaid_amount"] == 1200.0
    assert item["overdue_amount"] == 1200.0

    # 下个月才起租：押金还没到应缴日，待收但不逾期（另一位租客：同一人时段不能重叠）
    other = client.post("/api/v1/tenants", headers=admin, json={"name": "李四", "phone": "13800000002"}).json()["data"]["id"]
    future = _sign(client, admin, base_data, TODAY + timedelta(days=20), TODAY + timedelta(days=300), room_key="room2", tenant_id=other)
    item, _ = _listed(client, admin, future["id"])
    assert item["unpaid_amount"] == 1200.0
    assert item["overdue_amount"] == 0.0
    assert _detail(client, admin, future["id"])["overdue_amount"] == 0.0

    pay_off(client, admin, deposit_bill_of(client, admin, started["id"])["id"], "1200")
    assert _detail(client, admin, started["id"])["overdue_amount"] == 0.0


def test_end_reason_tells_cancel_from_checkout(client, admin, base_data):
    pending = _sign(client, admin, base_data, TODAY + timedelta(days=5), TODAY + timedelta(days=300))
    assert client.post(f"/api/v1/leases/{pending['id']}/cancel", headers=admin).status_code == 200
    detail = _detail(client, admin, pending["id"])
    assert detail["end_reason"] == "cancelled"
    assert detail["end_reason_label"] == "已取消"

    lease = _sign(client, admin, base_data, TODAY - timedelta(days=40), TODAY + timedelta(days=300), room_key="room2")
    r = client.post(f"/api/v1/leases/{lease['id']}/checkout", headers=admin, json={"checkout_date": TODAY.isoformat()})
    assert r.status_code == 200, r.text
    detail = _detail(client, admin, lease["id"])
    assert detail["end_reason"] == "checked_out"
    assert detail["end_reason_label"] == "已退租"
    # 还住着的合同没有结束原因
    assert _detail(client, admin, pending["id"])["can_renew"] is False


def test_cancelled_contract_is_not_reported_as_predecessor(client, admin, base_data):
    """只有日期连续不代表续约，取消的待生效合同不能成为新合同的前驱。"""
    cancelled = _sign(
        client,
        admin,
        base_data,
        TODAY + timedelta(days=30),
        TODAY + timedelta(days=60),
    )
    response = client.post(f"/api/v1/leases/{cancelled['id']}/cancel", headers=admin)
    assert response.status_code == 200, response.text

    successor = _sign(
        client,
        admin,
        base_data,
        TODAY + timedelta(days=61),
        TODAY + timedelta(days=120),
    )
    assert _detail(client, admin, successor["id"])["predecessor"] is None


def test_checkout_preview_reports_last_month_electric(client, admin, base_data):
    lease = _sign(client, admin, base_data, TODAY - timedelta(days=40), TODAY + timedelta(days=300))
    for bill in (deposit_bill_of(client, admin, lease["id"]), electric_deposit_bill_of(client, admin, lease["id"])):
        if bill and float(bill["amount_due"]) > 0:
            pay_off(client, admin, bill["id"], bill["amount_due"])
    r = client.post(
        f"/api/v1/leases/{lease['id']}/checkout", headers=admin, params={"dry_run": True},
        json={"checkout_date": TODAY.isoformat()},
    )
    assert r.status_code == 200, r.text
    preview = r.json()["data"]
    assert preview["electric"] == 0.0
    assert preview["electric_source"] == "none"


def test_renewed_lease_stays_renewed_after_successor_checks_out(client, admin, base_data):
    """A 续约成 B、A 收口；后来 B 也办了退租。A 仍是「续约接续」结束的，链接还在，不变成「已退租」。

    接续合同的口径归 services/succession.successors_of：状态不限，只排除被取消（从没入住）的。
    """
    old = _sign(client, admin, base_data, TODAY - timedelta(days=200), TODAY - timedelta(days=10))
    r = client.post(f"/api/v1/leases/{old['id']}/renew", headers=admin, json={"end_date": (TODAY + timedelta(days=300)).isoformat()})
    assert r.status_code == 200, r.text
    new = r.json()["data"]
    detail = _detail(client, admin, old["id"])
    assert detail["end_reason"] == "renewed"
    assert detail["successor"]["id"] == new["id"]

    r = client.post(f"/api/v1/leases/{new['id']}/checkout", headers=admin, json={"checkout_date": TODAY.isoformat()})
    assert r.status_code == 200, r.text
    detail = _detail(client, admin, old["id"])
    assert detail["end_reason"] == "renewed"
    assert detail["end_reason_label"] != "已退租"
    assert detail["successor"]["id"] == new["id"]
    listed, _ = _listed(client, admin, old["id"])
    assert listed["end_reason"] == "renewed"
    assert _detail(client, admin, new["id"])["predecessor"]["id"] == old["id"]
