"""单据编号生成：前缀 + 日期 + 当日序号，如 HT20260830001。

并发安全（MySQL 序列惯用法）：
    INSERT ... ON DUPLICATE KEY UPDATE last_no = LAST_INSERT_ID(last_no + 1)
    SELECT LAST_INSERT_ID()

LAST_INSERT_ID(expr) 把表达式写入连接级变量，随后的读取不需要任何行锁——
不存在「先 SELECT 再 UPDATE」的锁等待，也没有「当日首号两个事务同时 INSERT
互撞 gap lock」的死锁面（旧实现每天每个前缀的第一批并发单据必撞一次
1213 死锁，savepoint 随之失效变成 500）。同一连接内两条语句原子生效，
序号严格递增、无重复、无空洞。
"""
from sqlalchemy import text

from .timez import today


def next_no(db, prefix: str) -> str:
    day = today().strftime("%Y%m%d")
    key = f"{prefix}{day}"

    # 两个分支都必须显式设 LAST_INSERT_ID：INSERT 分支不设的话，
    # 读到的是这条连接上一次 INSERT（比如别的表）留下的陈旧自增值，单号会撞车
    db.execute(
        text(
            "INSERT INTO sys_sequence (`key`, last_no) VALUES (:key, LAST_INSERT_ID(1)) "
            "ON DUPLICATE KEY UPDATE last_no = LAST_INSERT_ID(last_no + 1)"
        ),
        {"key": key},
    )
    seq = db.execute(text("SELECT LAST_INSERT_ID()")).scalar()
    return f"{prefix}{day}{int(seq):03d}"
