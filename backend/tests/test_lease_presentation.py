from datetime import date
from decimal import Decimal

from app.models.models import Courtyard, Lease, Room, Tenant
from app.services.lease_presentation import enrich_leases, lease_summary, room_current_lease, serialize_lease, tenant_current_lease


def _lease(status: str = "active") -> Lease:
    courtyard = Courtyard(name="测试小院", water_price=Decimal("4.5"), electric_price=Decimal("1.2"))
    room = Room(room_no="101", courtyard=courtyard)
    tenant = Tenant(name="张三", phone="13800000000")
    return Lease(
        id=7,
        lease_no="HT20260101001",
        room_id=1,
        tenant_id=2,
        room=room,
        tenant=tenant,
        start_date=date(2026, 1, 1),
        end_date=date(2026, 12, 31),
        rent_price=Decimal("3000"),
        deposit=Decimal("1000"),
        status=status,
    )


def test_room_current_lease_contract_has_exact_keys_and_values():
    data = room_current_lease(_lease("expired"))

    assert set(data) == {
        "id", "lease_no", "tenant_id", "tenant_name", "tenant_phone",
        "start_date", "end_date", "rent_price", "deposit", "status", "expired",
    }
    assert data["expired"] is True
    assert data["rent_price"] == 3000.0


def test_lease_summary_is_the_non_empty_source_of_shared_identity_fields():
    lease = _lease()

    assert lease_summary(lease) == {
        "id": 7,
        "lease_no": "HT20260101001",
        "start_date": "2026-01-01",
        "end_date": "2026-12-31",
    }


def test_serialize_lease_keeps_direct_call_contract_without_enrichment():
    data = serialize_lease(_lease())

    assert data["id"] == 7
    assert data["lease_no"] == "HT20260101001"
    assert data["start_date"] == "2026-01-01"
    assert data["end_date"] == "2026-12-31"
    assert data["deposit_total_paid"] is None
    assert data["successor"] is None


def test_empty_page_needs_no_database():
    assert enrich_leases(None, [], date(2026, 9, 29)) == []


def test_tenant_current_lease_contract_has_exact_keys_and_values():
    data = tenant_current_lease(_lease())

    assert set(data) == {
        "id", "lease_no", "room_no", "courtyard_name", "start_date", "end_date", "status",
    }
    assert data["room_no"] == "101"
    assert data["courtyard_name"] == "测试小院"
