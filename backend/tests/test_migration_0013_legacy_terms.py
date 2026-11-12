"""迁移 0013 的安全阀：库里有非月付 / 带固定费用的合同时拒绝升级，干净库照常通过。
0020 删这两列前按同一口径再查一次，也在这里测。

测试库的结构由 create_all 建，不走迁移；这里和 test_migration_collation 一样另建一个库、
从头跑迁移。先升级到 0012，插入历史合同，再升级到 0013 验证行为。
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

BACKEND = Path(__file__).resolve().parents[1]


def _alembic(url: str, *args: str):
    env = dict(os.environ, DATABASE_URL=url)
    return subprocess.run([sys.executable, "-m", "alembic", *args], cwd=str(BACKEND), env=env,
                          capture_output=True, text=True)


@pytest.fixture()
def migrated_0012():
    base = make_url(os.environ["DATABASE_URL"])
    name = f"{base.database}_m0013"
    assert "test" in name
    root = create_engine(base._replace(database=None), isolation_level="AUTOCOMMIT")
    url = base._replace(database=name).render_as_string(hide_password=False)
    with root.connect() as c:
        c.execute(text(f"DROP DATABASE IF EXISTS `{name}`"))
        c.execute(text(f"CREATE DATABASE `{name}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"))
    r = _alembic(url, "upgrade", "0012")
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]
    eng = create_engine(url)
    try:
        yield url, eng
    finally:
        eng.dispose()
        with root.connect() as c:
            c.execute(text(f"DROP DATABASE IF EXISTS `{name}`"))
        root.dispose()


def _insert_lease(eng, lease_no: str, cycle: str, fixed_fees: str | None):
    """只填 NOT NULL 列；外键检查在本连接上关掉（不需要房间 / 租客）。"""
    with eng.begin() as c:
        c.execute(text("SET FOREIGN_KEY_CHECKS = 0"))
        c.execute(
            text(
                "INSERT INTO lease (lease_no, room_id, tenant_id, start_date, end_date, rent_price, deposit, "
                "payment_cycle, payment_day, fixed_fees, status) "
                "VALUES (:no, 1, 1, '2026-01-01', '2026-12-31', 1000, 0, :cycle, 1, :fees, 'active')"
            ),
            {"no": lease_no, "cycle": cycle, "fees": fixed_fees},
        )
        c.execute(text("SET FOREIGN_KEY_CHECKS = 1"))


def test_clean_database_upgrades(migrated_0012):
    url, eng = migrated_0012
    # 只有月付、固定费用为 NULL / 空数组 / JSON null 的合同：不算存量
    _insert_lease(eng, "HT-OK-1", "monthly", None)
    _insert_lease(eng, "HT-OK-2", "monthly", "[]")
    _insert_lease(eng, "HT-OK-3", "monthly", "null")
    r = _alembic(url, "upgrade", "head")
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]
    r = _alembic(url, "check")
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]


def test_non_monthly_lease_blocks_upgrade_and_lists_lease_no(migrated_0012):
    url, eng = migrated_0012
    _insert_lease(eng, "HT-OK-1", "monthly", None)
    _insert_lease(eng, "HT-QUARTER", "quarterly", None)
    r = _alembic(url, "upgrade", "head")
    assert r.returncode != 0
    out = r.stdout + r.stderr
    assert "[0013]" in out and "HT-QUARTER" in out and "HT-OK-1" not in out
    # 迁移失败：版本号停在 0012，数据未动
    with eng.connect() as c:
        assert c.execute(text("SELECT version_num FROM alembic_version")).scalar() == "0012"
        assert c.execute(text("SELECT payment_cycle FROM lease WHERE lease_no='HT-QUARTER'")).scalar() == "quarterly"


def test_monthly_lease_with_fixed_fees_blocks_upgrade(migrated_0012):
    url, eng = migrated_0012
    _insert_lease(eng, "HT-NET", "monthly", '[{"name": "网费", "amount": 50}]')
    r = _alembic(url, "upgrade", "head")
    assert r.returncode != 0
    out = r.stdout + r.stderr
    assert "HT-NET" in out and "固定费用" in out
    # 处理办法：把它改成无固定费用后，再升级通过
    with eng.begin() as c:
        c.execute(text("UPDATE lease SET fixed_fees = JSON_ARRAY() WHERE lease_no = 'HT-NET'"))
    r = _alembic(url, "upgrade", "head")
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]


def test_0020_refuses_to_drop_columns_holding_legacy_terms(migrated_0012):
    """0013 之后若有人直接写库留下季付合同，0020 删列前再查一次，拒绝而不是丢掉条款。"""
    url, eng = migrated_0012
    r = _alembic(url, "upgrade", "0019")
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]
    _insert_lease(eng, "HT-LATE-Q", "quarterly", None)
    r = _alembic(url, "upgrade", "head")
    assert r.returncode != 0
    assert "[0020]" in r.stdout + r.stderr
    with eng.connect() as c:
        assert c.execute(text("SELECT version_num FROM alembic_version")).scalar() == "0019"
        assert c.execute(text("SELECT payment_cycle FROM lease WHERE lease_no='HT-LATE-Q'")).scalar() == "quarterly"
