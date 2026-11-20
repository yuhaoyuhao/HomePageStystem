"""锁序自检（services/locks.py）：房间 → 租客 → 合同 → 账单，倒退即报错；事务结束清零。"""
import pathlib
import re
from datetime import timedelta

import pytest

from app.core.database import SessionLocal
from app.services import lease_write_lock, locks
from conftest import FROZEN_TODAY
from lease_helpers import _sign, _tenant


def test_lock_order_regression_raises(client, admin, base_data):
    db = SessionLocal()
    try:
        locks.lock_room(db, base_data["room1"])
        locks.note(db, locks.BILL)
        with pytest.raises(locks.LockOrderError):
            locks.lock_room(db, base_data["room2"])  # 没持有过的房间：真的倒退
    finally:
        db.rollback()
        db.close()


def test_relocking_held_room_does_not_open_new_rooms(client, admin, base_data):
    """重锁已持有的房间不产生新的等待，但不能借此把层级降回房间、再去锁别的房间。"""
    db = SessionLocal()
    try:
        locks.lock_room(db, base_data["room1"])
        locks.note(db, locks.BILL)
        locks.lock_room(db, base_data["room1"])
        with pytest.raises(locks.LockOrderError):
            locks.lock_room(db, base_data["room2"])
    finally:
        db.rollback()
        db.close()


def test_savepoint_does_not_reset_level(client, admin, base_data):
    """回滚到 savepoint 不释放行锁：外层已锁账单，savepoint 里锁新房间仍是倒退。"""
    db = SessionLocal()
    try:
        locks.note(db, locks.BILL)
        with pytest.raises(locks.LockOrderError):
            with db.begin_nested():
                locks.lock_room(db, base_data["room1"])
    finally:
        db.rollback()
        db.close()


def test_lease_of_held_room_after_bill_is_allowed(client, admin, base_data):
    """抄表联动的下一段：房间锁下，同房另一份合同的 合同 → 账单 不算倒退；别的房的合同仍算。"""
    today = FROZEN_TODAY
    lease1 = _sign(client, admin, base_data["room1"], base_data["tenant_id"], today, today + timedelta(days=60))
    lease2 = _sign(client, admin, base_data["room2"], _tenant(client, admin, "李四"), today, today + timedelta(days=60))
    db = SessionLocal()
    try:
        locks.lock_room(db, base_data["room1"])
        locks.note(db, locks.BILL)
        locks.lock_lease(db, lease1["id"])
        with pytest.raises(locks.LockOrderError):
            locks.lock_lease(db, lease2["id"])
    finally:
        db.rollback()
        db.close()


def test_new_round_requires_lease_write_lock(client, admin, base_data):
    db = SessionLocal()
    try:
        with pytest.raises(locks.LockOrderError):
            locks.new_round(db)
        with lease_write_lock.lease_write_lock(db):
            locks.lock_room(db, base_data["room1"])
            locks.note(db, locks.BILL)
            locks.new_round(db)
            locks.lock_room(db, base_data["room2"])
    finally:
        db.rollback()
        db.close()


def test_lock_order_resets_after_transaction(client, admin, base_data):
    db = SessionLocal()
    try:
        locks.note(db, locks.BILL)
        db.rollback()
        # 新事务从头开始：先锁房间是合法的
        assert locks.lock_room(db, base_data["room1"]) is not None
        locks.note(db, locks.LEASE)
        locks.note(db, locks.LEASE)  # 同层重复取锁合法
    finally:
        db.rollback()
        db.close()


# 不属于 房间 / 租客 / 合同 / 账单 四层、与锁序无关的行锁：文件 → 被锁的模型与理由
RAW_LOCK_ALLOWED = {
    "app/api/v1/auth.py": "SysUser：登录失败计数的行锁，不与账务行一起锁",
    "app/api/v1/repairs.py": "RepairOrder：报修工单状态流转，先锁工单再进维修费账单（repair_billing 经 locks 取账单锁）",
    "app/services/payment_service.py": "PaymentRecord：账单锁内复查幂等键的当前读",
    "app/services/meter_chain.py": "MeterReading：签约临界区内读最新读数（房间锁已持有）",
}


def test_row_locks_go_through_locks_module():
    """房间 / 租客 / 合同 / 账单的行锁只经 services/locks.py 取（锁序自检才看得到）。"""
    app_dir = pathlib.Path(__file__).resolve().parent.parent / "app"
    found = set()
    for path in app_dir.rglob("*.py"):
        rel = path.relative_to(app_dir.parent).as_posix()
        if rel == "app/services/locks.py":
            continue
        if re.search(r"\.with_for_update\(", path.read_text(encoding="utf-8")):
            found.add(rel)
    assert found == set(RAW_LOCK_ALLOWED), (
        f"未登记的裸行锁：{sorted(found - set(RAW_LOCK_ALLOWED))}；"
        f"登记了但已没有：{sorted(set(RAW_LOCK_ALLOWED) - found)}"
    )
