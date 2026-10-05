"""迁移建的表要继承库的默认排序规则。

真实库建成 utf8mb4_unicode_ci；旧版 0011 建 water_charge 时只写了 charset，MySQL 取了
utf8mb4_0900_ai_ci，工作台自检里 `water_charge.billing_month = bill.period` 报 1267。
测试库默认就是 0900_ai_ci，用 create_all 建表时所有表一致，这类问题永远测不出来——
所以这里专门建一个 unicode_ci 的库、从头跑迁移来验。
"""
import os
import subprocess
import sys
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

BACKEND = Path(__file__).resolve().parents[1]


def _alembic(url: str, *args: str) -> None:
    env = dict(os.environ, DATABASE_URL=url)
    r = subprocess.run([sys.executable, "-m", "alembic", *args], cwd=str(BACKEND), env=env,
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]


def test_migrated_tables_follow_schema_collation_and_0012_repairs_old_0011():
    base = make_url(os.environ["DATABASE_URL"])
    name = f"{base.database}_collation"
    assert "test" in name
    root = create_engine(base._replace(database=None), isolation_level="AUTOCOMMIT")
    url = base._replace(database=name).render_as_string(hide_password=False)
    with root.connect() as c:
        c.execute(text(f"DROP DATABASE IF EXISTS `{name}`"))
        c.execute(text(f"CREATE DATABASE `{name}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"))
    try:
        _alembic(url, "upgrade", "head")
        eng = create_engine(url)

        def collations() -> dict[str, str]:
            with eng.connect() as c:
                rows = c.execute(text(
                    "SELECT TABLE_NAME, TABLE_COLLATION FROM information_schema.TABLES "
                    "WHERE TABLE_SCHEMA = DATABASE() AND TABLE_TYPE = 'BASE TABLE'"
                )).all()
            return {t: col for t, col in rows}

        assert set(collations().values()) == {"utf8mb4_unicode_ci"}, collations()

        # 模拟「跑过旧版 0011」的库：water_charge 被建成 0900_ai_ci，再从 0011 升级一次
        with eng.begin() as c:
            c.execute(text("ALTER TABLE water_charge CONVERT TO CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci"))
        _alembic(url, "downgrade", "0011")
        _alembic(url, "upgrade", "head")
        assert collations()["water_charge"] == "utf8mb4_unicode_ci"

        # 工作台自检那条跨表比较不再报 1267
        with eng.connect() as c:
            c.execute(text(
                "SELECT COUNT(*) FROM water_charge w JOIN bill b ON b.period = w.billing_month"
            )).scalar()
        eng.dispose()
    finally:
        with root.connect() as c:
            c.execute(text(f"DROP DATABASE IF EXISTS `{name}`"))
        root.dispose()
