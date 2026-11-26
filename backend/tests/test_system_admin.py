"""系统参数、用户管理、操作日志与请求标识。

按所有者模块归组（原先按修复轮次分散在 test_fix_round_* / test_review_fix_* / test_p*_fixes）。
"""
from conftest import STAFF_PASSWORD, TODAY

API = "/api/v1"


def _staff(client, admin, username="p2_staff"):
    uid = client.post(f"{API}/users", headers=admin, json={
        "username": username, "real_name": "评审房管员", "password": STAFF_PASSWORD, "role": "staff",
    }).json()["data"]["id"]
    token = client.post(f"{API}/auth/login", json={"username": username, "password": STAFF_PASSWORD}).json()["data"]["access_token"]
    client.put(f"{API}/auth/password", headers={"Authorization": f"Bearer {token}"},
               json={"old_password": STAFF_PASSWORD, "new_password": "Staff#P2pass2026"})
    token = client.post(f"{API}/auth/login", json={"username": username, "password": "Staff#P2pass2026"}).json()["data"]["access_token"]
    return uid, {"Authorization": f"Bearer {token}"}


def sign(client, h, room, tenant, start, end, **kw):
    body = {"room_id": room, "tenant_id": tenant, "start_date": start, "end_date": end, "rent_price": "1000", "deposit": "0"}
    body.update(kw)
    r = client.post(f"{API}/leases", headers=h, json=body)
    assert r.status_code == 200, r.text
    return r.json()["data"]["id"]


def test_delete_user_with_traces_is_refused(client, admin, base_data):
    """B-06：登录过的用户至少有一条日志；删掉后日志与流水查不到操作人，只能停用。"""
    uid, _ = _staff(client, admin)
    r = client.delete(f"{API}/users/{uid}", headers=admin)
    assert r.status_code == 400 and r.json()["error"] == "user_has_records", r.text
    assert client.put(f"{API}/users/{uid}", headers=admin, json={"status": 0}).status_code == 200

    fresh = client.post(f"{API}/users", headers=admin, json={
        "username": "never_used", "real_name": "没用过", "password": STAFF_PASSWORD, "role": "staff",
    }).json()["data"]["id"]
    assert client.delete(f"{API}/users/{fresh}", headers=admin).status_code == 200, "从没留过痕的用户仍可删"


def test_request_id_from_client_is_sanitized(client):
    """B-19：客户端带来的 request_id 只收短的安全字符。"""
    ok_id = client.get("/api/health", headers={"X-Request-Id": "abc-123"}).headers["X-Request-Id"]
    assert ok_id == "abc-123"
    for forged in ("x" * 65, "a b<script>"):
        got = client.get("/api/health", headers={"X-Request-Id": forged}).headers["X-Request-Id"]
        assert got != forged and len(got) <= 64


def test_config_publishes_business_clock_and_ranges(client, admin):
    """C-17：业务时间由后端下发；C-12：参数范围由后端下发，前端不再照抄。"""
    data = client.get(f"{API}/config", headers=admin).json()["data"]
    assert data["_now"].startswith(TODAY.isoformat())
    ranges = data["_limits"]["config_ranges"]
    assert ranges["reminder_days"] == {"label": "到期提前提醒天数", "min": 1, "max": 365, "kind": "int"}
    assert ranges["electric_deposit_default"]["kind"] == "money"


def test_delete_disabled_admin_allowed(client, admin, base_data):
    r = client.post(f"{API}/users", headers=admin,
                    json={"username": "admin2", "real_name": "二号", "password": "Passw0rd!x", "role": "admin"})
    uid = r.json()["data"]["id"]
    assert client.put(f"{API}/users/{uid}", headers=admin, json={"status": 0}).status_code == 200
    r = client.delete(f"{API}/users/{uid}", headers=admin)
    assert r.status_code == 200, r.text


def test_reminder_days_applies_today_and_validated(client, admin, base_data):
    h = admin
    lid = sign(client, h, base_data["room1"], base_data["tenant_id"], "2026-09-01", "2026-11-15")
    assert client.get(f"{API}/leases/{lid}", headers=h).json()["data"]["status"] == "active"
    assert client.put(f"{API}/config", headers=h, json={"items": {"reminder_days": "60"}}).status_code == 200
    assert client.get(f"{API}/leases/{lid}", headers=h).json()["data"]["status"] == "expiring"

    for bad in ("abc", "0", "366", ""):
        r = client.put(f"{API}/config", headers=h, json={"items": {"reminder_days": bad}})
        assert r.status_code == 400 and r.json()["error"] == "config_value_invalid", (bad, r.text)
    r = client.put(f"{API}/config", headers=h, json={"items": {"overdue_grace_days": "91"}})
    assert r.status_code == 400
    r = client.put(f"{API}/config", headers=h, json={"items": {"company_name": "  "}})
    assert r.status_code == 400
    cfg = client.get(f"{API}/config", headers=h).json()["data"]
    assert cfg["reminder_days"]["value"] == "60"


def test_user_list_says_which_accounts_can_be_deleted(client, admin, base_data):
    """用户列表下发 deletable，与删除接口同一个护栏：留过痕的为 False，删除照样被拒；没用过的为 True。"""
    uid, _ = _staff(client, admin, username="used_once")
    fresh = client.post(f"{API}/users", headers=admin, json={
        "username": "brand_new", "real_name": "新来的", "password": STAFF_PASSWORD, "role": "staff",
    }).json()["data"]["id"]
    users = {u["id"]: u for u in client.get(f"{API}/users", headers=admin).json()["data"]}
    assert users[uid]["deletable"] is False
    assert users[fresh]["deletable"] is True
    assert client.delete(f"{API}/users/{uid}", headers=admin).json()["error"] == "user_has_records"
    assert client.delete(f"{API}/users/{fresh}", headers=admin).status_code == 200


def test_log_detail_text_is_readable_chinese(client, admin, base_data):
    """操作日志带一句中文明细：键名翻成中文，状态值按模块取 domain 的中文标签，id 这类排查用的键不显示。"""
    order = client.post(f"{API}/repairs", headers=admin, json={"room_id": base_data["room1"], "title": "灯不亮"}).json()["data"]
    client.put(f"{API}/repairs/{order['id']}", headers=admin, json={"status": "cancelled"})
    items = client.get(f"{API}/logs", headers=admin, params={"module": "报修"}).json()["data"]["items"]
    update = next(item for item in items if item["action"] == "更新工单")
    assert update["detail"]["to"] == "cancelled", "原始明细照样下发"
    assert f"工单：{order['order_no']}" in update["detail_text"]
    assert "原状态：待受理" in update["detail_text"] and "新状态：已取消" in update["detail_text"]
    assert "cancelled" not in update["detail_text"]
    created = next(item for item in client.get(f"{API}/logs", headers=admin, params={"module": "房间"}).json()["data"]["items"] if item["action"] == "新建")
    assert created["detail_text"] in ("名称：101", "名称：102"), created["detail_text"]
