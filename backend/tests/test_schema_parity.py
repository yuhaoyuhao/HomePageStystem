"""测试库（create_all）与生产库（alembic 迁移）的表结构必须一致（B-15）。

用例每次都用 create_all 建表（conftest 走 lifespan），从不跑迁移。ADR-0001 要求「测试跑生产
同款」，但以前只做到了同款引擎：迁移库有 21 列带库层默认值、一个外键名不同，create_all 库都没有。
依赖库层默认值的原生 SQL、迁移里的数据修复，测试测不到。`alembic check` 不比较 server_default，
发现不了这类差异，所以这里建两个临时库逐列比对。
"""
import os
import subprocess
import sys
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from app.core.database import Base

BACKEND = Path(__file__).resolve().parents[1]

SNAPSHOT_SQL = {
    "columns": "SELECT TABLE_NAME, COLUMN_NAME, COLUMN_TYPE, IS_NULLABLE, COLUMN_DEFAULT FROM information_schema.COLUMNS "
               "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME <> 'alembic_version'",
    "foreign_keys": "SELECT TABLE_NAME, CONSTRAINT_NAME FROM information_schema.TABLE_CONSTRAINTS "
                    "WHERE TABLE_SCHEMA = DATABASE() AND CONSTRAINT_TYPE = 'FOREIGN KEY'",
    "checks": "SELECT CONSTRAINT_NAME, CHECK_CLAUSE FROM information_schema.CHECK_CONSTRAINTS WHERE CONSTRAINT_SCHEMA = DATABASE()",
    "indexes": "SELECT DISTINCT TABLE_NAME, INDEX_NAME, NON_UNIQUE FROM information_schema.STATISTICS "
               "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME <> 'alembic_version'",
}


def _snapshot(url: str) -> dict[str, set]:
    engine = create_engine(url)
    try:
        with engine.connect() as c:
            return {name: {tuple(row) for row in c.execute(text(sql)).all()} for name, sql in SNAPSHOT_SQL.items()}
    finally:
        engine.dispose()


def test_create_all_schema_matches_migrations():
    base = make_url(os.environ["DATABASE_URL"])
    names = {"migrated": f"{base.database}_parity_mig", "create_all": f"{base.database}_parity_all"}
    assert all("test" in n for n in names.values())
    root = create_engine(base._replace(database=None), isolation_level="AUTOCOMMIT")
    urls = {k: base._replace(database=n).render_as_string(hide_password=False) for k, n in names.items()}
    try:
        for n in names.values():
            with root.connect() as c:
                c.execute(text(f"DROP DATABASE IF EXISTS `{n}`"))
                c.execute(text(f"CREATE DATABASE `{n}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"))
        r = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=str(BACKEND),
                           env=dict(os.environ, DATABASE_URL=urls["migrated"]), capture_output=True, text=True)
        assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]
        engine = create_engine(urls["create_all"])
        Base.metadata.create_all(engine)
        engine.dispose()

        migrated, created = _snapshot(urls["migrated"]), _snapshot(urls["create_all"])
        for part in SNAPSHOT_SQL:
            assert migrated[part] == created[part], (
                part,
                "只在迁移库：", sorted(migrated[part] - created[part]),
                "只在 create_all：", sorted(created[part] - migrated[part]),
            )
    finally:
        for n in names.values():
            with root.connect() as c:
                c.execute(text(f"DROP DATABASE IF EXISTS `{n}`"))
        root.dispose()
