"""令牌版本与会话生命周期：改密/重置/停用/登出必须能当场吊销旧令牌。

以前 access token 签出来 12 小时内无法作废——管理员重置了密码，对方手里的旧令牌
照样一路畅通。这组用例锁住 token_version 的四个递增点与 refresh 轮换。
"""
from conftest import ADMIN_INIT_PASSWORD, ADMIN_PASSWORD, STAFF_PASSWORD


def _login(client, username, password):
    r = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _make_staff(client, admin, username="staff_v1"):
    client.post(
        "/api/v1/users",
        headers=admin,
        json={"username": username, "real_name": "会话测试员", "password": STAFF_PASSWORD, "role": "staff"},
    )
    data = _login(client, username, STAFF_PASSWORD)
    r = client.put(
        "/api/v1/auth/password",
        headers={"Authorization": f"Bearer {data['access_token']}"},
        json={"old_password": STAFF_PASSWORD, "new_password": "Staff#V1pass2026"},
    )
    assert r.status_code == 200, r.text
    return _login(client, username, "Staff#V1pass2026")


def test_change_password_revokes_old_tokens(client):
    old = _login(client, "admin", ADMIN_INIT_PASSWORD)
    old_access = {"Authorization": f"Bearer {old['access_token']}"}
    assert client.get("/api/v1/auth/me", headers=old_access).status_code == 200

    # 改密响应直接带新令牌对，当前会话无缝续用；别的会话全部吊销
    r = client.put(
        "/api/v1/auth/password",
        headers=old_access,
        json={"old_password": ADMIN_INIT_PASSWORD, "new_password": ADMIN_PASSWORD},
    )
    assert r.status_code == 200, r.text
    tokens = r.json()["data"]
    assert tokens["access_token"] and tokens["refresh_token"]

    assert client.get("/api/v1/auth/me", headers=old_access).status_code == 401, "旧 access token 必须立即失效"
    new_access = {"Authorization": f"Bearer {tokens['access_token']}"}
    assert client.get("/api/v1/auth/me", headers=new_access).status_code == 200

    # 旧 refresh token 一起作废，新 refresh token 可用
    r = client.post("/api/v1/auth/refresh", json={"refresh_token": old["refresh_token"]})
    assert r.status_code == 401
    r = client.post("/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert r.status_code == 200 and r.json()["data"]["access_token"]


def test_admin_reset_revokes_target_sessions(client, admin):
    data = _make_staff(client, admin)
    old_access = {"Authorization": f"Bearer {data['access_token']}"}
    uid = client.get("/api/v1/auth/me", headers=old_access).json()["data"]["id"]

    client.put(f"/api/v1/users/{uid}/reset-password", headers=admin, json={"new_password": "Reset#V1pass2026"})

    assert client.get("/api/v1/auth/me", headers=old_access).status_code == 401, "被重置者的旧令牌必须当场作废"
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": data["refresh_token"]}).status_code == 401
    r = client.post("/api/v1/auth/login", json={"username": "staff_v1", "password": "Reset#V1pass2026"})
    assert r.json()["data"]["user"]["must_change_password"] is True


def test_disable_and_reenable_keep_old_tokens_dead(client, admin):
    data = _make_staff(client, admin)
    old_access = {"Authorization": f"Bearer {data['access_token']}"}
    uid = client.get("/api/v1/auth/me", headers=old_access).json()["data"]["id"]

    client.put(f"/api/v1/users/{uid}", headers=admin, json={"status": 0})
    assert client.get("/api/v1/auth/me", headers=old_access).status_code == 401

    # 重新启用也不让停用前的旧令牌复活（版本号在停用时已经递增过）
    client.put(f"/api/v1/users/{uid}", headers=admin, json={"status": 1})
    assert client.get("/api/v1/auth/me", headers=old_access).status_code == 401
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": data["refresh_token"]}).status_code == 401
    r = client.post("/api/v1/auth/login", json={"username": "staff_v1", "password": "Staff#V1pass2026"})
    assert r.status_code == 200


def test_logout_revokes_everything(client, admin):
    data = _make_staff(client, admin)
    headers = {"Authorization": f"Bearer {data['access_token']}"}
    assert client.get("/api/v1/auth/me", headers=headers).status_code == 200

    assert client.post("/api/v1/auth/logout", headers=headers).status_code == 200
    assert client.get("/api/v1/auth/me", headers=headers).status_code == 401
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": data["refresh_token"]}).status_code == 401


def test_refresh_rotates_token(client):
    data = _login(client, "admin", ADMIN_INIT_PASSWORD)
    r = client.post("/api/v1/auth/refresh", json={"refresh_token": data["refresh_token"]})
    assert r.status_code == 200, r.text
    body = r.json()["data"]
    # 轮换：续期响应带新的 refresh token；新 pair 能继续用
    assert body["refresh_token"]
    r2 = client.post("/api/v1/auth/refresh", json={"refresh_token": body["refresh_token"]})
    assert r2.status_code == 200
    access = {"Authorization": f"Bearer {body['access_token']}"}
    assert client.get("/api/v1/auth/me", headers=access).status_code == 200
