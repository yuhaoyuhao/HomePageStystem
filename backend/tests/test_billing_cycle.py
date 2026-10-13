"""逾期宽限、单据编号序列。

规则变化（决定 D1 / D8）：平房只有月付、没有固定费用，季付 / 半年付 / 年付的周期单与固定费用
计算代码已删除，原本覆盖它们的用例（季付周期单、季付水电按月单出、固定费进综合单、固定费退租折算）
一并删除；「入口拒绝」的用例见 test_lease_creation.py。
"""
from datetime import timedelta

from conftest import CUR_MONTH_STR, TODAY, month_str


def _sign(client, admin, room_id, tenant_id, **over):
    payload = {
        "room_id": room_id,
        "tenant_id": tenant_id,
        # 从上月 1 号起租，让账期落在整月上，断言不受当月天数干扰
        "start_date": (TODAY.replace(day=1) - timedelta(days=1)).replace(day=1).isoformat(),
        "end_date": (TODAY + timedelta(days=400)).isoformat(),
        "rent_price": "1000",
        "deposit": "0",
        # 规则变化（ADR-0010）：签约默认另开 300 元电费押金单。本组用例只看租金/水电账单，
        # 明确不收电费押金，免得那张待收押金单混进逾期计数
        "electric_deposit": "0",
        "payment_day": 1,
    }
    payload.update(over)
    r = client.post("/api/v1/leases", headers=admin, json=payload)
    assert r.status_code == 200, r.text
    return r.json()["data"]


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
