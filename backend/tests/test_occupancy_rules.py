"""房态派生、当前合同与「从未入住」判定（所有者 `domain/occupancy`，ADR-0003）。

按所有者模块归组（原先按修复轮次分散在 test_fix_round_* / test_review_fix_* / test_p*_fixes）。
"""
from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from conftest import deposit_bill_of, pay_off, TODAY, travel_to

from app.domain import clock as clock_module, occupancy
from app.domain.clock import FrozenClock

API = "/api/v1"
DAY = date(2026, 9, 29)
_ENGINES = []


def _sign(client, admin, base_data, **extra):
    r = client.post(f"{API}/leases", headers=admin, json={
        "room_id": base_data["room1"], "tenant_id": base_data["tenant_id"],
        "start_date": (TODAY - timedelta(days=30)).isoformat(), "end_date": (TODAY + timedelta(days=300)).isoformat(),
        "rent_price": "1200", "deposit": "0", **extra,
    })
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _gen(client, h, period):
    r = client.post(f"{API}/bills/generate", headers=h, json={"period": period})
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _lease(client, h, room, tenant, start, end, rent="1000", deposit="1000", pay_deposit=True):
    body = {
        "room_id": room, "tenant_id": tenant, "start_date": str(start), "end_date": str(end),
        "rent_price": rent, "deposit": deposit, "payment_day": 1,
    }
    r = client.post(f"{API}/leases", headers=h, json=body)
    assert r.status_code == 200, r.text
    lease = r.json()["data"]
    if pay_deposit and Decimal(deposit) > 0:
        pay_off(client, h, deposit_bill_of(client, h, lease["id"])["id"], deposit)
    return lease


@pytest.fixture()
def frozen_day_0929(client):
    previous = clock_module.use(FrozenClock(DAY))
    yield
    clock_module.use(previous)
    while _ENGINES:
        _ENGINES.pop().dispose()


def sign(client, h, room, tenant, start, end, **kw):
    body = {"room_id": room, "tenant_id": tenant, "start_date": start, "end_date": end, "rent_price": "1000", "deposit": "0"}
    body.update(kw)
    r = client.post(f"{API}/leases", headers=h, json=body)
    assert r.status_code == 200, r.text
    return r.json()["data"]["id"]


def test_tenant_moved_out_distinguishes_never_lived(client, admin, base_data):
    """D-04：没有占用合同时，退租过的是 moved_out，新建档或只有被取消合同的不是。"""
    lived = _sign(client, admin, base_data)
    assert client.post(f"{API}/leases/{lived['id']}/checkout", headers=admin, json={"compensation": "0"}).status_code == 200

    other = client.post(f"{API}/tenants", headers=admin, json={"name": "李四", "phone": "13800000002"}).json()["data"]["id"]
    pending = client.post(f"{API}/leases", headers=admin, json={
        "room_id": base_data["room2"], "tenant_id": other,
        "start_date": (TODAY + timedelta(days=10)).isoformat(), "end_date": (TODAY + timedelta(days=300)).isoformat(),
        "rent_price": "1000", "deposit": "0",
    }).json()["data"]
    assert client.post(f"{API}/leases/{pending['id']}/cancel", headers=admin).status_code == 200
    fresh = client.post(f"{API}/tenants", headers=admin, json={"name": "王五", "phone": "13800000003"}).json()["data"]["id"]

    items = {t["id"]: t for t in client.get(f"{API}/tenants", headers=admin).json()["data"]["items"]}
    assert items[base_data["tenant_id"]]["moved_out"] is True
    assert items[other]["moved_out"] is False, "被取消的合同从没入住过"
    assert items[fresh]["moved_out"] is False
    assert client.get(f"{API}/tenants/{base_data['tenant_id']}", headers=admin).json()["data"]["moved_out"] is True
    assert client.get(f"{API}/tenants/{other}", headers=admin).json()["data"]["moved_out"] is False


def test_pick_current_prefers_lease_with_tenant_on_site():
    """B-11：到期待退租的旧合同 + 已续约的待生效新合同 → 当前是旧合同（人住在旧合同上）。"""
    old = SimpleNamespace(id=1, status="expired")
    new = SimpleNamespace(id=2, status="pending")
    gone = SimpleNamespace(id=3, status="terminated")
    assert occupancy.pick_current([old, new, gone]) is old
    assert occupancy.pick_current([new]) is new
    assert occupancy.pick_current([gone]) is None


def test_never_occupied_and_checked_out_are_one_rule():
    """A-10：取消的合同退租日记在起租日前一天。"""
    start = date(2026, 9, 1)
    cancelled = SimpleNamespace(start_date=start, checkout_date=occupancy.never_occupied_checkout(start))
    one_day = SimpleNamespace(start_date=start, checkout_date=start)
    live = SimpleNamespace(start_date=start, checkout_date=None)
    assert occupancy.never_occupied(cancelled) and not occupancy.checked_out(cancelled)
    assert occupancy.checked_out(one_day) and not occupancy.never_occupied(one_day)
    assert not occupancy.checked_out(live) and not occupancy.never_occupied(live)


@pytest.mark.usefixtures("frozen_day_0929")
def test_cancelled_lease_never_occupied(client, admin, base_data):
    lease = _lease(client, admin, base_data["room1"], base_data["tenant_id"], date(2026, 10, 1), date(2027, 4, 30), deposit="0")
    r = client.post(f"{API}/leases/{lease['id']}/cancel", headers=admin)
    assert r.status_code == 200 and r.json()["data"]["checkout_date"] == "2026-09-30"
    with travel_to(date(2026, 10, 6)):
        occ = client.get(f"{API}/reports/occupancy", headers=admin, params={"months": 1}).json()["data"]
        assert occ["rows"][-1]["occupied_room_days"] == 0
        assert _gen(client, admin, "2026-10")["created_count"] == 0, "从未入住的合同不出账"


def test_room_status_change_respects_leases(client, admin, base_data):
    h = admin
    assert client.put(f"{API}/rooms/{base_data['room2']}/status", headers=h, json={"status": "repairing"}).status_code == 200
    assert client.put(f"{API}/rooms/{base_data['room2']}/status", headers=h, json={"status": "vacant"}).status_code == 200
    sign(client, h, base_data["room1"], base_data["tenant_id"], "2026-09-01", "2027-08-31")
    r = client.put(f"{API}/rooms/{base_data['room1']}/status", headers=h, json={"status": "disabled"})
    assert r.status_code == 400 and r.json()["error"] == "room_occupied"


def test_room_detail_rentable_flag(client, admin, base_data):
    h = admin
    d = client.get(f"{API}/rooms/{base_data['room2']}/detail", headers=h).json()["data"]
    assert d["rentable"] is True and d["room"]["rentable"] is True
    assert client.put(f"{API}/rooms/{base_data['room2']}/status", headers=h, json={"status": "disabled"}).status_code == 200
    assert client.get(f"{API}/rooms/{base_data['room2']}/detail", headers=h).json()["data"]["rentable"] is False
    sign(client, h, base_data["room1"], base_data["tenant_id"], "2026-09-01", "2027-08-31")
    assert client.get(f"{API}/rooms/{base_data['room1']}/detail", headers=h).json()["data"]["rentable"] is False
