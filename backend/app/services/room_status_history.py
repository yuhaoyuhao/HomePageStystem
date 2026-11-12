"""房间人工状态历史。

合同派生状态仍由 ``domain.occupancy`` 唯一决定。本模块只记录房主在页面
明确设置的 repairing/disabled/vacant 状态，用于回答「某个历史日期这间房
是否仍可计入房源分母」。既有房间在迁移前的状态没有可靠历史，迁移会以
legacy_baseline 标记迁移日；基准日前按可用处理并在报表中保持一致。
"""

from datetime import date

from sqlalchemy.orm import Session

from ..models.models import RoomStatusHistory
from ..utils.timez import today


def record(
    db: Session,
    room_id: int,
    status: str,
    *,
    operator_id: int | None = None,
    effective_from: date | None = None,
    source: str = "manual",
) -> RoomStatusHistory:
    """在当前事务中登记一次人工房态变化。调用方负责提交。"""
    row = RoomStatusHistory(
        room_id=room_id,
        status=status,
        effective_from=effective_from or today(),
        source=source,
        operator_id=operator_id,
    )
    db.add(row)
    return row


def for_rooms(db: Session, room_ids: list[int]) -> dict[int, list[RoomStatusHistory]]:
    """一次取回一批房间的状态事件，按生效日和 id 排序。"""
    if not room_ids:
        return {}
    rows = (
        db.query(RoomStatusHistory)
        .filter(RoomStatusHistory.room_id.in_(room_ids))
        .order_by(RoomStatusHistory.room_id, RoomStatusHistory.effective_from, RoomStatusHistory.id)
        .all()
    )
    result: dict[int, list[RoomStatusHistory]] = {}
    for row in rows:
        result.setdefault(row.room_id, []).append(row)
    return result


def status_on(events: list[RoomStatusHistory], day: date) -> str | None:
    """返回某日最后一个已生效事件的状态；没有历史时返回 None。"""
    current = None
    for row in events:
        if row.effective_from <= day:
            current = row.status
        else:
            break
    return current


def is_available_on(events: list[RoomStatusHistory], day: date) -> bool:
    """某日是否计入可用房源分母。

    基准日前历史未知，按可用处理。这样今天停用一间房不会改写迁移前月份的
    报表，且这个未知基准是固定、可解释的口径。
    """
    status = status_on(events, day)
    return status != "disabled"
