"""不变量自检各项的报出与说明（所有者 `services/invariants`）。

按所有者模块归组（原先按修复轮次分散在 test_fix_round_* / test_review_fix_* / test_p*_fixes）。
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from threading import Barrier, local

from sqlalchemy import text

from conftest import deposit_bill_of, pay_off, TODAY
from tests.lease_helpers import _generate, _rent_bills, _sign, needs_frozen_today

from app.core.database import SessionLocal
from app.models.models import Bill, PaymentRecord

API = "/api/v1"


def _broken(client, h) -> dict:
    return {c["key"]: c["samples"] for c in _invariants_g3(client, h)["checks"] if not c["ok"]}


def _invariants_g3(client, h) -> dict:
    return client.get(f"{API}/system/invariants", headers=h).json()["data"]


def test_check_does_not_mix_committed_room_versions(client, base_data, monkeypatch):
    from app.models.models import Room
    from app.services import invariants

    room_id = base_data["room1"]
    seen = []

    def first(snapshot, limit, offset):
        seen.append(snapshot.query(Room.status).filter(Room.id == room_id).scalar())
        with SessionLocal() as writer:
            writer.get(Room, room_id).status = "disabled"
            writer.commit()
        return 0, []

    def second(snapshot, limit, offset):
        seen.append(snapshot.query(Room.status).filter(Room.id == room_id).scalar())
        return 0, []

    monkeypatch.setattr(invariants, "CHECK_FUNCTIONS", (
        ("room_status", "first", first), ("room_status", "second", second),
    ))
    with SessionLocal() as db:
        invariants.run_checks(db)
        assert db.get(Room, room_id).status == "disabled"
    assert seen == ["vacant", "vacant"]


def test_other_workers_refresh_a_cached_summary(client, monkeypatch):
    from app.services import invariants

    first_worker, other_worker = {}, {}
    monkeypatch.setattr(invariants.settings, "INTEGRITY_CACHE_SECONDS", 60)
    monkeypatch.setattr(invariants, "_summary_cache", first_worker)
    calls = []

    def check(db, **kwargs):
        calls.append(1)
        return {"result": len(calls)}

    monkeypatch.setattr(invariants, "run_checks", check)
    with SessionLocal() as db:
        assert invariants.cached_summary(db) == {"result": 1}
        assert invariants.cached_summary(db) == {"result": 1}
        monkeypatch.setattr(invariants, "_summary_cache", other_worker)
        with SessionLocal() as writer:
            invariants.forget_summary(writer)
            writer.rollback()
        monkeypatch.setattr(invariants, "_summary_cache", first_worker)
        assert invariants.cached_summary(db) == {"result": 1}
        with SessionLocal.begin() as writer:
            invariants.forget_summary(writer)
        assert invariants.cached_summary(db) == {"result": 2}
    assert len(first_worker) == 1


def test_concurrent_dashboard_cache_misses_share_one_snapshot(client, monkeypatch):
    from app.services import invariants

    monkeypatch.setattr(invariants.settings, "INTEGRITY_CACHE_SECONDS", 60)
    monkeypatch.setattr(invariants, "_summary_cache", {})
    readers = Barrier(2)
    thread = local()
    scans = []
    read_version = invariants._cache_version

    def simultaneous_version(db):
        version = read_version(db)
        if not getattr(thread, "ready", False):
            thread.ready = True
            readers.wait(timeout=5)
        return version

    def check(db, **kwargs):
        scans.append(1)
        db.execute(text("SELECT SLEEP(0.1)"))
        return {"ok": True}

    def load():
        with SessionLocal() as db:
            return invariants.cached_summary(db)

    monkeypatch.setattr(invariants, "_cache_version", simultaneous_version)
    monkeypatch.setattr(invariants, "run_checks", check)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(load) for _ in range(2)]
        assert [future.result(timeout=10) for future in futures] == [{"ok": True}, {"ok": True}]
    assert len(scans) == 1


def _generate_g3(client, h, period) -> dict:
    r = client.post(f"{API}/bills/generate", headers=h, json={"period": period})
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _checkout_g3(client, h, lease_id, body, *, dry_run=False):
    url = f"{API}/leases/{lease_id}/checkout" + ("?dry_run=true" if dry_run else "")
    return client.post(url, headers=h, json=body)


def _reading(client, h, room, value, day, month):
    r = client.post(f"{API}/meter-readings", headers=h, json={
        "room_id": room, "meter_type": "electric", "reading": value, "reading_date": day, "billing_month": month})
    assert r.status_code == 200, r.text


def _lease_g3(client, h, room, tenant, *, start="2026-09-01", end="2027-08-31", rent="1000", deposit="1000",
           pay_deposit=True, **extra) -> dict:
    r = client.post(f"{API}/leases", headers=h, json={
        "room_id": room, "tenant_id": tenant, "start_date": start, "end_date": end,
        "rent_price": rent, "deposit": deposit, "electric_deposit": "0", "payment_day": 1, **extra,
    })
    assert r.status_code == 200, r.text
    lease = r.json()["data"]
    if pay_deposit and Decimal(deposit) > 0:
        pay_off(client, h, deposit_bill_of(client, h, lease["id"])["id"], deposit)
    return lease


def _tenant(client, h, name="李四", phone="13800000002", id_card="110101199002021234") -> int:
    r = client.post(f"{API}/tenants", headers=h, json={"name": name, "phone": phone, "id_card_no": id_card})
    assert r.status_code == 200, r.text
    return r.json()["data"]["id"]


def _renewal_with_predecessor_arrears(client, h, base_data):
    """A 8/1~8/31、押金 3000 已收；8 月租金 1000 未收；8/20 手工赔偿 200（账期 2026-08）未收；
    续约出 B（9/1~2027-08-31，押金沿用）；出 9 月账（B 1000，未收）。今天 9/29：A 已按续约收口为已退租（退租日 8/31）。"""
    a = _lease_g3(client, h, base_data["room2"], base_data["tenant_id"], start="2026-08-01", end="2026-08-31", deposit="3000")
    _generate_g3(client, h, "2026-08")
    comp = client.post(f"{API}/bills", headers=h, json={
        "lease_id": a["id"], "type": "compensation", "amount_due": "200", "due_date": "2026-08-20", "period": "2026-08"})
    assert comp.status_code == 200, comp.text
    r = client.post(f"{API}/leases/{a['id']}/renew", headers=h, json={"end_date": "2027-08-31"})
    assert r.status_code == 200, r.text
    b = r.json()["data"]
    _generate_g3(client, h, "2026-09")
    return a, b, comp.json()["data"]


def _gen(client, admin, period):
    r = client.post(f"{API}/bills/generate", headers=admin, json={"period": period})
    assert r.status_code == 200, r.text


def _checkout_a1(client, admin, lease_id, **body):
    body.setdefault("compensation", "0")
    r = client.post(f"{API}/leases/{lease_id}/checkout", headers=admin, json=body)
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _invariants_a1(client, admin):
    data = client.get(f"{API}/system/invariants", headers=admin).json()["data"]
    return {c["key"]: c for c in data["checks"]}


def _lease_a1(client, admin, room, tenant, start, end, rent="1000", deposit="1000", pay_deposit=True):
    r = client.post(f"{API}/leases", headers=admin, json={
        "room_id": room, "tenant_id": tenant, "start_date": start.isoformat(), "end_date": end.isoformat(),
        "rent_price": rent, "deposit": deposit, "payment_day": 1,
    })
    assert r.status_code == 200, r.text
    lease = r.json()["data"]
    if pay_deposit and Decimal(deposit) > 0:
        pay_off(client, admin, deposit_bill_of(client, admin, lease["id"])["id"], deposit)
    return lease


def test_invariant_still_flags_received_above_due_beyond_recorded_overpaid(client, admin, base_data):
    """豁免只覆盖记下的多缴：直接改库让已收比应收多出超过 overpaid_out 的部分，自检第 3 项照样报红。"""
    lease = _sign(client, admin, base_data["room1"], base_data["tenant_id"], "2026-01-01", "2026-12-31")
    _generate(client, admin, "2026-01")
    bill = _rent_bills(client, admin, lease["id"])[0]
    db = SessionLocal()
    try:
        db.execute(text(
            "UPDATE bill SET detail = JSON_SET(detail, '$.overpaid_out', 10), amount_received = amount_due + 20 "
            "WHERE id = :id"), {"id": bill["id"]})
        db.commit()
    finally:
        db.close()
    data = client.get("/api/v1/system/invariants", headers=admin).json()["data"]
    bounds = next(c for c in data["checks"] if c["key"] == "amount_bounds")
    assert not bounds["ok"], bounds


@needs_frozen_today
def test_invariant_sample_explains_over_limit_skip(client, admin, base_data):
    """room1：月租 99999999.99，8/31 基准 100、9/20 抄 110 → 电费 10×1.2 = 12.00；9 月应收 100000011.99 超上限 → 出账跳过。
    room2：8/1 起租，8/31 抄表但 8 月没出账 → 同样「没有承载账单」，但不是出账跳过，不带说明。
    自检第 6 项两条都报（ok 仍为 false），只有 room1 那条追加「被出账跳过」的说明。"""
    h = admin
    room1, room2 = base_data["room1"], base_data["room2"]
    _reading(client, h, room1, "100", "2026-08-31", "2026-08")
    big = _lease_g3(client, h, room1, base_data["tenant_id"], rent="99999999.99", deposit="0")
    _reading(client, h, room1, "110", "2026-09-20", "2026-09")
    _reading(client, h, room2, "500", "2026-07-31", "2026-07")
    _lease_g3(client, h, room2, _tenant(client, h), start="2026-08-01", deposit="0")
    _reading(client, h, room2, "520", "2026-08-31", "2026-08")
    result = _generate_g3(client, h, "2026-09")
    assert [s["lease_id"] for s in result["skipped"]] == [big["id"]]
    inv = _invariants_g3(client, h)
    check = next(c for c in inv["checks"] if c["key"] == "meter_without_bill")
    assert inv["ok"] is False and check["ok"] is False and check["violations"] == 2
    hint = "该合同本账期因应收超过单张账单上限被出账跳过，请核对租金与读数"
    by_room = {("房间 101" in s): s for s in check["samples"]}
    assert hint in by_room[True] and "账期 2026-09" in by_room[True], by_room
    assert hint not in by_room[False] and "账期 2026-08" in by_room[False], by_room


@needs_frozen_today
def test_invariant_reports_predecessor_arrears_left_after_refund(client, admin, base_data):
    """自检第 7 项同步：接续合同开了退款单，前驱在那之前的欠缴仍未核销 → 报出（这里退租后直接改库模拟漏核销）。"""
    from sqlalchemy import text
    h = admin
    a, b, comp = _renewal_with_predecessor_arrears(client, h, base_data)
    assert _checkout_g3(client, h, b["id"], {"checkout_date": "2026-09-20"}).status_code == 200
    with SessionLocal() as db:
        db.execute(text("DELETE FROM payment_record WHERE bill_id = :b"), {"b": comp["id"]})
        db.execute(text("UPDATE bill SET status='unpaid', amount_received=0, paid_at=NULL WHERE id = :b"), {"b": comp["id"]})
        db.commit()
    samples = _broken(client, h).get("terminated_unpaid") or []
    assert any("续约前驱" in x and comp["bill_no"] in x for x in samples), samples


def test_invariant_flags_unoffset_arrears_after_refund(client, admin, base_data):
    """押金开出退还单却仍有未核销的欠缴（老数据或绕过结算）：自检第 7 项要报。"""
    from app.core.database import SessionLocal

    lease = _lease_a1(client, admin, base_data["room1"], base_data["tenant_id"],
                   TODAY - timedelta(days=20), TODAY + timedelta(days=300))
    _gen(client, admin, TODAY.strftime("%Y-%m"))
    _checkout_a1(client, admin, lease["id"])
    assert _invariants_a1(client, admin)["terminated_unpaid"]["ok"]
    db = SessionLocal()
    try:  # 模拟修复前的数据：抵扣流水不存在、账单仍未收
        rec = db.query(PaymentRecord).filter(PaymentRecord.pay_method == "deposit").one()
        bill = db.get(Bill, rec.bill_id)
        db.delete(rec)
        bill.amount_received = Decimal("0")
        bill.status = "unpaid"
        db.commit()
    finally:
        db.close()
    check = _invariants_a1(client, admin)["terminated_unpaid"]
    assert not check["ok"] and "未核销" in check["samples"][0]
