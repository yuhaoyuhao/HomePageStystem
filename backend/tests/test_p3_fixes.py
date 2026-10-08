"""全面评审 P3「小缺陷、规范和体验」后端部分的回归用例（TEST_TODAY=2026-09-29）。"""
import io
import time
from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from conftest import STAFF_PASSWORD, TODAY, bills_of, month_str
from app.core.database import SessionLocal, engine
from app.domain import occupancy, periods
from app.models.models import SysState

API = "/api/v1"


def _staff(client, admin, username="p3_staff"):
    uid = client.post(f"{API}/users", headers=admin, json={
        "username": username, "real_name": "房管员", "password": STAFF_PASSWORD, "role": "staff",
    }).json()["data"]["id"]
    token = client.post(f"{API}/auth/login", json={"username": username, "password": STAFF_PASSWORD}).json()["data"]["access_token"]
    client.put(f"{API}/auth/password", headers={"Authorization": f"Bearer {token}"},
               json={"old_password": STAFF_PASSWORD, "new_password": "Staff#P3pass2026"})
    token = client.post(f"{API}/auth/login", json={"username": username, "password": "Staff#P3pass2026"}).json()["data"]["access_token"]
    return uid, {"Authorization": f"Bearer {token}"}


def _sign(client, admin, base_data, start=None, end=None, room="room1", tenant_id=None, **extra):
    start = start or (TODAY - timedelta(days=30))
    r = client.post(f"{API}/leases", headers=admin, json={
        "room_id": base_data[room], "tenant_id": tenant_id or base_data["tenant_id"],
        "start_date": start.isoformat(), "end_date": (end or TODAY + timedelta(days=300)).isoformat(),
        "rent_price": "1000", "deposit": "0", **extra,
    })
    assert r.status_code == 200, r.text
    return r.json()["data"]


# ---------------- 纯规则 ----------------
def test_pick_current_prefers_lease_with_tenant_on_site():
    """B-11：到期待退租的旧合同 + 已续约的待生效新合同 → 当前是旧合同（人住在旧合同上）。"""
    old = SimpleNamespace(id=1, status="expired")
    new = SimpleNamespace(id=2, status="pending")
    gone = SimpleNamespace(id=3, status="terminated")
    assert occupancy.pick_current([old, new, gone]) is old
    assert occupancy.pick_current([new]) is new
    assert occupancy.pick_current([gone]) is None


def test_never_occupied_and_checked_out_are_one_rule():
    """A-10：取消的合同退租日记在起租日前一天。"""
    start = date(2026, 9, 1)
    cancelled = SimpleNamespace(start_date=start, checkout_date=occupancy.never_occupied_checkout(start))
    one_day = SimpleNamespace(start_date=start, checkout_date=start)
    live = SimpleNamespace(start_date=start, checkout_date=None)
    assert occupancy.never_occupied(cancelled) and not occupancy.checked_out(cancelled)
    assert occupancy.checked_out(one_day) and not occupancy.never_occupied(one_day)
    assert not occupancy.checked_out(live) and not occupancy.never_occupied(live)


def test_last_months_crosses_year():
    assert periods.last_months(3, "2026-01") == ["2025-11", "2025-12", "2026-01"]


# ---------------- 安全与校验 ----------------
def test_anonymous_request_does_not_advance_lease_state(client, admin, base_data):
    """B-08：未登录请求先拿 401，不触发每日状态推进写库。"""
    with SessionLocal() as db:
        db.query(SysState).filter(SysState.key == "last_lease_sync").delete()
        db.commit()
    assert client.get(f"{API}/rooms").status_code == 401
    with SessionLocal() as db:
        assert db.get(SysState, "last_lease_sync") is None


def test_password_over_72_bytes_rejected(client, admin):
    """B-09：bcrypt 只取前 72 字节，超出的部分会被静默截断。"""
    r = client.post(f"{API}/users", headers=admin, json={
        "username": "long_pwd", "real_name": "长密码", "password": "密" * 30, "role": "staff",
    })
    assert r.status_code == 422 and "72 字节" in r.json()["message"], r.text


def test_unknown_username_still_runs_bcrypt(client, monkeypatch):
    """B-09：用户名不存在也跑一次 bcrypt，响应时间不再泄露账号是否存在。"""
    from app.api.v1 import auth

    calls = []
    real = auth.verify_password
    monkeypatch.setattr(auth, "verify_password", lambda p, h: calls.append(h) or real(p, h))
    assert client.post(f"{API}/auth/login", json={"username": "nobody", "password": "whatever1"}).status_code == 400
    assert calls == [auth._DUMMY_HASH]


def test_attachment_fields_only_accept_upload_paths(client, admin, base_data):
    """B-10：附件 / 图片只认上传接口生成的路径，外部链接不能存成「合同扫描件」。"""
    r = client.post(f"{API}/leases", headers=admin, json={
        "room_id": base_data["room1"], "tenant_id": base_data["tenant_id"],
        "start_date": TODAY.isoformat(), "end_date": (TODAY + timedelta(days=300)).isoformat(),
        "rent_price": "1000", "deposit": "0", "contract_files": ["https://evil.example/scan.pdf"],
    })
    assert r.status_code == 422, r.text
    r = client.post(f"{API}/repairs", headers=admin, json={
        "room_id": base_data["room1"], "title": "漏水", "images": ["javascript:alert(1)"],
    })
    assert r.status_code == 422, r.text


def test_repair_title_blank_and_tenant_blank_id_card(client, admin, base_data):
    """B-13：报修标题全是空格拒收；编辑租客时证件号填空格 = 不修改，不再把原证件号清掉。"""
    assert client.post(f"{API}/repairs", headers=admin, json={"room_id": base_data["room1"], "title": "   "}).status_code == 422
    tid = base_data["tenant_id"]
    r = client.put(f"{API}/tenants/{tid}", headers=admin, json={"name": "张三", "phone": "13800000001", "id_card_no": "   "})
    assert r.status_code == 200, r.text
    assert client.get(f"{API}/tenants/{tid}", headers=admin).json()["data"]["has_id_card"] is True


def test_batch_size_is_capped(client, admin, base_data):
    """B-13：批量抄表没有条数上限时，一个请求能塞几十万条。"""
    items = [{"room_id": base_data["room1"], "meter_type": "electric", "reading": "1"}] * 2001
    r = client.post(f"{API}/meter-readings/batch", headers=admin, json={"period": TODAY.strftime("%Y-%m"), "items": items})
    assert r.status_code == 422 and "2000" in r.json()["message"], r.text


def test_room_edit_keeps_images_and_cannot_move_courtyard_with_leases(client, admin, base_data):
    """B-14：编辑不传 images 不清空；B-22：有合同的房间不能改到别的院落（历史报表会跟着搬）。"""
    from app.models.models import Room

    with SessionLocal() as db:
        db.get(Room, base_data["room1"]).images = ["/api/v1/uploads/202609/" + "a" * 32 + ".png"]
        db.commit()
    body = {"courtyard_id": base_data["courtyard_id"], "room_no": "101", "rent_price": "1200"}
    assert client.put(f"{API}/rooms/{base_data['room1']}", headers=admin, json=body).status_code == 200
    with SessionLocal() as db:
        assert db.get(Room, base_data["room1"]).images == ["/api/v1/uploads/202609/" + "a" * 32 + ".png"]

    _sign(client, admin, base_data)
    other = client.post(f"{API}/courtyards", headers=admin, json={"name": "二号院", "address": "x"}).json()["data"]["id"]
    r = client.put(f"{API}/rooms/{base_data['room1']}", headers=admin, json={**body, "courtyard_id": other})
    assert r.status_code == 400 and r.json()["error"] == "room_has_leases", r.text


def test_cost_report_open_to_staff(client, admin, base_data):
    """B-18：维修成本对房管员开放（收入报表、工作台本来就开放）；删水费房管员也能删（产品决定）。"""
    _, staff = _staff(client, admin)
    assert client.get(f"{API}/reports/cost", headers=staff).status_code == 200
    assert client.delete(f"{API}/water-charges/999999", headers=staff).status_code == 404


def test_request_id_from_client_is_sanitized(client):
    """B-19：客户端带来的 request_id 只收短的安全字符。"""
    ok_id = client.get("/api/health", headers={"X-Request-Id": "abc-123"}).headers["X-Request-Id"]
    assert ok_id == "abc-123"
    for forged in ("x" * 65, "a b<script>"):
        got = client.get("/api/health", headers={"X-Request-Id": forged}).headers["X-Request-Id"]
        assert got != forged and len(got) <= 64


def test_import_file_error_has_code(client, admin):
    """B-12：导入文件本身的问题带错误码，前端能和行级错误分开处理。"""
    r = client.post(f"{API}/imports/tenants", headers=admin, data={"dry_run": "true"},
                    files={"file": ("t.xlsx", io.BytesIO(b"not a zip"), "application/octet-stream")})
    assert r.status_code == 400 and r.json()["error"] == "import_file_invalid", r.text


def test_upload_content_must_match_extension(client, admin):
    """B-21：改了扩展名的任意文件不能落盘。"""
    r = client.post(f"{API}/uploads", headers=admin, files={"file": ("scan.pdf", io.BytesIO(b"MZ\x90\x00"), "application/pdf")})
    assert r.status_code == 400 and r.json()["error"] == "upload_content_mismatch", r.text


def test_payment_log_in_same_transaction(client, admin, base_data, monkeypatch):
    """B-07：写日志失败时收款一起回滚；重试成功后流水和日志都在（以前重试命中幂等就永远没日志）。"""
    from app.api.v1 import bills as bills_api

    lease = _sign(client, admin, base_data)
    client.post(f"{API}/bills/generate", headers=admin, json={"period": TODAY.strftime("%Y-%m")})
    bill = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "rent")
    body = {"amount": "100", "pay_method": "cash", "idempotency_key": "p3-b07-retry-0001"}

    def boom(*args, **kwargs):
        raise RuntimeError("日志写入失败")

    monkeypatch.setattr(bills_api, "log_op", boom)
    assert client.post(f"{API}/bills/{bill['id']}/pay", headers=admin, json=body).status_code == 500
    monkeypatch.undo()
    assert next(b for b in bills_of(client, admin, lease["id"]) if b["id"] == bill["id"])["amount_received"] == 0

    r = client.post(f"{API}/bills/{bill['id']}/pay", headers=admin, json=body)
    assert r.status_code == 200 and not r.json()["data"].get("duplicated"), r.text
    logs = client.get(f"{API}/logs", headers=admin, params={"module": "收款"}).json()["data"]["items"]
    assert [log["detail"]["bill_no"] for log in logs if log["action"] == "登记收款"] == [bill["bill_no"]]


# ---------------- 金额与状态 ----------------
def test_lease_starting_today_near_expiry_is_expiring_same_day(client, admin, base_data):
    """A-11：今天起租、又在提醒窗口内到期的待生效合同，推进当天就进「即将到期」。"""
    lease = _sign(client, admin, base_data, start=TODAY + timedelta(days=1), end=TODAY + timedelta(days=10))
    with SessionLocal() as db:
        from app.services.lease_lifecycle import advance_lease_status

        advance_lease_status(db, TODAY + timedelta(days=1), expiring_days=30)
    assert client.get(f"{API}/leases/{lease['id']}", headers=admin).json()["data"]["status"] == "expiring"


def test_checkout_final_reading_over_amount_limit_is_400(client, admin, base_data):
    """A-12：终读输错一位，以前落库 DataError 1264 → 退租 500。"""
    lease = _sign(client, admin, base_data, initial_electric_reading="0")
    r = client.post(f"{API}/leases/{lease['id']}/checkout", headers=admin,
                    json={"compensation": "0", "electric_reading": "9999999999"})
    assert r.status_code == 400 and r.json()["error"] == "amount_over_limit", r.text


def test_terminated_lease_unpaid_excludes_future_prepaid_bill(client, admin, base_data):
    """A-13：退租后保留的未来账期预收单不再追缴，合同的「未收合计」不该算它。"""
    lease = _sign(client, admin, base_data, start=TODAY.replace(day=1))
    client.post(f"{API}/bills/generate", headers=admin, json={"period": TODAY.strftime("%Y-%m")})
    client.post(f"{API}/bills/generate", headers=admin, json={"period": month_str(1)})
    future = next(b for b in bills_of(client, admin, lease["id"]) if b["period"] == month_str(1) and b["type"] == "rent")
    client.post(f"{API}/bills/{future['id']}/pay", headers=admin, json={"amount": "800", "pay_method": "cash"})
    settled = client.post(f"{API}/leases/{lease['id']}/checkout", headers=admin, json={"compensation": "0"}).json()["data"]

    detail = client.get(f"{API}/leases/{lease['id']}", headers=admin).json()["data"]
    assert detail["unpaid_amount"] == settled["unpaid_total"], (detail["unpaid_amount"], settled["unpaid_total"])


def test_read_path_yields_when_write_lock_busy(client, admin, base_data):
    """A-16：读接口顺带推进状态时拿不到写入锁就让路，不把 409「出账进行中」抛给看房态的人。"""
    with SessionLocal() as db:
        db.query(SysState).filter(SysState.key == "last_lease_sync").update({SysState.value: ""})
        db.commit()
    name = f"rental:{engine.url.database}:lease_write"[:64]
    holder = engine.connect()
    try:
        assert holder.execute(text("SELECT GET_LOCK(:n, 0)"), {"n": name}).scalar() == 1
        started = time.monotonic()
        r = client.get(f"{API}/rooms", headers=admin)
        assert r.status_code == 200, r.text
        assert time.monotonic() - started < 10, "读路径只短等锁"
    finally:
        holder.execute(text("SELECT RELEASE_LOCK(:n)"), {"n": name})
        holder.close()
    with SessionLocal() as db:
        assert db.get(SysState, "last_lease_sync").value == "", "让路时当天标记回退，下一个请求再推进"


@pytest.mark.parametrize("by", ["room_id", "tenant_id"])
def test_scoped_deposit_index_matches_full(client, admin, base_data, by):
    """B-20：合同列表只为本页合同的接续链建押金索引，答案必须与全库索引一致。"""
    from app.models.models import Lease
    from app.services import deposit_settlement

    a = _sign(client, admin, base_data, start=TODAY - timedelta(days=60), end=TODAY + timedelta(days=10), deposit="1000")
    client.post(f"{API}/leases/{a['id']}/renew", headers=admin, json={
        "end_date": (TODAY + timedelta(days=375)).isoformat(), "rent_price": "1000", "deposit": "1500",
    })
    other = client.post(f"{API}/tenants", headers=admin, json={"name": "李四", "phone": "13800000009"}).json()["data"]["id"]
    _sign(client, admin, base_data, room="room2", tenant_id=other, start=TODAY - timedelta(days=5), deposit="800")
    with SessionLocal() as db:
        leases = db.query(Lease).all()
        full = deposit_settlement.index(db)
        for lease in leases:
            scoped = deposit_settlement.index(db, [lease])
            assert scoped.breakdown(lease) == full.breakdown(lease), lease.id


# ---------------- 前端改读后端的数据（C-12 / C-17 / C-26） ----------------
def test_config_publishes_business_clock_and_ranges(client, admin):
    """C-17：业务时间由后端下发；C-12：参数范围由后端下发，前端不再照抄。"""
    data = client.get(f"{API}/config", headers=admin).json()["data"]
    assert data["_now"].startswith(TODAY.isoformat())
    ranges = data["_limits"]["config_ranges"]
    assert ranges["reminder_days"] == {"label": "到期提前提醒天数", "min": 1, "max": 365, "kind": "int"}
    assert ranges["electric_deposit_default"]["kind"] == "money"


def test_tenant_gender_defaults_to_unknown(client, admin):
    """C-26：不填性别 = 未填（0），不再默认记成男；显式传 null 也一样；标签从 /meta/enums 下发。"""
    tid = client.post(f"{API}/tenants", headers=admin, json={"name": "未填性别", "phone": "13800000077"}).json()["data"]["id"]
    assert client.get(f"{API}/tenants/{tid}", headers=admin).json()["data"]["gender"] == 0
    tid2 = client.post(f"{API}/tenants", headers=admin, json={"name": "传空性别", "phone": "13800000078", "gender": None}).json()["data"]["id"]
    assert client.get(f"{API}/tenants/{tid2}", headers=admin).json()["data"]["gender"] == 0
    gender = client.get(f"{API}/meta/enums", headers=admin).json()["data"]["gender"]
    assert gender == {"1": "男", "2": "女", "unknown": "未填"}
