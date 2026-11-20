from datetime import date
from pathlib import Path
from types import SimpleNamespace

from app.services import room_status_history
from app.services.room_status_history import available_days as _available_days
from app.services.room_status_history import occupied_available_days as _occupied_available_days
from tests.lease_helpers import needs_frozen_today


def event(room_id, status, effective_from, event_id):
    return SimpleNamespace(
        room_id=room_id,
        status=status,
        effective_from=date.fromisoformat(effective_from),
        id=event_id,
    )


def test_status_history_uses_last_event_and_unknown_legacy_period_is_available():
    events = [
        event(1, "disabled", "2026-11-06", 1),
        event(1, "vacant", "2026-11-10", 2),
    ]
    assert room_status_history.is_available_on(events, date(2026, 11, 5))
    assert not room_status_history.is_available_on(events, date(2026, 11, 7))
    assert room_status_history.is_available_on(events, date(2026, 11, 10))


def test_historical_denominator_does_not_use_current_room_status():
    room = SimpleNamespace(id=1, created_at=date(2026, 11, 1))
    events = {1: [event(1, "disabled", "2026-11-06", 1)]}
    assert _available_days(room, date(2026, 11, 1), date(2026, 11, 5), events) == 5
    assert _available_days(room, date(2026, 11, 6), date(2026, 11, 10), events) == 0


def test_disabled_days_are_excluded_from_occupied_and_available_denominators():
    room = SimpleNamespace(id=1, created_at=date(2026, 11, 1))
    events = {1: [event(1, "disabled", "2026-11-06", 1)]}
    lease = SimpleNamespace(
        status="active",
        start_date=date(2026, 11, 1),
        end_date=date(2026, 11, 10),
        checkout_date=None,
    )
    assert _available_days(room, date(2026, 11, 1), date(2026, 11, 10), events) == 5
    assert _occupied_available_days(
        room, [lease], date(2026, 11, 1), date(2026, 11, 10), date(2026, 11, 10), events
    ) == 5


def test_migration_baseline_is_business_date_only_for_legacy_disabled_rooms():
    source = (Path(__file__).resolve().parents[1] / "alembic/versions/0018_room_availability.py").read_text()
    assert "SELECT id, status, CURRENT_DATE" not in source
    assert "WHERE status = 'disabled'" in source
    assert "sa.ForeignKey(\"room.id\")" not in source


@needs_frozen_today
def test_disable_and_reenable_change_only_days_after_each_event(client, admin, base_data):
    from conftest import travel_to
    from app.core.database import SessionLocal
    from app.models.models import Room

    room_id = base_data["room1"]
    with SessionLocal() as db:
        db.get(Room, room_id).created_at = date(2026, 8, 1)
        db.get(Room, base_data["room2"]).created_at = date(2026, 11, 1)
        db.commit()

    def totals():
        response = client.get("/api/v1/reports/occupancy", headers=admin, params={"months": 3})
        assert response.status_code == 200, response.text
        return {row["month"]: row["total_room_days"] for row in response.json()["data"]["rows"]}

    with travel_to(date(2026, 10, 5)):
        before = totals()
        assert before["2026-10"] == 5
        assert client.put(f"/api/v1/rooms/{room_id}/status", headers=admin, json={"status": "disabled"}).status_code == 200
        disabled = totals()
        assert disabled == {**before, "2026-10": 4}
    with travel_to(date(2026, 10, 10)):
        assert client.put(f"/api/v1/rooms/{room_id}/status", headers=admin, json={"status": "vacant"}).status_code == 200
        assert totals() == {**before, "2026-10": 5}
