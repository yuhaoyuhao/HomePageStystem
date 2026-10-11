"""抄表读数链：一条读数归属哪份合同（段）、链上的上一条/下一条是谁。

读数是一条按时间排序的链：每条的「上次读数」就是链上前一条的本次读数，与合同无关
——上一任的退租终读，就是新租客第一段的上次读数。但**收费**按段：一条读数只进
它归属合同的承载账单。月中换租时同一个月有两段（上一任终读 / 新租客月底读数），
各自收各自的。

归我管的规则：
  - 归属日：读数日期钳到账期首末日之间（次月初补录上月读数仍算上月月底）
  - 归属合同：归属日当天占用该房的合同（占用口径取 domain/occupancy.occupied_until），
    多份时取起租最晚的；空置期没有归属（lease_id 为空，不进任何账单）
  - 链顺序：(账期, 读数日期, id)
  - 某合同某月各表的读数金额（出账、抄表同步、退租回退都该读这里，不各写一份 SQL）
  - 链上最新一条读数（`latest` / `latest_by_room`）与**入住读数**（`record_baseline`）：
    签约时填的第一条读数，落在起租日前一天的空置段，只当基数、不计费、不触发账单同步

迁移 0010 的存量回填按同一口径写了一份 SQL 快照（迁移不 import 应用代码）。
"""
from datetime import date, timedelta
from decimal import Decimal
from typing import Iterable

from sqlalchemy import and_, false, func, or_, true
from sqlalchemy.orm import Session

from ..domain import occupancy
from ..domain.periods import period_range
from ..models.models import Lease, MeterReading, Room


def lock_rooms(db: Session, room_ids: Iterable[int]) -> list[Room]:
    """按房间 id 排序一次性加行锁并刷新对象。

    电表链跨月份、合同段，改一条读数还会级联下一条；只锁当前记录不够。
    批量出账 / 状态推进应一次锁住涉及的全部房间，避免逐间 `SELECT FOR UPDATE`
    造成 N+1；排序后取锁也让多个批量写入遵循同一顺序。
    """
    ids = sorted({int(room_id) for room_id in room_ids})
    if not ids:
        return []
    return (
        db.query(Room)
        .filter(Room.id.in_(ids))
        .order_by(Room.id)
        .with_for_update()
        .populate_existing()
        .all()
    )


def lock_room(db: Session, room_id: int) -> Room | None:
    """锁定并刷新一个房间；单房写入口复用批量锁实现。"""
    rooms = lock_rooms(db, [room_id])
    return rooms[0] if rooms else None


def lock_lease_room(db: Session, lease_id: int) -> Lease | None:
    """按统一的 ``Room → Lease`` 顺序加锁并刷新合同。"""
    lease = db.query(Lease).filter(Lease.id == lease_id).populate_existing().first()
    if lease is None:
        return None
    if lock_room(db, lease.room_id) is None:
        return None
    return (
        db.query(Lease)
        .filter(Lease.id == lease_id)
        .with_for_update()
        .populate_existing()
        .first()
    )


def attribution_date(period: str, reading_date: date | None) -> date:
    """读数归属日：读数日期钳到账期之内；没给日期按账期最后一天。"""
    start, end = period_range(period)
    if reading_date is None:
        return end
    return min(max(reading_date, start), end)


def covers(lease: Lease, on: date) -> bool:
    """这份合同在 on 当天是否占用房间。"""
    return lease.start_date <= on <= occupancy.occupied_until(lease, on, on)


def covering_lease(db: Session, room_id: int, on: date) -> Lease | None:
    """on 当天占用该房的合同；多份（续约交界、状态未推进）取起租最晚的。"""
    candidates = (
        db.query(Lease)
        .filter(Lease.room_id == room_id, Lease.start_date <= on)
        .order_by(Lease.start_date.desc(), Lease.id.desc())
        .all()
    )
    for lease in candidates:
        if covers(lease, on):
            return lease
    return None


def _same_meter(db: Session, room_id: int, mtype: str):
    return db.query(MeterReading).filter(MeterReading.room_id == room_id, MeterReading.meter_type == mtype)


def neighbors(
    db: Session,
    room_id: int,
    mtype: str,
    period: str,
    reading_date: date,
    exclude_id: int | None = None,
) -> tuple[MeterReading | None, MeterReading | None]:
    """链上紧挨着 (period, reading_date) 的 (上一条, 下一条)，不含 exclude_id 自己。

    同月同日两段（理论上不会出现）按 id 排：新增的记录还没有 id，视作排在最后。
    """
    base = _same_meter(db, room_id, mtype)
    if exclude_id is not None:
        base = base.filter(MeterReading.id != exclude_id)
    same_day_before = MeterReading.id < exclude_id if exclude_id is not None else true()
    same_day_after = MeterReading.id > exclude_id if exclude_id is not None else false()
    before = or_(
        MeterReading.billing_month < period,
        and_(
            MeterReading.billing_month == period,
            or_(MeterReading.reading_date < reading_date, and_(MeterReading.reading_date == reading_date, same_day_before)),
        ),
    )
    after = or_(
        MeterReading.billing_month > period,
        and_(
            MeterReading.billing_month == period,
            or_(MeterReading.reading_date > reading_date, and_(MeterReading.reading_date == reading_date, same_day_after)),
        ),
    )
    prev = (
        base.filter(before)
        .order_by(MeterReading.billing_month.desc(), MeterReading.reading_date.desc(), MeterReading.id.desc())
        .first()
    )
    nxt = (
        base.filter(after)
        .order_by(MeterReading.billing_month.asc(), MeterReading.reading_date.asc(), MeterReading.id.asc())
        .first()
    )
    return prev, nxt


_CHAIN_DESC = (MeterReading.billing_month.desc(), MeterReading.reading_date.desc(), MeterReading.id.desc())


def latest(db: Session, room_id: int, mtype: str, *, lock: bool = False) -> MeterReading | None:
    """链上最新的一条读数（无读数 = None）。`lock=True` 用共享锁读最新已提交数据（签约临界区内用）。"""
    query = _same_meter(db, room_id, mtype).order_by(*_CHAIN_DESC)
    if lock:
        query = query.with_for_update(read=True)
    return query.first()


def latest_by_room(db: Session, room_ids: Iterable[int], mtype: str) -> dict[int, MeterReading]:
    """一批房间各自链上最新的一条读数（一次分组查询，列表页避免 N+1）。没有读数的房间不在结果里。"""
    ids = list(room_ids)
    if not ids:
        return {}
    rank = func.row_number().over(partition_by=MeterReading.room_id, order_by=_CHAIN_DESC).label("rk")
    ranked = (
        db.query(MeterReading.id.label("id"), rank)
        .filter(MeterReading.room_id.in_(ids), MeterReading.meter_type == mtype)
        .subquery()
    )
    rows = db.query(MeterReading).join(ranked, ranked.c.id == MeterReading.id).filter(ranked.c.rk == 1).all()
    return {r.room_id: r for r in rows}


def baseline_slot(start_date: date) -> tuple[date, str]:
    """入住读数在读数链上的位置：(读数日期, 账期)。

    起租日前一天、空置期（`lease_id` 为空）。不能落在起租日当天的该租客段里：租客入住当月
    月底还要录自己的月度读数，唯一键 (房, 表, 账期, 归属合同) 会撞；落在起租日之前的
    空置段，它就是该租客第一段的「上次读数」，这条链上的规则（链顺序、段归属）一点不用特判。
    起租日是 1 号时前一天落在上月，账期随之取上月。
    """
    day = start_date - timedelta(days=1)
    return day, day.strftime("%Y-%m")


def record_baseline(
    db: Session, room_id: int, mtype: str, value: Decimal, start_date: date, unit_price: Decimal,
    operator_id: int | None = None,
) -> MeterReading:
    """写入住读数：链上的第一条读数，只当基数。

    用量、金额、上次读数都为空——不计费，也就不进任何账单、不触发账单同步（金额为空，
    自检第 6 项只看金额 > 0 且有归属合同的读数，它既无金额也无归属）。
    前提（链上没有任何读数）由调用方（签约）在行锁内判过，这里不再判。**不提交。**
    """
    if lock_room(db, room_id) is None:
        raise ValueError(f"房间不存在：{room_id}")
    when, period = baseline_slot(start_date)
    record = MeterReading(
        room_id=room_id,
        lease_id=None,
        meter_type=mtype,
        reading=value,
        previous_reading=None,
        usage_amount=None,
        unit_price=unit_price,
        amount=None,
        reading_date=when,
        billing_month=period,
        operator_id=operator_id,
    )
    db.add(record)
    db.flush()
    return record


def segment(db: Session, room_id: int, mtype: str, period: str, lease_id: int | None) -> MeterReading | None:
    """某房某表某月归属某合同的那一段（lease_id 为空 = 空置期那段）。"""
    query = _same_meter(db, room_id, mtype).filter(MeterReading.billing_month == period)
    if lease_id is None:
        return query.filter(MeterReading.lease_id.is_(None)).first()
    return query.filter(MeterReading.lease_id == lease_id).first()


def lease_amounts(db: Session, lease_ids: Iterable[int], period: str) -> dict[tuple[int, str], Decimal]:
    """{(合同, 表类型): 当月金额}——某合同某月该收的水电，只算归属它的那段。"""
    ids = list(lease_ids)
    if not ids:
        return {}
    rows = (
        db.query(MeterReading.lease_id, MeterReading.meter_type, MeterReading.amount)
        .filter(MeterReading.lease_id.in_(ids), MeterReading.billing_month == period)
        .all()
    )
    totals: dict[tuple[int, str], Decimal] = {}
    for lease_id, mtype, amount in rows:
        totals[(lease_id, mtype)] = totals.get((lease_id, mtype), Decimal("0")) + Decimal(amount or 0)
    return totals


def detach_after(db: Session, lease_id: int, period: str) -> list[str]:
    """解除该合同退租账期（`period`）**之后**的读数归属：lease_id 置空，读数本身保留（D6）。

    补办退租（退租日早于已录的后续账期读数）时，那些账期人已经不在了。读数是一条链，
    删掉会让下一条的「上次读数」断开，所以只解除归属：按空置期读数处理（不进任何账单、
    自检第 6 项不算漏收）。**不同步账单、不提交**：退租结算随后作废未来账期的承载单。
    返回被解除归属的读数账期（去重、升序）。
    """
    if lock_lease_room(db, lease_id) is None:
        return []
    rows = (
        db.query(MeterReading)
        .filter(MeterReading.lease_id == lease_id, MeterReading.billing_month > period)
        .all()
    )
    for reading in rows:
        reading.lease_id = None
    db.flush()
    return sorted({r.billing_month for r in rows})
