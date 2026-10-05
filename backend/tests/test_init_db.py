"""首启初始化：建表锁（P1#4）与幂等重入。"""
from sqlalchemy import text

from app.core.database import engine
from app.core.init_db import init_db


def test_init_db_runs_idempotent_and_releases_lock():
    """init_db 在已建表的库上幂等跑通，命名锁用完即释放。

    锁必须建在持锁连接上（create_all(bind=conn)）：bind=engine 会从池里另取连接跑
    DDL，命名锁是连接级的、罩不住建表，并发首启照撞 1684。这里断言锁已释放——
    若留着不放，下次首启的 GET_LOCK 要干等 60 秒超时。
    """
    init_db()
    with engine.connect() as conn:
        assert conn.execute(text("SELECT IS_USED_LOCK('rental_init_db')")).scalar() is None
