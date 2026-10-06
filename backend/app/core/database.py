from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from .config import settings

engine = create_engine(
    settings.DATABASE_URL,
    # READ COMMITTED：加锁读（FOR UPDATE）拿到账单行锁后，后面的普通读要能看见别的请求刚提交的数据。
    # 默认 REPEATABLE READ 下事务在第一次读时就固定了快照，抄表页并发提交电费与水费时，水费请求
    # 等到锁后仍按旧快照重算水电，把刚同步进账单的电费覆盖成 0（丢失更新）。
    isolation_level="READ COMMITTED",
    pool_pre_ping=True,   # 连接被 MySQL 掐掉后自动重连，不把死连接交给业务
    pool_recycle=3600,    # 比 MySQL 默认的 wait_timeout(8h) 短得多，主动回收
    pool_size=settings.DB_POOL_SIZE,
    max_overflow=settings.DB_MAX_OVERFLOW,
)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
