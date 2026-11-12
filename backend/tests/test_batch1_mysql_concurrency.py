from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from threading import Barrier, Event
from unittest.mock import MagicMock

import pytest

from app.api.v1 import auth, bills, imports, repairs, system
from app.core.database import SessionLocal
from app.core.errors import AppError, LAST_ADMIN, REPAIR_HAS_BILL, REPAIR_NOT_FOUND, ROOM_NOT_FOUND, ROOM_NOT_RENTABLE, TENANT_BLACKLISTED, TENANT_NOT_FOUND, TOKEN_EXPIRED
from app.domain.clock import FrozenClock
from app.models.models import Bill, Lease, RepairOrder, Room, SysSequence, SysState, SysUser, Tenant
from app.schemas.schemas import RepairUpdateIn, ResetPasswordIn, UserUpdateIn
from app.services import lease_creation, lease_lifecycle
from test_imports import _room_rows, _single_lease_row, _tenant_rows, _upload, _xlsx
from tests.lease_helpers import _sign


def test_sync_failure_rolls_back_marker_and_business_changes(client, admin, base_data, monkeypatch):
    with SessionLocal() as session:
        marker = session.get(SysState, lease_lifecycle.SYNC_KEY)
        marker.value = "2026-09-28"
        session.commit()

    def fail_after_write(session, today, days):
        session.get(Room, base_data["room1"]).status = "disabled"
        session.flush()
        raise RuntimeError("interrupted advance")

    original = lease_lifecycle._advance
    monkeypatch.setattr(lease_lifecycle, "_advance", fail_after_write)
    with SessionLocal() as session:
        with pytest.raises(RuntimeError, match="interrupted advance"):
            lease_lifecycle.sync_lease_status(session, FrozenClock(date(2026, 9, 29)))
    with SessionLocal() as session:
        assert session.get(SysState, lease_lifecycle.SYNC_KEY).value == "2026-09-28"
        assert session.get(Room, base_data["room1"]).status == "vacant"
    monkeypatch.setattr(lease_lifecycle, "_advance", original)
    with SessionLocal() as session:
        lease_lifecycle.sync_lease_status(session, FrozenClock(date(2026, 9, 29)))
    with SessionLocal() as session:
        assert session.get(SysState, lease_lifecycle.SYNC_KEY).value == "2026-09-29"


def test_concurrent_daily_sync_advances_only_once(client, monkeypatch):
    with SessionLocal() as session:
        session.merge(SysState(key=lease_lifecycle.SYNC_KEY, value="2026-09-28"))
        session.commit()
    start = Barrier(2)
    calls = []
    original = lease_lifecycle._advance

    def count_advance(*args):
        calls.append(1)
        return original(*args)

    monkeypatch.setattr(lease_lifecycle, "_advance", count_advance)

    def sync():
        with SessionLocal() as session:
            start.wait(timeout=5)
            lease_lifecycle.sync_lease_status(session, FrozenClock(date(2026, 9, 29)))

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(sync), executor.submit(sync)]
        for future in futures:
            future.result(timeout=15)
    assert calls == [1]
    with SessionLocal() as session:
        assert session.get(SysState, lease_lifecycle.SYNC_KEY).value == "2026-09-29"


@pytest.mark.parametrize("kind,expected", [("room", ROOM_NOT_RENTABLE), ("tenant", TENANT_BLACKLISTED), ("delete_room", ROOM_NOT_FOUND), ("delete_tenant", TENANT_NOT_FOUND)])
def test_signing_rechecks_after_concurrent_status_change(client, admin, base_data, kind, expected):
    ready = Event()
    finished = Event()

    def sign():
        with SessionLocal() as session:
            room = session.get(Room, base_data["room1"])
            tenant = session.get(Tenant, base_data["tenant_id"])
            ready.set()
            try:
                lease_creation.create_lease(
                    session, room=room, tenant=tenant, start_date=date(2026, 10, 1),
                    end_date=date(2027, 9, 30), rent_price=Decimal("1000"),
                )
                return "signed"
            except AppError as exc:
                return exc.error
            finally:
                session.rollback()
                finished.set()

    with SessionLocal() as holder, ThreadPoolExecutor(max_workers=1) as executor:
        if kind == "room":
            holder.get(Room, base_data["room1"]).status = "disabled"
        elif kind == "tenant":
            holder.get(Tenant, base_data["tenant_id"]).is_blacklist = True
        elif kind == "delete_room":
            holder.delete(holder.get(Room, base_data["room1"]))
        else:
            holder.delete(holder.get(Tenant, base_data["tenant_id"]))
        holder.flush()
        result = executor.submit(sign)
        try:
            assert ready.wait(5)
            assert not finished.wait(0.2)
            holder.commit()
        finally:
            holder.rollback()
        assert result.result(timeout=10) == expected
    with SessionLocal() as session:
        assert session.query(Lease).filter(Lease.room_id == base_data["room1"]).count() == 0


@pytest.mark.parametrize("change", ["disable", "demote"])
def test_concurrent_admin_changes_leave_one_enabled(client, monkeypatch, change):
    monkeypatch.setattr(system, "client_ip", lambda request: "127.0.0.1")
    with SessionLocal() as session:
        first = session.query(SysUser).filter(SysUser.username == "admin").one()
        second = SysUser(username="second_admin", password_hash="unused", real_name="Second", role="admin", status=1)
        session.add(second)
        session.commit()
        ids = (first.id, second.id)
    start = Barrier(2)

    def disable(actor_id, target_id):
        with SessionLocal() as session:
            actor = session.get(SysUser, actor_id)
            start.wait(timeout=5)
            try:
                body = UserUpdateIn(status=0) if change == "disable" else UserUpdateIn(role="staff")
                system.update_user(target_id, body, MagicMock(), session, actor)
                return "ok"
            except AppError as exc:
                session.rollback()
                return exc.error

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(disable, ids[0], ids[1]), executor.submit(disable, ids[1], ids[0])]
        outcomes = [future.result(timeout=15) for future in futures]
    assert sorted(outcomes) == sorted(["ok", LAST_ADMIN])
    with SessionLocal() as session:
        assert session.query(SysUser).filter(SysUser.role == "admin", SysUser.status == 1).count() == 1


def test_concurrent_logouts_reject_revoked_session(client, monkeypatch):
    monkeypatch.setattr(auth, "client_ip", lambda request: "127.0.0.1")
    with SessionLocal() as session:
        user = session.query(SysUser).filter(SysUser.username == "admin").one()
        user_id, initial_version = user.id, user.token_version
    start = Barrier(2)

    def logout():
        with SessionLocal() as session:
            user = session.get(SysUser, user_id)
            start.wait(timeout=5)
            try:
                auth.logout(MagicMock(), user, session)
                return "ok"
            except AppError as exc:
                session.rollback()
                return exc.error

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(logout), executor.submit(logout)]
        outcomes = [future.result(timeout=15) for future in futures]
    assert sorted(outcomes) == sorted(["ok", TOKEN_EXPIRED])
    with SessionLocal() as session:
        assert session.get(SysUser, user_id).token_version == initial_version + 1


def test_concurrent_password_resets_do_not_lose_versions(client, monkeypatch):
    monkeypatch.setattr(system, "client_ip", lambda request: "127.0.0.1")
    with SessionLocal() as session:
        admin = session.query(SysUser).filter(SysUser.username == "admin").one()
        staff = SysUser(username="reset_target", password_hash="unused", real_name="Staff", role="staff", status=1)
        session.add(staff)
        session.commit()
        admin_id, staff_id, initial_version = admin.id, staff.id, staff.token_version
    start = Barrier(2)

    def reset(password):
        with SessionLocal() as session:
            actor = session.get(SysUser, admin_id)
            start.wait(timeout=5)
            system.reset_password(staff_id, ResetPasswordIn(new_password=password), MagicMock(), session, actor)

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(reset, "Reset#Pass2026a"), executor.submit(reset, "Reset#Pass2026b")]
        for future in futures:
            future.result(timeout=15)
    with SessionLocal() as session:
        assert session.get(SysUser, staff_id).token_version == initial_version + 2


@pytest.mark.parametrize("kind", ["generate", "import_rooms", "import_tenants", "import_leases", "create_repair"])
def test_audit_failure_rolls_back_business_data(client, admin, base_data, monkeypatch, kind):
    audit_calls = []

    def fail_audit(*args, **kwargs):
        audit_calls.append(True)
        raise RuntimeError("audit unavailable")

    if kind == "generate":
        lease = _sign(client, admin, base_data["room1"], base_data["tenant_id"], "2026-10-01", "2027-08-31")
        with SessionLocal() as session:
            session.get(Lease, lease["id"]).start_date = date(2026, 9, 29)
            session.get(SysState, lease_lifecycle.SYNC_KEY).value = "2026-09-28"
            session.commit()
        monkeypatch.setattr(bills, "log_op", fail_audit)
        response = client.post("/api/v1/bills/generate", headers=admin, json={"period": "2026-09"})
        with SessionLocal() as session:
            assert session.query(Bill).filter(Bill.lease_id == lease["id"], Bill.type == "rent").count() == 0
            assert session.get(Lease, lease["id"]).status == "pending"
            assert session.get(Room, base_data["room1"]).status == "booked"
            assert session.get(SysState, lease_lifecycle.SYNC_KEY).value == "2026-09-28"
    elif kind == "import_rooms":
        monkeypatch.setattr(imports, "log_op", fail_audit)
        rows = _room_rows("测试小院", [["测试小院", "909", "1000", "20", "4.5", "1.2", "", ""]])
        response = _upload(client, admin, "rooms", _xlsx({"房源": rows}), dry_run=False)
        with SessionLocal() as session:
            assert session.query(Room).filter(Room.room_no == "909").count() == 0
    elif kind == "import_tenants":
        monkeypatch.setattr(imports, "log_op", fail_audit)
        rows = _tenant_rows([["audit tenant", "13900009876", "", "", "", "", "", ""]])
        response = _upload(client, admin, "tenants", _xlsx({"租客": rows}), dry_run=False)
        with SessionLocal() as session:
            assert session.query(Tenant).filter(Tenant.phone == "13900009876").count() == 0
    elif kind == "import_leases":
        with SessionLocal() as session:
            initial_room_status = session.get(Room, base_data["room1"]).status
            initial_bill_count = session.query(Bill).filter(Bill.room_id == base_data["room1"]).count()
            initial_sequences = dict(session.query(SysSequence.key, SysSequence.last_no).all())
        monkeypatch.setattr(imports, "log_op", fail_audit)
        response = _upload(client, admin, "leases", _xlsx({"合同": _single_lease_row()}), dry_run=False)
        with SessionLocal() as session:
            assert session.query(Lease).filter(Lease.room_id == base_data["room1"]).count() == 0
            assert session.get(Room, base_data["room1"]).status == initial_room_status
            assert session.query(Bill).filter(Bill.room_id == base_data["room1"]).count() == initial_bill_count
            assert dict(session.query(SysSequence.key, SysSequence.last_no).all()) == initial_sequences
    else:
        monkeypatch.setattr(repairs, "log_op", fail_audit)
        response = client.post("/api/v1/repairs", headers=admin, json={"room_id": base_data["room1"], "title": "audit test"})
        with SessionLocal() as session:
            assert session.query(RepairOrder).filter(RepairOrder.title == "audit test").count() == 0

    assert response.status_code == 500
    assert audit_calls == [True]


def test_generate_preserves_room_status_advanced_in_same_transaction(client, admin, base_data):
    lease = _sign(client, admin, base_data["room1"], base_data["tenant_id"], "2026-10-01", "2027-08-31")
    with SessionLocal() as session:
        session.get(Lease, lease["id"]).start_date = date(2026, 9, 29)
        session.get(SysState, lease_lifecycle.SYNC_KEY).value = "2026-09-28"
        session.commit()
    response = client.post("/api/v1/bills/generate", headers=admin, json={"period": "2026-09"})
    assert response.status_code == 200
    with SessionLocal() as session:
        assert session.get(Lease, lease["id"]).status == "active"
        assert session.get(Room, base_data["room1"]).status == "rented"
        assert session.get(SysState, lease_lifecycle.SYNC_KEY).value == "2026-09-29"


@pytest.mark.parametrize("first", ["update", "delete"])
def test_repair_completion_and_deletion_serialize(client, admin, base_data, monkeypatch, first):
    lease = _sign(client, admin, base_data["room1"], base_data["tenant_id"], "2026-09-01", "2027-08-31")
    response = client.post("/api/v1/repairs", headers=admin, json={"room_id": base_data["room1"], "title": "race"})
    assert response.status_code == 200
    order_id = response.json()["data"]["id"]
    with SessionLocal() as session:
        actor_id = session.query(SysUser.id).filter(SysUser.username == "admin").scalar()
    entered = Event()
    release = Event()
    second_started = Event()
    original_sync = repairs.repair_billing.sync_bill
    original_log = repairs.log_op
    monkeypatch.setattr(repairs, "client_ip", lambda request: "127.0.0.1")

    def pause_sync(*args, **kwargs):
        if first == "update":
            entered.set()
            assert release.wait(10)
        return original_sync(*args, **kwargs)

    def pause_log(session, user_id, module, action, *args, **kwargs):
        if first == "delete" and action == "删除":
            entered.set()
            assert release.wait(10)
        return original_log(session, user_id, module, action, *args, **kwargs)

    monkeypatch.setattr(repairs.repair_billing, "sync_bill", pause_sync)
    monkeypatch.setattr(repairs, "log_op", pause_log)

    def execute(kind):
        with SessionLocal() as session:
            actor = session.get(SysUser, actor_id)
            if kind != first:
                second_started.set()
            try:
                if kind == "update":
                    repairs._update_repair(
                        order_id, RepairUpdateIn(status="done", cost=Decimal("100"), cost_bearer="tenant"),
                        MagicMock(), session, actor,
                    )
                else:
                    repairs.delete_repair(order_id, MagicMock(), session, actor)
                return "ok"
            except AppError as exc:
                session.rollback()
                return exc.error

    second = "delete" if first == "update" else "update"
    with ThreadPoolExecutor(max_workers=2) as executor:
        first_result = executor.submit(execute, first)
        try:
            assert entered.wait(5)
            second_result = executor.submit(execute, second)
            assert second_started.wait(5)
            assert not second_result.done()
        finally:
            release.set()
        assert first_result.result(timeout=15) == "ok"
        assert second_result.result(timeout=15) == (REPAIR_HAS_BILL if first == "update" else REPAIR_NOT_FOUND)
    with SessionLocal() as session:
        order = session.get(RepairOrder, order_id)
        if first == "update":
            assert order is not None and session.get(Bill, order.bill_id) is not None
        else:
            assert order is None
            assert session.query(Bill).filter(Bill.lease_id == lease["id"], Bill.type == "compensation").count() == 0
