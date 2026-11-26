"""报修工单：登记 → 处理 → 完成，费用按承担方分流到成本报表或租客账单。"""
from datetime import timedelta

from conftest import TODAY, bills_of


def _sign(client, admin, base_data):
    r = client.post(
        "/api/v1/leases",
        headers=admin,
        json={
            "room_id": base_data["room1"],
            "tenant_id": base_data["tenant_id"],
            "start_date": (TODAY - timedelta(days=30)).isoformat(),
            "end_date": (TODAY + timedelta(days=300)).isoformat(),
            "rent_price": "1200",
            "deposit": "0",
        },
    )
    assert r.status_code == 200, r.text
    return r.json()["data"]


def test_repair_lifecycle_landlord_cost(client, admin, base_data):
    lease = _sign(client, admin, base_data)
    r = client.post(
        "/api/v1/repairs",
        headers=admin,
        json={"room_id": base_data["room1"], "category": "water_electric", "title": "厨房水龙头漏水", "description": "一直滴水"},
    )
    assert r.status_code == 200, r.text
    order = r.json()["data"]
    assert order["order_no"].startswith("BX")
    assert order["status"] == "pending" and order["lease_id"] == lease["id"]
    assert order["tenant_name"] is None or order["reporter"] == "张三"

    r = client.put(f"/api/v1/repairs/{order['id']}", headers=admin, json={"status": "processing", "handler_name": "维修师傅老李"})
    assert r.status_code == 200 and r.json()["data"]["status"] == "processing"

    r = client.put(
        f"/api/v1/repairs/{order['id']}",
        headers=admin,
        json={"status": "done", "cost": "120.5", "cost_bearer": "landlord", "result": "换了阀芯"},
    )
    done = r.json()["data"]
    assert done["status"] == "done" and done["cost"] == 120.5 and done["finished_at"]
    assert done["bill_id"] is None, "房东承担的维修费不该向租客开账单"

    cost = client.get("/api/v1/reports/cost", headers=admin).json()["data"]
    assert cost["total"] == 120.5
    assert cost["by_category"][0]["category"] == "water_electric" and cost["by_category"][0]["count"] == 1

    income = client.get("/api/v1/reports/income", headers=admin).json()["data"]
    assert income["total"]["cost"] == 120.5, "维修成本要进收入报表的净收入口径"


def test_repair_billed_to_tenant_creates_bill(client, admin, base_data):
    lease = _sign(client, admin, base_data)
    order = client.post(
        "/api/v1/repairs",
        headers=admin,
        json={"room_id": base_data["room1"], "category": "door_window", "title": "玻璃破裂"},
    ).json()["data"]

    r = client.put(
        f"/api/v1/repairs/{order['id']}",
        headers=admin,
        json={"status": "done", "cost": "180", "cost_bearer": "tenant", "result": "换玻璃，租客自行损坏"},
    )
    assert r.status_code == 200, r.text
    done = r.json()["data"]
    assert done["bill_id"] is not None

    bill = next(b for b in bills_of(client, admin, lease["id"]) if b["id"] == done["bill_id"])
    assert bill["type"] == "compensation" and bill["amount_due"] == 180.0
    assert order["order_no"] in bill["remark"]

    # 再更新一次不应重复开账单
    client.put(f"/api/v1/repairs/{order['id']}", headers=admin, json={"result": "补充说明"})
    comp = [b for b in bills_of(client, admin, lease["id"]) if b["type"] == "compensation"]
    assert len(comp) == 1

    cost = client.get("/api/v1/reports/cost", headers=admin).json()["data"]
    assert cost["total"] == 0.0 and cost["tenant_billed"] == 180.0


def test_repair_shows_on_dashboard(client, admin, base_data):
    _sign(client, admin, base_data)
    for i in range(2):
        client.post(
            "/api/v1/repairs", headers=admin, json={"room_id": base_data["room1"], "title": f"问题{i}", "category": "other"}
        )
    kpi = client.get("/api/v1/dashboard/stats", headers=admin).json()["data"]
    assert kpi["kpi"]["repair_open"] == 2
    assert len(kpi["open_repairs"]) == 2


def test_repair_filters_and_delete_guard(client, admin, base_data):
    _sign(client, admin, base_data)
    o1 = client.post(
        "/api/v1/repairs", headers=admin, json={"room_id": base_data["room1"], "title": "灯不亮", "category": "water_electric"}
    ).json()["data"]
    o2 = client.post(
        "/api/v1/repairs", headers=admin, json={"room_id": base_data["room1"], "title": "门锁坏", "category": "door_window"}
    ).json()["data"]
    client.put(f"/api/v1/repairs/{o2['id']}", headers=admin, json={"status": "done", "cost": "50"})

    assert client.get("/api/v1/repairs", headers=admin, params={"status": "open"}).json()["data"]["total"] == 1
    assert client.get("/api/v1/repairs", headers=admin, params={"category": "door_window"}).json()["data"]["total"] == 1
    assert client.get("/api/v1/repairs", headers=admin, params={"keyword": "灯"}).json()["data"]["total"] == 1

    assert client.delete(f"/api/v1/repairs/{o1['id']}", headers=admin).status_code == 200

    # 已生成账单的工单不能删
    o3 = client.post(
        "/api/v1/repairs", headers=admin, json={"room_id": base_data["room1"], "title": "水管爆裂", "category": "water_electric"}
    ).json()["data"]
    client.put(f"/api/v1/repairs/{o3['id']}", headers=admin, json={"status": "done", "cost": "300", "cost_bearer": "tenant"})
    assert client.delete(f"/api/v1/repairs/{o3['id']}", headers=admin).status_code == 400


def test_repair_tab_counts_follow_filters(client, admin, base_data):
    """页签计数跟着院落 / 房间 / 分类 / 关键词走（不跟状态走，否则别的页签都成 0）；页头的 open_count 仍是全局。"""
    _sign(client, admin, base_data)
    client.post("/api/v1/repairs", headers=admin, json={"room_id": base_data["room1"], "title": "灯不亮", "category": "water_electric"})
    done = client.post("/api/v1/repairs", headers=admin, json={"room_id": base_data["room1"], "title": "门锁坏", "category": "door_window"}).json()["data"]
    client.put(f"/api/v1/repairs/{done['id']}", headers=admin, json={"status": "done", "result": "换锁"})
    client.post("/api/v1/repairs", headers=admin, json={"room_id": base_data["room2"], "title": "窗户漏风", "category": "door_window"})

    room1 = client.get("/api/v1/repairs", headers=admin, params={"room_id": base_data["room1"]}).json()["data"]["summary"]
    assert room1["status_counts"] == {"pending": 1, "done": 1}
    assert room1["filtered_open_count"] == 1
    assert room1["open_count"] == 2, "页头与侧栏角标说的是全部院落"

    doors = client.get("/api/v1/repairs", headers=admin, params={"category": "door_window", "status": "pending"}).json()["data"]
    assert doors["total"] == 1
    assert doors["summary"]["status_counts"] == {"pending": 1, "done": 1}, "选中某个状态时，其余状态的计数仍在"
