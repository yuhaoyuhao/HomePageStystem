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
