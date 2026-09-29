"""不变量自检：正常数据全绿、人为破坏能查出、告警一天一条、工作台红条数据、CHECK 约束生效。"""
import re

import pytest
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.database import engine

CHECK_KEYS = {"bill_due", "received_sum", "amount_bounds", "room_status", "deposit_refund", 'meter_without_bill', 'terminated_unpaid'}


def test_invariants_green_on_clean_data(client, admin, base_data):
    r = client.get("/api/v1/system/invariants", headers=admin)
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["ok"] is True
    assert {c["key"] for c in data["checks"]} == CHECK_KEYS
    assert all(c["violations"] == 0 for c in data["checks"])
    # 干净数据也带 checked_at，方便对日志排查「什么时候看的」
    assert data["checked_at"]


def test_invariants_requires_auth(client):
    assert client.get("/api/v1/system/invariants").status_code == 401


def test_invariants_detects_broken_status_and_alerts_once(client, admin, base_data):
    # 绕过接口直连改库：房间改成「在租」但没有任何合同 → 房态派生不变量被破坏
    with engine.begin() as conn:
        conn.execute(text("UPDATE room SET status = 'rented' WHERE id = :id"), {"id": base_data["room1"]})

    data = client.get("/api/v1/system/invariants", headers=admin).json()["data"]
    assert data["ok"] is False
    broken = {c["key"]: c for c in data["checks"] if not c["ok"]}
    assert "room_status" in broken
    assert broken["room_status"]["violations"] >= 1
    assert broken["room_status"]["samples"], "给出可读样本，人才知道去修哪间房"

    # 告警一天只写一条：再刷一次端点，操作日志里「系统自检」仍只有一条
    client.get("/api/v1/system/invariants", headers=admin)
    logs = client.get("/api/v1/logs", headers=admin, params={"module": "系统自检"}).json()["data"]["items"]
    assert len(logs) == 1
    assert logs[0]["action"] == "发现数据不一致"

    # 工作台拿到红条数据（轻量版：只要结论，不带样本）
    stats = client.get("/api/v1/dashboard/stats", headers=admin).json()["data"]
    assert stats["integrity"]["ok"] is False
    assert "房态与合同派生一致" in stats["integrity"]["broken"]


def test_invariants_integrity_ok_on_clean_dashboard(client, admin, base_data):
    stats = client.get("/api/v1/dashboard/stats", headers=admin).json()["data"]
    assert stats["integrity"] == {"ok": True, "broken": []}


def _supports_check_constraint() -> bool:
    with engine.connect() as conn:
        version = conn.exec_driver_sql("SELECT VERSION()").scalar() or ""
    nums = tuple(int(x) for x in re.findall(r"\d+", version)[:3])
    if "mariadb" in version.lower():
        return nums >= (10, 2)
    return nums >= (8, 0, 16)


def test_check_constraint_blocks_negative_amount(client, admin, base_data):
    """schema CHECK（迁移 0006）：绕过应用层直连写负数金额，数据库必须拒绝。"""
    if not _supports_check_constraint():
        pytest.skip("数据库版本不支持 CHECK 约束（需 MySQL 8.0.16+）")

    with engine.connect() as conn:
        # MySQL 的 CHECK 违规走 pymysql OperationalError(3819)，不是 IntegrityError；
        # 断言错误信息里带约束名，确保拒的是 CHECK 而不是外键/唯一约束
        with pytest.raises(SQLAlchemyError) as exc:
            conn.execute(
                text("INSERT INTO room (courtyard_id, room_no, rent_price, status) VALUES (:c, 'NEG', -1, 'rented')"),
                {"c": base_data["courtyard_id"]},
            )
        assert "ck_room_rent_nonneg" in str(exc.value)
        # 合法数据不受影响
        conn.execute(
            text("INSERT INTO room (courtyard_id, room_no, rent_price, status) VALUES (:c, 'CKOK', 100, 'vacant')"),
            {"c": base_data["courtyard_id"]},
        )
        conn.commit()
