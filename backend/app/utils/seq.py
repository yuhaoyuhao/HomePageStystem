"""单据编号生成：前缀 + 日期 + 当日序号，如 HT20260830001。

并发安全（MySQL 序列惯用法）：
    INSERT ... ON DUPLICATE KEY UPDATE last_no = LAST_INSERT_ID(last_no + count)
    SELECT LAST_INSERT_ID()

LAST_INSERT_ID(expr) 把表达式写入连接级变量，随后的 SELECT 只读这个变量，不再查表——
不存在「先 SELECT 再 UPDATE」的读改写竞态，也没有「当日首号两个事务同时 INSERT
互撞 gap lock」的死锁面（旧实现每天每个前缀的第一批并发单据必撞一次
1213 死锁，savepoint 随之失效变成 500）。同一连接内两条语句原子生效，
序号严格递增、无重复、无空洞。

**但 INSERT … ON DUPLICATE KEY UPDATE 本身会给 sys_sequence 的这一行加排他锁，直到事务结束**
（InnoDB 语义，B-17 订正了以前「不需要任何行锁」的说法）。长事务（整批出账、合同导入、退租
结算）取号后，同前缀的其他取号要排队到它提交；所以别在取号之后再做耗时的事，锁等太久是 1205。
"""
from datetime import date

from sqlalchemy import text

from .timez import today


def issued_on(number: str, prefix: str) -> date | None:
    """从系统单号还原取号当天的业务日期。历史非标准单号由调用方处理。"""
    digits = number.removeprefix(prefix)
    if not number.startswith(prefix) or len(digits) < 11 or not digits.isdigit():
        return None
    try:
        return date.fromisoformat(digits[:8])
    except ValueError:
        return None


def next_no(db, prefix: str) -> str:
    return next_numbers(db, prefix, 1)[0]


def next_numbers(db, prefix: str, count: int) -> list[str]:
    """在调用方事务内取连续的一段号。只为确定要写入的单据取号，回滚时一并退回。"""
    if count < 0:
        raise ValueError("取号数量不能为负")
    if not count:
        return []
    day = today().strftime("%Y%m%d")
    key = f"{prefix}{day}"

    # 两个分支都必须显式设 LAST_INSERT_ID：INSERT 分支不设的话，
    # 读到的是这条连接上一次 INSERT（比如别的表）留下的陈旧自增值，单号会撞车
    db.execute(
        text(
            "INSERT INTO sys_sequence (`key`, last_no) VALUES (:key, LAST_INSERT_ID(:count)) "
            "ON DUPLICATE KEY UPDATE last_no = LAST_INSERT_ID(last_no + :count)"
        ),
        {"key": key, "count": count},
    )
    last = int(db.execute(text("SELECT LAST_INSERT_ID()")).scalar_one())
    return [f"{key}{seq:03d}" for seq in range(last - count + 1, last + 1)]
