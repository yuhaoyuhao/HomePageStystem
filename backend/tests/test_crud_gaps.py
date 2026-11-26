"""此前的测试盲区：院落/用户管理的 CRUD、租客列表检索与删除守卫、登录解锁。

test_full_flow 只顺手碰过这些端点的成功路径，异常分支（重名、删除守卫、停用、
解锁）没有任何用例——这是 C 组补测试空白后仍然剩下的三块。
"""
from conftest import STAFF_PASSWORD


def _make_staff(client, admin, username="gap_staff", password=STAFF_PASSWORD):
    r = client.post(
        "/api/v1/users",
        headers=admin,
        json={"username": username, "real_name": "盲区测试员", "password": password, "role": "staff"},
    )
    return r.json()["data"]["id"]


def _login(client, username, password):
    r = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    return r.json()["data"]["access_token"]


def _active_staff_headers(client, admin, username="gap_staff"):
    uid = _make_staff(client, admin, username=username)
    token = _login(client, username, STAFF_PASSWORD)
    h = {"Authorization": f"Bearer {token}"}
    client.put(
        "/api/v1/auth/password",
        headers=h,
        json={"old_password": STAFF_PASSWORD, "new_password": "Staff#Gappass2026"},
    )
    token = _login(client, username, "Staff#Gappass2026")
    return uid, {"Authorization": f"Bearer {token}"}


# ---------------- 院落 ----------------
def test_courtyard_crud_and_delete_guard(client, admin):
    r = client.post(
        "/api/v1/courtyards",
        headers=admin,
        json={"name": "东院", "address": "幸福路1号", "water_price": "4.5", "electric_price": "1.2"},
    )
    assert r.status_code == 200, r.text
    cid = r.json()["data"]["id"]

    items = client.get("/api/v1/courtyards", headers=admin).json()["data"]
    assert any(c["name"] == "东院" for c in items)

    r = client.put(
        f"/api/v1/courtyards/{cid}",
        headers=admin,
        json={"name": "东院", "address": "幸福路2号", "water_price": "5.0", "electric_price": "1.2"},
    )
    assert r.status_code == 200
    updated = next(c for c in client.get("/api/v1/courtyards", headers=admin).json()["data"] if c["id"] == cid)
    assert updated["water_price"] == 5.0 and updated["address"] == "幸福路2号"

    # 还没房间就能删；有房间就挡下
    assert client.delete(f"/api/v1/courtyards/{cid}", headers=admin).status_code == 200
    assert client.get("/api/v1/courtyards", headers=admin).json()["data"] == []

    cid2 = client.post(
        "/api/v1/courtyards", headers=admin, json={"name": "西院", "address": "幸福路3号"}
    ).json()["data"]["id"]
    client.post("/api/v1/rooms", headers=admin, json={"courtyard_id": cid2, "room_no": "201", "rent_price": "800"})
    r = client.delete(f"/api/v1/courtyards/{cid2}", headers=admin)
    assert r.status_code == 400 and r.json()["error"] == "courtyard_has_rooms"


def test_courtyard_delete_is_admin_only(client, admin):
    _, staff = _active_staff_headers(client, admin, username="cy_staff")
    cid = client.post(
        "/api/v1/courtyards", headers=admin, json={"name": "南院", "address": "幸福路4号"}
    ).json()["data"]["id"]
    assert client.delete(f"/api/v1/courtyards/{cid}", headers=staff).status_code == 403
    # 但房管员可以维护院落档案
    assert (
        client.put(
            f"/api/v1/courtyards/{cid}",
            headers=staff,
            json={"name": "南院", "address": "幸福路5号", "water_price": "5", "electric_price": "1.5"},
        ).status_code
        == 200
    )


# ---------------- 租客 ----------------
def test_tenant_list_search_and_update(client, admin):
    client.post("/api/v1/tenants", headers=admin, json={"name": "张三", "phone": "13800000001"})
    client.post("/api/v1/tenants", headers=admin, json={"name": "李四", "phone": "13900009999"})

    by_name = client.get("/api/v1/tenants", headers=admin, params={"keyword": "张三"}).json()["data"]["items"]
    assert [t["name"] for t in by_name] == ["张三"]
    by_phone = client.get("/api/v1/tenants", headers=admin, params={"keyword": "9999"}).json()["data"]["items"]
    assert [t["name"] for t in by_phone] == ["李四"], "手机号支持片段检索"

    tid = by_name[0]["id"]
    r = client.put(
        f"/api/v1/tenants/{tid}", headers=admin, json={"name": "张三", "phone": "13800000002", "source": "转介绍"}
    )
    assert r.status_code == 200
    assert client.get(f"/api/v1/tenants/{tid}", headers=admin).json()["data"]["phone"] == "13800000002"


def test_tenant_delete_guard_and_blacklist(client, admin, base_data):
    # base_data 的租客无租约：可删除
    free_tenant = client.post(
        "/api/v1/tenants", headers=admin, json={"name": "王无约", "phone": "13700000001"}
    ).json()["data"]["id"]
    assert client.delete(f"/api/v1/tenants/{free_tenant}", headers=admin).status_code == 200

    # 有租约的租客不能删，引导走黑名单
    tid = base_data["tenant_id"]
    r = client.post(
        "/api/v1/leases",
        headers=admin,
        json={
            "room_id": base_data["room1"],
            "tenant_id": tid,
            "start_date": "2026-01-01",
            "end_date": "2026-12-31",
            "rent_price": "1000",
        },
    )
    assert r.status_code == 200, r.text
    r = client.delete(f"/api/v1/tenants/{tid}", headers=admin)
    assert r.status_code == 400 and r.json()["error"] == "tenant_has_leases"

    # 拉黑后新签约被拦（黑名单先于其他校验）；强制签约可越过黑名单
    assert client.put(f"/api/v1/tenants/{tid}/blacklist", headers=admin, json={"is_blacklist": True, "remark": "欠薪跑路"}).status_code == 200
    r = client.post(
        "/api/v1/leases",
        headers=admin,
        json={
            "room_id": base_data["room2"],
            "tenant_id": tid,
            "start_date": "2026-03-01",
            "end_date": "2026-12-31",
            "rent_price": "900",
        },
    )
    assert r.status_code == 400 and r.json()["error"] == "tenant_blacklisted"
    # 该租客已有一份生效中合同，即使 force 也过不了时段重叠校验（两道闸各自生效）
    r = client.post(
        "/api/v1/leases",
        headers=admin,
        json={
            "room_id": base_data["room2"],
            "tenant_id": tid,
            "start_date": "2026-03-01",
            "end_date": "2026-12-31",
            "rent_price": "900",
            "force": True,
        },
    )
    assert r.status_code == 400 and r.json()["error"] == "tenant_lease_overlap"

    # 强制签约越过黑名单：换一个没有生效合同的拉黑租客
    tid2 = client.post(
        "/api/v1/tenants", headers=admin, json={"name": "黑名单新客", "phone": "13600000001"}
    ).json()["data"]["id"]
    client.put(f"/api/v1/tenants/{tid2}/blacklist", headers=admin, json={"is_blacklist": True})
    assert (
        client.post(
            "/api/v1/leases",
            headers=admin,
            json={
                "room_id": base_data["room2"],
                "tenant_id": tid2,
                "start_date": "2026-03-01",
                "end_date": "2026-12-31",
                "rent_price": "900",
                "force": True,
            },
        ).status_code
        == 200
    )
    assert client.put(f"/api/v1/tenants/{tid}/blacklist", headers=admin, json={"is_blacklist": False}).status_code == 200


# ---------------- 用户管理 ----------------
def test_user_management_permissions_and_lifecycle(client, admin):
    _, staff = _active_staff_headers(client, admin, username="um_staff")
    uid = client.get("/api/v1/auth/me", headers=staff).json()["data"]["id"]

    # 房管员不能碰用户管理
    assert client.get("/api/v1/users", headers=staff).status_code == 403
    assert client.post("/api/v1/users", headers=staff, json={"username": "x", "real_name": "x", "password": STAFF_PASSWORD}).status_code == 403
    assert client.delete(f"/api/v1/users/{uid}", headers=staff).status_code == 403

    # 重名与不存在的用户
    r = client.post(
        "/api/v1/users", headers=admin, json={"username": "um_staff", "real_name": "重复", "password": STAFF_PASSWORD}
    )
    assert r.status_code == 400 and r.json()["error"] == "user_exists"
    assert client.put("/api/v1/users/99999", headers=admin, json={"real_name": "x"}).status_code == 404

    # 停用后不能登录
    assert client.put(f"/api/v1/users/{uid}", headers=admin, json={"status": 0}).status_code == 200
    r = client.post("/api/v1/auth/login", json={"username": "um_staff", "password": "Staff#Gappass2026"})
    assert r.status_code == 403 and r.json()["error"] == "account_disabled"


def test_admin_can_unlock_locked_account(client, admin):
    uid = _make_staff(client, admin, username="lock_staff")
    for _ in range(5):
        client.post("/api/v1/auth/login", json={"username": "lock_staff", "password": "wrong-pass"})
    r = client.post("/api/v1/auth/login", json={"username": "lock_staff", "password": STAFF_PASSWORD})
    assert r.status_code == 429, "连错 5 次应被锁定"

    users = client.get("/api/v1/users", headers=admin).json()["data"]
    assert next(u for u in users if u["id"] == uid)["locked"] is True
    assert client.put(f"/api/v1/users/{uid}/unlock", headers=admin).status_code == 200
    r = client.post("/api/v1/auth/login", json={"username": "lock_staff", "password": STAFF_PASSWORD})
    assert r.status_code == 200 and r.json()["data"]["user"]["must_change_password"] is True


def test_logs_filterable_by_module(client, admin):
    # 造两类日志
    client.post("/api/v1/courtyards", headers=admin, json={"name": "日志院", "address": "x"})
    client.put("/api/v1/config", headers=admin, json={"items": {"company_name": "日志测试"}})
    items = client.get("/api/v1/logs", headers=admin, params={"module": "院落"}).json()["data"]["items"]
    assert items and all(i["module"] == "院落" for i in items)
    modules = client.get("/api/v1/logs/modules", headers=admin).json()["data"]
    assert "院落" in modules


def test_tenant_cannot_hold_two_live_leases(client, admin, base_data):
    """同一租客不能同时持有两份生效中的合同；时段不重叠（先签后住）允许。

    前端选客卡片据此禁选（current_lease.status 在 pending/active/expiring 内）。
    """
    from datetime import timedelta

    from conftest import TODAY

    def sign(room_id, start, end):
        return client.post(
            "/api/v1/leases",
            headers=admin,
            json={
                "room_id": room_id,
                "tenant_id": base_data["tenant_id"],
                "start_date": start.isoformat(),
                "end_date": end.isoformat(),
                "rent_price": "1000",
                "deposit": "500",
            },
        )

    r = sign(base_data["room1"], TODAY - timedelta(days=65), TODAY + timedelta(days=300))
    assert r.status_code == 200 and r.json()["data"]["status"] == "active", r.text

    # 同租客另一间房、时段重叠 → 拦
    r = sign(base_data["room2"], TODAY - timedelta(days=10), TODAY + timedelta(days=100))
    assert r.status_code == 400 and r.json()["error"] == "tenant_lease_overlap"

    # 同租客另一间房、时段在第一份合同结束之后 → 放行（先签后住）
    r = sign(base_data["room2"], TODAY + timedelta(days=301), TODAY + timedelta(days=600))
    assert r.status_code == 200, r.text

    # 列表契约：current_lease.status 供前端禁选判断
    items = client.get("/api/v1/tenants", headers=admin, params={"keyword": "张三"}).json()["data"]["items"]
    assert items[0]["current_lease"]["status"] in ("pending", "active", "expiring")


def test_blacklist_undo_retracts_the_reason_it_appended(client, admin):
    """页面上拉黑后点「撤销」：状态翻回去，那次追加的原因也从备注末尾收回，别的备注不动。"""
    tid = client.post("/api/v1/tenants", headers=admin, json={"name": "王五", "phone": "13700000003", "remark": "老租客"}).json()["data"]["id"]
    assert client.put(f"/api/v1/tenants/{tid}/blacklist", headers=admin, json={"is_blacklist": True, "remark": "欠租三个月"}).status_code == 200
    detail = client.get(f"/api/v1/tenants/{tid}", headers=admin).json()["data"]
    assert detail["is_blacklist"] is True and detail["remark"] == "老租客；欠租三个月"
    # 没签过合同的档案可以删：档案接口下发 deletable，页面据此摆不摆删除
    assert detail["deletable"] is True

    r = client.put(f"/api/v1/tenants/{tid}/blacklist", headers=admin, json={"is_blacklist": False, "retract_remark": "欠租三个月"})
    assert r.status_code == 200
    detail = client.get(f"/api/v1/tenants/{tid}", headers=admin).json()["data"]
    assert detail["is_blacklist"] is False and detail["remark"] == "老租客"

    # 收回只认末尾那一段：对不上就不动
    client.put(f"/api/v1/tenants/{tid}/blacklist", headers=admin, json={"is_blacklist": True, "remark": "噪音扰民"})
    client.put(f"/api/v1/tenants/{tid}/blacklist", headers=admin, json={"is_blacklist": False, "retract_remark": "老租客"})
    assert client.get(f"/api/v1/tenants/{tid}", headers=admin).json()["data"]["remark"] == "老租客；噪音扰民"
