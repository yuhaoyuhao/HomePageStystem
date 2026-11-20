"""合同状态推进（所有者 `services/lease_lifecycle`）与合同写锁（所有者 `services/lease_write_lock`），ADR-0004。

按所有者模块归组（原先按修复轮次分散在 test_fix_round_* / test_review_fix_* / test_p*_fixes）。
"""
import time
from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from conftest import deposit_bill_of, pay_off, TODAY
from tests.lease_helpers import _lease_payload, _sign

from app.core.database import engine, SessionLocal
from app.domain import clock as clock_module
from app.domain.clock import FrozenClock
from app.models.models import SysState
from app.services import lease_write_lock

API = "/api/v1"
DAY = date(2026, 9, 29)
_ENGINES = []


def _sign_p3(client, admin, base_data, start=None, end=None, room="room1", tenant_id=None, **extra):
    start = start or (TODAY - timedelta(days=30))
    r = client.post(f"{API}/leases", headers=admin, json={
        "room_id": base_data[room], "tenant_id": tenant_id or base_data["tenant_id"],
        "start_date": start.isoformat(), "end_date": (end or TODAY + timedelta(days=300)).isoformat(),
        "rent_price": "1000", "deposit": "0", **extra,
    })
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _lease(client, admin, room, tenant, start, end, rent="1000", deposit="1000", pay_deposit=True):
    r = client.post(f"{API}/leases", headers=admin, json={
        "room_id": room, "tenant_id": tenant, "start_date": start.isoformat(), "end_date": end.isoformat(),
        "rent_price": rent, "deposit": deposit, "payment_day": 1,
    })
    assert r.status_code == 200, r.text
    lease = r.json()["data"]
    if pay_deposit and Decimal(deposit) > 0:
        pay_off(client, admin, deposit_bill_of(client, admin, lease["id"])["id"], deposit)
    return lease


@pytest.fixture()
def frozen_day_0929(client):
    previous = clock_module.use(FrozenClock(DAY))
    yield
    clock_module.use(previous)
    while _ENGINES:
        _ENGINES.pop().dispose()


def test_run_lease_write_retries_deadlock_victim_then_succeeds(client):
    """锁外兜底：work 第一次被选为 1213 牺牲者 → 回滚重来，第二次成功；非锁冲突的错误照常抛出。"""
    class _Orig(Exception):
        pass

    def deadlock(code):
        return OperationalError("stmt", {}, _Orig(code, "Deadlock found"))

    db = SessionLocal()
    try:
        calls = []

        def flaky():
            calls.append(1)
            if len(calls) == 1:
                raise deadlock(1213)
            return "ok"

        assert lease_write_lock.run_lease_write(db, flaky) == "ok" and len(calls) == 2

        calls.clear()

        def always():
            calls.append(1)
            raise deadlock(1205)

        with pytest.raises(OperationalError):
            lease_write_lock.run_lease_write(db, always)
        assert len(calls) == lease_write_lock.WRITE_ATTEMPTS  # 有限次，不无限重试

        calls.clear()

        def other_error():
            calls.append(1)
            raise deadlock(1054)  # 不是锁冲突：不重试

        with pytest.raises(OperationalError):
            lease_write_lock.run_lease_write(db, other_error)
        assert len(calls) == 1
    finally:
        db.close()


def test_run_lease_write_is_reentrant(client):
    """嵌套调用（退租路由里再强制推进状态）不自己等自己：内层直接执行。"""
    db = SessionLocal()
    try:
        assert lease_write_lock.run_lease_write(db, lambda: lease_write_lock.run_lease_write(db, lambda: 42)) == 42
    finally:
        db.close()


def test_signing_while_lock_held_elsewhere_is_409_not_500(client, admin, base_data, monkeypatch):
    """另一条连接占着合同写入锁（长时间的出账 / 导入）：等锁超时返回 409 lease_write_busy，不挂死、不 500。"""
    monkeypatch.setattr(lease_write_lock, "LOCK_TIMEOUT_SECONDS", 1)
    name = f"rental:{engine.url.database}:lease_write"[:64]
    with engine.connect() as holder:
        assert holder.execute(text("SELECT GET_LOCK(:n, 0)"), {"n": name}).scalar() == 1
        try:
            r = client.post("/api/v1/leases", headers=admin, json=_lease_payload(
                base_data["room1"], base_data["tenant_id"], "2047-01-01", "2047-12-31"))
        finally:
            holder.execute(text("SELECT RELEASE_LOCK(:n)"), {"n": name})
    assert r.status_code == 409 and r.json()["error"] == "lease_write_busy", r.text
    # 锁释放后照常签约
    _sign(client, admin, base_data["room1"], base_data["tenant_id"], "2047-01-01", "2047-12-31")


def test_anonymous_request_does_not_advance_lease_state(client, admin, base_data):
    """B-08：未登录请求先拿 401，不触发每日状态推进写库。"""
    with SessionLocal() as db:
        db.query(SysState).filter(SysState.key == "last_lease_sync").delete()
        db.commit()
    assert client.get(f"{API}/rooms").status_code == 401
    with SessionLocal() as db:
        assert db.get(SysState, "last_lease_sync") is None


def test_lease_starting_today_near_expiry_is_expiring_same_day(client, admin, base_data):
    """A-11：今天起租、又在提醒窗口内到期的待生效合同，推进当天就进「即将到期」。"""
    lease = _sign_p3(client, admin, base_data, start=TODAY + timedelta(days=1), end=TODAY + timedelta(days=10))
    with SessionLocal() as db:
        from app.services.lease_lifecycle import advance_lease_status

        advance_lease_status(db, TODAY + timedelta(days=1), expiring_days=30)
    assert client.get(f"{API}/leases/{lease['id']}", headers=admin).json()["data"]["status"] == "expiring"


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


def test_renewed_lease_not_counted_expiring(client, admin, base_data):
    lease = _lease(client, admin, base_data["room1"], base_data["tenant_id"],
                   TODAY - timedelta(days=20), TODAY + timedelta(days=10))
    before = client.get(f"{API}/dashboard/stats", headers=admin).json()["data"]
    assert before["kpi"]["expiring_30"] == 1
    r = client.post(f"{API}/leases/{lease['id']}/renew", headers=admin,
                    json={"end_date": (TODAY + timedelta(days=375)).isoformat()})
    assert r.status_code == 200, r.text
    dash = client.get(f"{API}/dashboard/stats", headers=admin).json()["data"]
    assert dash["kpi"]["expiring_30"] == 0
    assert lease["id"] not in [l["id"] for l in dash["expiring_leases"]]
    # 合同列表的「30 天内到期」与工作台同一口径：已续约的也不在里面
    listed = client.get(f"{API}/leases", headers=admin, params={"expiring_within": 30}).json()["data"]
    assert lease["id"] not in [l["id"] for l in listed["items"]]
    assert listed["total"] == dash["kpi"]["expiring_30"]


@pytest.mark.usefixtures("frozen_day_0929")
def test_expiring_within_bounded(client, admin, base_data):
    assert client.get(f"{API}/leases", headers=admin, params={"expiring_within": 5000000}).status_code == 422
    assert client.get(f"{API}/leases", headers=admin, params={"expiring_within": 30}).status_code == 200
