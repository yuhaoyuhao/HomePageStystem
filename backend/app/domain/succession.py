"""Pure succession vocabulary.

ORM predicates and queries live in ``services.succession``. Keeping this module
free of SQLAlchemy prevents the domain layer from depending on persistence.
"""

from datetime import date, timedelta

SUCCESSOR_GAP_DAYS = 1


def successor_start(predecessor_end: date) -> date:
    """The only valid start date for a successor contract."""
    return predecessor_end + timedelta(days=SUCCESSOR_GAP_DAYS)


def is_successor(candidate_start: date, predecessor_end: date) -> bool:
    return candidate_start == successor_start(predecessor_end)


def predecessor_end(start: date) -> date | None:
    """接续前驱唯一可能的结束日；起租日是 date.min 的脏数据不可能有前驱（减一天会溢出），返回 None。"""
    if start <= date.min + timedelta(days=SUCCESSOR_GAP_DAYS - 1):
        return None
    return start - timedelta(days=SUCCESSOR_GAP_DAYS)
