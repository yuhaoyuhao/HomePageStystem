"""单据编号生成：前缀 + 日期 + 当日序号，如 HT20260830001。

并发安全：序号来自 sys_sequence 表的原子自增（UPDATE ... SET last_no = last_no + 1
会在 InnoDB 上持有行锁），不再用 COUNT(*)+1——那种写法在两个请求同时下单时会算出
同一个号，撞上唯一约束直接 500。
"""
from sqlalchemy.exc import IntegrityError

from ..models.models import SysSequence
from .timez import today


def next_no(db, prefix: str) -> str:
    day = today().strftime("%Y%m%d")
    key = f"{prefix}{day}"

    updated = (
        db.query(SysSequence)
        .filter(SysSequence.key == key)
        .update({SysSequence.last_no: SysSequence.last_no + 1}, synchronize_session=False)
    )
    if updated:
        db.flush()
        seq = db.query(SysSequence.last_no).filter(SysSequence.key == key).scalar()
    else:
        # 当天第一张：插入起始行；并发下另一个请求可能抢先插入，冲突后退回自增分支
        try:
            with db.begin_nested():
                db.add(SysSequence(key=key, last_no=1))
                db.flush()
            seq = 1
        except IntegrityError:
            db.query(SysSequence).filter(SysSequence.key == key).update(
                {SysSequence.last_no: SysSequence.last_no + 1}, synchronize_session=False
            )
            db.flush()
            seq = db.query(SysSequence.last_no).filter(SysSequence.key == key).scalar()

    return f"{prefix}{day}{int(seq):03d}"
