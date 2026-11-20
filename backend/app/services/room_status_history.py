"""房间人工状态历史。

合同派生状态仍由 ``domain.occupancy`` 唯一决定。本模块只记录房主在页面
明确设置的 repairing/disabled/vacant 状态，用于回答「某个历史日期这间房
是否仍可计入房源分母」。既有房间在迁移前的状态没有可靠历史，迁移会以
legacy_baseline 标记迁移日；基准日前按可用处理并在报表中保持一致。

入住率与空置报表的分母（可用房天）和分子（可用区间内的占用天）也在这里算：
`room_since` / `available_intervals` / `available_days` / `occupied_available_days`。
它们以前是报表路由里的私有函数，「房间从哪天进入统计」这条规则只有路由一份。
"""

from datetime import date, timedelta

from sqlalchemy.orm import Session

from ..domain import occupancy as occupancy_rules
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


def room_since(room, leases: list) -> date:
    """房间进入统计的第一天：建档日与最早合同起租日取早者。

    窗口里房间还不存在的日子不能算「空置」：今天新建的房间，空置报表曾按 12 个月
    全空置计损失（vacant_days=364）。取早者是因为历史合同可能是建档后补录的，
    起租日早于建档日的那段确实在租。
    """
    candidates = [lease.start_date for lease in leases]
    if room.created_at is not None:
        candidates.append(room.created_at.date() if hasattr(room.created_at, "date") else room.created_at)
    return min(candidates) if candidates else date.min


def available_intervals(room, start: date, end: date, histories: dict[int, list]) -> list[tuple[date, date]]:
    """按状态事件切分可用区间，避免入住率逐日重复扫描合同。`histories` 取自 `for_rooms`。"""
    if end < start:
        return []
    events = histories.get(room.id, [])
    changes = sorted({row.effective_from for row in events if start < row.effective_from <= end})
    cursor = start
    intervals: list[tuple[date, date]] = []
    # 两次状态变更之间状态不变，取区间首日判一次即可；「可用」的口径只认 is_available_on
    for change in changes:
        if is_available_on(events, cursor) and cursor <= change - timedelta(days=1):
            intervals.append((cursor, change - timedelta(days=1)))
        cursor = change
    if is_available_on(events, cursor) and cursor <= end:
        intervals.append((cursor, end))
    return intervals


def available_days(room, start: date, end: date, histories: dict[int, list]) -> int:
    """按历史人工状态计算可计入房源分母的天数。"""
    return sum((finish - begin).days + 1 for begin, finish in available_intervals(room, start, end, histories))


def occupied_available_days(room, leases: list, start: date, end: date, today_: date,
                            histories: dict[int, list]) -> int:
    """只在房间可用区间内计算占用（占用天数的口径在 domain/occupancy），避免逐日重复扫描合同。"""
    return sum(
        occupancy_rules.occupied_days(leases, begin, finish, today_)
        for begin, finish in available_intervals(room, start, end, histories)
    )
