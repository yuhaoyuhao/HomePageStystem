"""安全：登录锁定、强制改密、上传鉴权、证件号最小暴露与查重。"""
import io

from conftest import ADMIN_INIT_PASSWORD, ADMIN_PASSWORD, STAFF_PASSWORD


def test_login_lockout_after_repeated_failures(client):
    for _ in range(5):
        assert client.post("/api/v1/auth/login", json={"username": "admin", "password": "nope"}).status_code == 400
    r = client.post("/api/v1/auth/login", json={"username": "admin", "password": "nope"})
    assert r.status_code == 429 and "分钟" in r.json()["message"]
    # 锁定期间即使密码正确也不放行
    assert client.post("/api/v1/auth/login", json={"username": "admin", "password": ADMIN_INIT_PASSWORD}).status_code == 429


def test_successful_login_resets_failure_counter(client):
    for _ in range(3):
        client.post("/api/v1/auth/login", json={"username": "admin", "password": "nope"})
    assert client.post("/api/v1/auth/login", json={"username": "admin", "password": ADMIN_INIT_PASSWORD}).status_code == 200
    for _ in range(4):
        assert client.post("/api/v1/auth/login", json={"username": "admin", "password": "nope"}).status_code == 400


def test_initial_password_must_be_changed(client):
    r = client.post("/api/v1/auth/login", json={"username": "admin", "password": ADMIN_INIT_PASSWORD})
    assert r.json()["data"]["user"]["must_change_password"] is True
    headers = {"Authorization": f"Bearer {r.json()['data']['access_token']}"}
    assert client.get("/api/v1/rooms", headers=headers).status_code == 403
    assert client.get("/api/v1/auth/me", headers=headers).status_code == 200, "改密所需的接口必须放行"

    # 新密码不能太短，也不能跟旧的一样
    assert client.put("/api/v1/auth/password", headers=headers, json={"old_password": ADMIN_INIT_PASSWORD, "new_password": "short1"}).status_code == 422
    assert client.put("/api/v1/auth/password", headers=headers, json={"old_password": ADMIN_INIT_PASSWORD, "new_password": ADMIN_INIT_PASSWORD}).status_code == 400

    assert client.put("/api/v1/auth/password", headers=headers, json={"old_password": ADMIN_INIT_PASSWORD, "new_password": ADMIN_PASSWORD}).status_code == 200
    r = client.post("/api/v1/auth/login", json={"username": "admin", "password": ADMIN_PASSWORD})
    assert r.json()["data"]["user"]["must_change_password"] is False
    assert client.get("/api/v1/rooms", headers={"Authorization": f"Bearer {r.json()['data']['access_token']}"}).status_code == 200


def test_admin_reset_forces_change_again(client, admin):
    uid = client.post(
        "/api/v1/users",
        headers=admin,
        json={"username": "staff2", "real_name": "小李", "password": STAFF_PASSWORD, "role": "staff"},
    ).json()["data"]["id"]
    r = client.post("/api/v1/auth/login", json={"username": "staff2", "password": STAFF_PASSWORD})
    h = {"Authorization": f"Bearer {r.json()['data']['access_token']}"}
    client.put("/api/v1/auth/password", headers=h, json={"old_password": STAFF_PASSWORD, "new_password": "Staff#Own2026"})

    assert client.put(f"/api/v1/users/{uid}/reset-password", headers=admin, json={"new_password": "Reset#2026abc"}).status_code == 200
    r = client.post("/api/v1/auth/login", json={"username": "staff2", "password": "Reset#2026abc"})
    assert r.json()["data"]["user"]["must_change_password"] is True


def test_last_admin_is_protected(client, admin):
    me = client.get("/api/v1/auth/me", headers=admin).json()["data"]
    assert client.delete(f"/api/v1/users/{me['id']}", headers=admin).status_code == 400
    assert client.put(f"/api/v1/users/{me['id']}", headers=admin, json={"role": "staff"}).status_code == 400


def test_upload_requires_auth_and_blocks_traversal(client, admin):
    r = client.post(
        "/api/v1/uploads",
        headers=admin,
        files={"file": ("contract.png", io.BytesIO(b"\x89PNG\r\n\x1a\n" + b"0" * 64), "image/png")},
    )
    assert r.status_code == 200, r.text
    url = r.json()["data"]["url"]
    assert url.startswith("/api/v1/uploads/")

    # 未登录不给看：合同扫描件里有身份证；?token= 参数已废弃，伪造签名也不行
    assert client.get(url).status_code == 401
    assert client.get(url, headers=admin).status_code == 200
    assert client.get(f"{url}?token=whatever").status_code == 401
    assert client.get(f"{url}?exp=9999999999&sig=forged").status_code == 401

    # <img>/<a> 的合法通道是短期签名直链：签名端点要登录，签出来的链接免头可下
    signed = client.post("/api/v1/uploads/sign", headers=admin, json={"url": url})
    assert signed.status_code == 200
    direct = signed.json()["data"]["url"]
    assert direct.startswith(f"{url}?exp=")
    assert client.get(direct).status_code == 200, "有效签名直链不需要请求头"
    # 过期与篡改都拒绝
    exp = direct.split("exp=")[1].split("&")[0]
    sig = direct.split("sig=")[1]
    assert client.get(f"{url}?exp=1&sig={sig}").status_code == 401, "过期的签名不能用"
    assert client.get(f"{url}?exp={exp}&sig={'0' * len(sig)}").status_code == 401, "篡改过的签名不能用"

    # 只能给本系统上传的文件签名，乱指路径直接 404
    assert client.post("/api/v1/uploads/sign", headers=admin, json={"url": "/api/v1/users"}).status_code == 404
    assert client.post("/api/v1/uploads/sign", headers=admin, json={"url": "/api/v1/uploads/../../etc"}).status_code == 404

    # 路径穿越与非法文件名
    assert client.get("/api/v1/uploads/202601/..%2f..%2fapp%2fmain.py", headers=admin).status_code == 404
    assert client.get("/api/v1/uploads/abc/evil.png", headers=admin).status_code == 404

    r = client.post(
        "/api/v1/uploads", headers=admin, files={"file": ("x.exe", io.BytesIO(b"MZ"), "application/octet-stream")}
    )
    assert r.status_code == 400


def test_password_gate_also_covers_file_download(client, admin):
    """强制改密期间不能下载合同扫描件，也不能签出免头直链。

    下载接口曾经自己抄了一份令牌解析，抄漏了这道闸门——初始密码没改掉时别的接口
    全 403，唯独含身份证的扫描件能下载。
    """
    r = client.post(
        "/api/v1/uploads",
        headers=admin,
        files={"file": ("contract.png", io.BytesIO(b"\x89PNG\r\n\x1a\n" + b"0" * 64), "image/png")},
    )
    url = r.json()["data"]["url"]

    # 造一个还没改初始密码的账号
    client.post(
        "/api/v1/users",
        headers=admin,
        json={"username": "staff9", "real_name": "小九", "password": STAFF_PASSWORD, "role": "staff"},
    )
    r = client.post("/api/v1/auth/login", json={"username": "staff9", "password": STAFF_PASSWORD})
    token = r.json()["data"]["access_token"]
    gated = {"Authorization": f"Bearer {token}"}

    assert client.get("/api/v1/rooms", headers=gated).status_code == 403
    assert client.get(url, headers=gated).status_code == 403, "改密闸门必须覆盖文件下载"
    # 被闸住的人也签不出免头直链，否则等于绕过闸门
    assert client.post("/api/v1/uploads/sign", headers=gated, json={"url": url}).status_code == 403

    # 改完密码就能下载了
    client.put("/api/v1/auth/password", headers=gated, json={"old_password": STAFF_PASSWORD, "new_password": "Staff#Nine2026"})
    r = client.post("/api/v1/auth/login", json={"username": "staff9", "password": "Staff#Nine2026"})
    assert client.get(url, headers={"Authorization": f"Bearer {r.json()['data']['access_token']}"}).status_code == 200


def test_id_card_is_masked_and_deduplicated(client, admin):
    payload = {"name": "王五", "phone": "13900000001", "id_card_no": "110101199203044321"}
    t1 = client.post("/api/v1/tenants", headers=admin, json=payload).json()["data"]
    assert t1["id_card_no"] is None and "****" in t1["id_card_masked"]

    # 同一证件号不允许重复建档
    r = client.post("/api/v1/tenants", headers=admin, json={**payload, "name": "王五五", "phone": "13900000002"})
    assert r.status_code == 400 and "已存在" in r.json()["message"]

    # 列表页一律脱敏
    items = client.get("/api/v1/tenants", headers=admin).json()["data"]["items"]
    assert all(t["id_card_no"] is None for t in items)

    # 管理员显式索取才给原文，并留痕
    r = client.get(f"/api/v1/tenants/{t1['id']}", headers=admin, params={"reveal": 1})
    assert r.json()["data"]["id_card_no"] == "110101199203044321"
    logs = client.get("/api/v1/logs", headers=admin, params={"module": "租客"}).json()["data"]["items"]
    assert any(log["action"] == "查看证件号" for log in logs)


def test_staff_cannot_reveal_id_card(client, admin):
    t = client.post(
        "/api/v1/tenants", headers=admin, json={"name": "赵六", "phone": "13900000003", "id_card_no": "110101199505054321"}
    ).json()["data"]
    client.post(
        "/api/v1/users",
        headers=admin,
        json={"username": "staff3", "real_name": "小周", "password": STAFF_PASSWORD, "role": "staff"},
    )
    r = client.post("/api/v1/auth/login", json={"username": "staff3", "password": STAFF_PASSWORD})
    h = {"Authorization": f"Bearer {r.json()['data']['access_token']}"}
    client.put("/api/v1/auth/password", headers=h, json={"old_password": STAFF_PASSWORD, "new_password": "Staff#Zhou2026"})
    r = client.post("/api/v1/auth/login", json={"username": "staff3", "password": "Staff#Zhou2026"})
    h = {"Authorization": f"Bearer {r.json()['data']['access_token']}"}

    assert client.get(f"/api/v1/tenants/{t['id']}", headers=h, params={"reveal": 1}).status_code == 403
    assert client.get(f"/api/v1/tenants/{t['id']}", headers=h).json()["data"]["id_card_no"] is None


def test_refresh_token_flow(client):
    r = client.post("/api/v1/auth/login", json={"username": "admin", "password": ADMIN_INIT_PASSWORD})
    refresh = r.json()["data"]["refresh_token"]
    r = client.post("/api/v1/auth/refresh", json={"refresh_token": refresh})
    assert r.status_code == 200 and r.json()["data"]["access_token"]
    # access token 不能当 refresh token 用
    access = r.json()["data"]["access_token"]
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": access}).status_code == 401


def test_health_reports_database(client):
    body = client.get("/api/health").json()
    assert body["data"]["status"] == "up" and body["data"]["db"] == "up"


def test_security_headers_present(client):
    r = client.get("/api/health")
    assert r.headers.get("X-Content-Type-Options") == "nosniff"
    assert r.headers.get("X-Frame-Options") == "SAMEORIGIN"
