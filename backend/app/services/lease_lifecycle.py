"""合同状态机：待生效 → 履行中 → 即将到期 → 已到期，以及随之联动的房态。

读接口都会调用 sync_lease_status（见 api/router.py 的路由级依赖），因此这里做了每日一次
的收敛：抢到当天标记的那个请求才真正执行 UPDATE，其余直接返回，避免每次翻页都在读路径
上写库。推进日期由 clock 给出，测试可以换成 FrozenClock 而不必去数据库改数据。
"""
from datetime import date, timedelta

from sqlalchemy import or_
from sqlalchemy.orm import Session

from ..domain import clock as clock_module
from ..domain.clock import Clock
from ..models.models import Lease, SysState
from .occupancy import sync_rooms
from .settings import reminder_days

# 状态最近一次推进的日期。存在 sys_state 而不是 sys_config：
# 它是系统内部状态，不是房东能改的业务参数。
SYNC_KEY = "last_lease_sync"


def _advance(db: Session, today_: date, expiring_days: int) -> None:
    expiring_limit = today_ + timedelta(days=expiring_days)

    touched: set[int] = set()

    # 1. 待生效 → 履行中
    starting = db.query(Lease).filter(Lease.status == "pending", Lease.start_date <= today_).all()
    for lease in starting:
        lease.status = "active"
        touched.add(lease.room_id)

    # 2. 自然到期：有「次日接续」的续约合同就收口为 terminated（checkout=原结束日），
    #    否则落 expired（到期待退租）。房间不自动释放：合同到期不等于人已搬走，
    #    必须走退租结算（抄表、押金、按日折算）才释放，否则会出现「房间空置但仍有人住」的错账。
    expiring_now = db.query(Lease).filter(
        Lease.status.in_(["active", "expiring"]), Lease.end_date < today_
    ).all()
    for lease in expiring_now:
        successor = db.query(Lease).filter(
            Lease.room_id == lease.room_id,
            Lease.tenant_id == lease.tenant_id,
            Lease.start_date == lease.end_date + timedelta(days=1),
            Lease.status.in_(["pending", "active", "expiring"]),
        ).first()
        if successor is not None:
            lease.status = "terminated"
            lease.checkout_date = lease.end_date
            lease.remark = ((lease.remark or "") + f"；已由 {successor.lease_no} 续约接续").lstrip("；")
        else:
            lease.status = "expired"
        touched.add(lease.room_id)

    # 3. 履行中 → 即将到期（提前 N 天，N 取系统参数）
    db.query(Lease).filter(
        Lease.status == "active", Lease.end_date <= expiring_limit, Lease.end_date >= today_
    ).update({"status": "expiring"}, synchronize_session=False)

    # 4. 提前提醒天数被调小的情况：把已不在窗口内的 expiring 退回 active
    db.query(Lease).filter(
        Lease.status == "expiring", Lease.end_date > expiring_limit
    ).update({"status": "active"}, synchronize_session=False)

    # 房态由合同派生，统一在这里对齐一次（此前是就地改 Room.status，漏了分支就长期错）
    sync_rooms(db, touched)


def advance_lease_status(db: Session, today_: date, expiring_days: int | None = None) -> None:
    """无条件推进一次。给定日期即可，不读取任何全局时间——可以直接单测。"""
    _advance(db, today_, expiring_days if expiring_days is not None else reminder_days(db))
    db.commit()


def sync_lease_status(db: Session, clock: Clock | None = None, force: bool = False) -> None:
    """按 clock 给出的日期推进；每天只真正执行一次。写操作用 force=True 强制先推进。"""
    clock = clock or clock_module.current()
    today_ = clock.today()
    stamp = today_.isoformat()

    if not force:
        row = db.get(SysState, SYNC_KEY)
        if row is None:
            db.add(SysState(key=SYNC_KEY, value=stamp))
            db.commit()
        elif row.value == stamp:
            return
        else:
            claimed = (
                db.query(SysState)
                .filter(SysState.key == SYNC_KEY, or_(SysState.value.is_(None), SysState.value != stamp))
                .update({SysState.value: stamp}, synchronize_session=False)
            )
            db.commit()
            if not claimed:
                return

    try:
        advance_lease_status(db, today_)
    except Exception:
        db.rollback()
        # 标记回退，避免这一天因一次失败就再也不推进
        db.query(SysState).filter(SysState.key == SYNC_KEY).update({SysState.value: ""}, synchronize_session=False)
        db.commit()
        raise
