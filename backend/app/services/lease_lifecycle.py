"""合同状态机：待生效 → 履行中 → 即将到期 → 已到期，以及随之联动的房态。

读接口都会调用 sync_lease_status（见 api/router.py 的路由级依赖），因此这里做了每日一次
的收敛：完成标记与状态更新同事务提交，其余请求直接返回，避免每次翻页都在读路径
上写库。推进日期由 clock 给出，测试可以换成 FrozenClock 而不必去数据库改数据。

状态推进在合同写入互斥锁里执行；那把锁（命名锁、进程门、重试外壳）归
`services/lease_write_lock`，本模块只使用它。
"""
import logging
from datetime import date, timedelta

from sqlalchemy import and_, or_
from sqlalchemy.orm import Session

from ..core.errors import AppError, BILL_GENERATE_BUSY

from ..domain import clock as clock_module
from . import succession
from ..domain.clock import Clock
from ..models.models import Lease, SysState
from ..utils.text import append_remark
from .lease_write_lock import READ_PATH_LOCK_TIMEOUT_SECONDS, lease_write_lock, write_lock_held
from .overstay import reprice_expiry_month
from .locks import lock_rooms
from .occupancy import sync_rooms
from .settings import reminder_days

logger = logging.getLogger(__name__)

# 状态最近一次推进的日期。存在 sys_state 而不是 sys_config：
# 它是系统内部状态，不是房东能改的业务参数。
SYNC_KEY = "last_lease_sync"


def _advance(db: Session, today_: date, expiring_days: int) -> None:
    expiring_limit = today_ + timedelta(days=expiring_days)

    touched: set[int] = set()
    # 到期重算会改账单，最后还要同步房态；先锁房间，避免与水电的 Room → Lease → Bill 互等。
    room_ids = (
        db.query(Lease.room_id)
        .filter(or_(
            and_(Lease.status == "pending", Lease.start_date <= today_),
            and_(Lease.status.in_(("active", "expiring")), Lease.end_date < today_),
        ))
        .distinct().order_by(Lease.room_id)
    )
    lock_rooms(db, [room_id for (room_id,) in room_ids])

    # 1. 待生效 → 履行中
    starting = db.query(Lease).filter(Lease.status == "pending", Lease.start_date <= today_).all()
    for lease in starting:
        lease.status = "active"
        touched.add(lease.room_id)
    # 会话 autoflush=False：不刷出去的话，下面第 2 步的查询和第 3 步的批量 UPDATE 都看不到
    # 刚激活的合同，当天起租又临近到期的要晚一天才进「即将到期」（A-11）
    db.flush()

    # 2. 自然到期：有「次日接续」的续约合同就收口为 terminated（checkout=原结束日），
    #    否则落 expired（到期待退租）。房间不自动释放：合同到期不等于人已搬走，
    #    必须走退租结算（抄表、押金、按日折算）才释放，否则会出现「房间空置但仍有人住」的错账。
    expiring_now = db.query(Lease).filter(
        Lease.status.in_(["active", "expiring"]), Lease.end_date < today_
    ).all()
    for lease in expiring_now:
        # 接续合同的口径只在 domain/succession（A-09：这里以前手写一份，状态集合少了 expired）
        successor = succession.successor_of(db, lease)
        if successor is not None:
            lease.status = "terminated"
            lease.checkout_date = lease.end_date
            lease.remark = append_remark(lease.remark, f"已由 {successor.lease_no} 续约接续")
        else:
            lease.status = "expired"
            # 人还住着：到期月剩下的天数是超期占用，按住到月底重算月初就出好的到期月租金单（A-01）
            reprice_expiry_month(db, lease)
        touched.add(lease.room_id)
    db.flush()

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


def advance_lease_status(db: Session, today_: date, expiring_days: int | None = None, lock_timeout: int | None = None) -> None:
    """无条件推进一次。给定日期即可，不读取任何全局时间——可以直接单测。

    在合同写入互斥锁内执行（见 `lease_write_lock`），与出账不交叉加锁。
    """
    with lease_write_lock(db, timeout=lock_timeout):
        _advance(db, today_, expiring_days if expiring_days is not None else reminder_days(db))
        db.commit()


def sync_lease_status(db: Session, clock: Clock | None = None, force: bool = False, *, commit: bool = True) -> None:
    """按 clock 给出的日期推进；每天只真正执行一次。写操作用 force=True 强制先推进。"""
    clock = clock or clock_module.current()
    today_ = clock.today()
    stamp = today_.isoformat()
    if not commit and not write_lock_held():
        raise ValueError("延迟提交状态推进时必须持有合同写锁")

    if not force:
        row = db.get(SysState, SYNC_KEY)
        if row is not None and row.value == stamp:
            return

    try:
        # 读路径只短等一会儿锁，拿不到就让路（见下）；写操作照常等满 LOCK_TIMEOUT_SECONDS
        with lease_write_lock(db, timeout=None if force else READ_PATH_LOCK_TIMEOUT_SECONDS):
            row = db.get(SysState, SYNC_KEY, populate_existing=True)
            if not force and row is not None and row.value == stamp:
                return
            _advance(db, today_, reminder_days(db))
            if row is None:
                db.add(SysState(key=SYNC_KEY, value=stamp))
            else:
                row.value = stamp
            if commit:
                db.commit()
    except Exception as exc:
        db.rollback()
        if force:
            db.query(SysState).filter(SysState.key == SYNC_KEY).update({SysState.value: ""}, synchronize_session=False)
            db.commit()
        if not force and isinstance(exc, AppError) and exc.error == BILL_GENERATE_BUSY:
            # 读路径顺带推进：写入锁被长任务（导入、整批出账）占着时跳过这次，下一个请求再推进。
            # 以前直接把 409「出账进行中」抛给打开房态看板的人（A-16）。写操作走 force=True，仍然报 409
            logger.warning("合同状态推进让路：写入锁正忙，本次跳过（%s）", stamp)
            return
        raise
