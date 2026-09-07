"""通用业务辅助：系统参数、合同状态机同步、操作日志、分页。"""
from datetime import date, timedelta

from sqlalchemy import func, or_
from sqlalchemy.orm import Query, Session

from ..core.response import ok  # noqa: F401  再导出，路由层统一从此导入
from ..models.models import Lease, OperationLog, Room, SysConfig
from ..utils.timez import today

# 合同状态最近一次推进的日期，用于把「读时推进」收敛成每天一次
SYNC_KEY = "last_lease_sync"

DEFAULT_REMINDER_DAYS = 30
DEFAULT_GRACE_DAYS = 0

LIVE_LEASE_STATUSES = ["pending", "active", "expiring"]
# 房间仍被占用的合同状态：已到期但未办退租的，房间不释放（人还没搬走）
OCCUPYING_LEASE_STATUSES = ["pending", "active", "expiring", "expired"]


# ---------------- 系统参数 ----------------
def get_config_int(db: Session, key: str, default: int, low: int | None = None, high: int | None = None) -> int:
    row = db.get(SysConfig, key)
    try:
        value = int(str(row.value).strip()) if row and row.value is not None else default
    except (TypeError, ValueError):
        value = default
    if low is not None:
        value = max(value, low)
    if high is not None:
        value = min(value, high)
    return value


def reminder_days(db: Session) -> int:
    """合同到期提前提醒天数（系统设置里可改）。"""
    return get_config_int(db, "reminder_days", DEFAULT_REMINDER_DAYS, low=1, high=365)


def grace_days(db: Session) -> int:
    """账单逾期宽限天数：应缴日过后 N 天才算逾期。"""
    return get_config_int(db, "overdue_grace_days", DEFAULT_GRACE_DAYS, low=0, high=90)


def overdue_before(db: Session, ref: date | None = None) -> date:
    """逾期判定的分界日：due_date < 该值即为逾期（已扣除宽限期）。"""
    return (ref or today()) - timedelta(days=grace_days(db))


# ---------------- 合同状态机 ----------------
def _advance(db: Session, today_: date, expiring_days: int) -> None:
    expiring_limit = today_ + timedelta(days=expiring_days)

    # 1. 待生效 → 履行中；房间同步置为「在租」
    #    （原先只改合同不改房间，导致未来起租的合同生效后房间永远停在「已预订」）
    starting = (
        db.query(Lease)
        .filter(Lease.status == "pending", Lease.start_date <= today_)
        .all()
    )
    if starting:
        rooms = {r.id: r for r in db.query(Room).filter(Room.id.in_({l.room_id for l in starting})).all()}
        for lease in starting:
            lease.status = "active"
            room = rooms.get(lease.room_id)
            if room is not None and room.status in ("vacant", "booked"):
                room.status = "rented"

    # 2. 自然到期 → 已到期。房间不自动释放：合同到期不等于人已搬走，
    #    必须走退租结算（抄表、押金、按日折算）才释放，否则会出现「房间空置但仍有人住」的错账。
    db.query(Lease).filter(
        Lease.status.in_(["active", "expiring"]), Lease.end_date < today_
    ).update({"status": "expired"}, synchronize_session=False)

    # 3. 履行中 → 即将到期（提前 N 天，N 取系统参数）
    db.query(Lease).filter(
        Lease.status == "active", Lease.end_date <= expiring_limit, Lease.end_date >= today_
    ).update({"status": "expiring"}, synchronize_session=False)

    # 4. 提前提醒天数被调小的情况：把已不在窗口内的 expiring 退回 active
    db.query(Lease).filter(
        Lease.status == "expiring", Lease.end_date > expiring_limit
    ).update({"status": "active"}, synchronize_session=False)


def sync_lease_status(db: Session, force: bool = False) -> None:
    """按当前日期推进合同状态。

    读接口都会调用它（见 api/router.py 的路由级依赖），因此这里做了每日一次的收敛：
    抢到当天标记的那个请求才真正执行 UPDATE，其余直接返回，避免每次翻页都在读路径上写库。
    出账、签约、退租等写操作用 force=True 强制先推进一次。
    """
    today_ = today()
    stamp = today_.isoformat()

    if not force:
        row = db.get(SysConfig, SYNC_KEY)
        if row is None:
            db.add(SysConfig(key=SYNC_KEY, value=stamp, remark="合同状态最近同步日期(系统自动维护)"))
            db.commit()
        elif row.value == stamp:
            return
        else:
            claimed = (
                db.query(SysConfig)
                .filter(SysConfig.key == SYNC_KEY, or_(SysConfig.value.is_(None), SysConfig.value != stamp))
                .update({SysConfig.value: stamp}, synchronize_session=False)
            )
            db.commit()
            if not claimed:
                return

    try:
        _advance(db, today_, reminder_days(db))
        db.commit()
    except Exception:
        db.rollback()
        # 标记回退，避免这一天因一次失败就再也不推进
        db.query(SysConfig).filter(SysConfig.key == SYNC_KEY).update(
            {SysConfig.value: ""}, synchronize_session=False
        )
        db.commit()
        raise


def log_op(db: Session, user_id: int, module: str, action: str, detail: dict | None = None, ip: str | None = None):
    db.add(OperationLog(user_id=user_id, module=module, action=action, detail=detail, ip=ip))


def client_ip(request) -> str | None:
    """真实来源 IP：容器内直连拿到的是 nginx 容器地址，优先取代理透传的头。"""
    if request is None:
        return None
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()[:45]
    real = request.headers.get("x-real-ip")
    if real:
        return real.strip()[:45]
    return request.client.host if request.client else None


def paginate(query: Query, page: int, page_size: int) -> dict:
    page = max(page, 1)
    page_size = min(max(page_size, 1), 200)
    total = query.count()
    items = query.offset((page - 1) * page_size).limit(page_size).all()
    return {"items": items, "total": total, "page": page, "page_size": page_size}


__all__ = [
    "ok",
    "log_op",
    "paginate",
    "sync_lease_status",
    "client_ip",
    "reminder_days",
    "grace_days",
    "overdue_before",
    "get_config_int",
    "LIVE_LEASE_STATUSES",
    "OCCUPYING_LEASE_STATUSES",
    "func",
]
