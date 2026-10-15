"""演示抄表必须沿用正式读数链的合同归属，否则抄表页会把同月读数当作未录。"""
from datetime import date
from decimal import Decimal

from app.core.database import SessionLocal
from app.models.models import MeterReading, Room, SysUser
from scripts.seed_demo import add_meter_reading


def test_demo_reading_is_visible_and_editable_in_meter_sheet(client, admin, base_data):
    response = client.post(
        "/api/v1/leases",
        headers=admin,
        json={
            "room_id": base_data["room1"],
            "tenant_id": base_data["tenant_id"],
            "start_date": "2026-08-01",
            "end_date": "2027-07-31",
            "rent_price": "1200",
            "deposit": "0",
            "electric_deposit": "0",
        },
    )
    assert response.status_code == 200, response.text
    lease_id = response.json()["data"]["id"]
    room_id = base_data["room1"]

    with SessionLocal() as db:
        room = db.get(Room, room_id)
        operator_id = db.query(SysUser.id).filter(SysUser.username == "admin").scalar()
        add_meter_reading(db, room, "electric", date(2026, 8, 1), Decimal("100"), operator_id)
        add_meter_reading(db, room, "electric", date(2026, 9, 1), Decimal("130"), operator_id)
        db.commit()
        readings = db.query(MeterReading).filter(MeterReading.room_id == room.id).order_by(MeterReading.billing_month).all()
        assert [reading.lease_id for reading in readings] == [lease_id, lease_id]

    response = client.get("/api/v1/meter-readings/sheet", headers=admin, params={"period": "2026-09"})
    assert response.status_code == 200, response.text
    row = next(row for row in response.json()["data"] if row["lease_id"] == lease_id)
    assert row["electric"]["reading"] == 130.0
    assert row["electric"]["previous_reading"] == 100.0

    response = client.post(
        "/api/v1/meter-readings/batch", headers=admin,
        json={"period": "2026-09", "items": [{"room_id": room_id, "lease_id": lease_id, "meter_type": "electric", "reading": "140"}]},
    )
    assert response.status_code == 200, response.text
    assert response.json()["data"]["updated"] == 1
    assert response.json()["data"]["errors"] == []
