"""签约 / 续约 / 取消：条款入口、重叠、并发（所有者 `services/lease_creation`）。

按所有者模块归组（原先按修复轮次分散在 test_fix_round_* / test_review_fix_* / test_p*_fixes）。
"""
import threading
from datetime import date
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from conftest import bills_of, deposit_bill_of, pay_off, travel_to
from tests.lease_helpers import _invariants_ok, _lease_payload, _room, _sign, _tenant, needs_frozen_today
from tests.test_imports import _lease_rows, _upload, _xlsx

from app.core.database import SessionLocal
from app.core.errors import AppError
from app.domain import clock as clock_module
from app.domain.clock import FrozenClock
from app.main import app
from app.models.models import Lease, Room, Tenant
from app.services import lease_creation

API = "/api/v1"
DAY = date(2026, 9, 29)
_ENGINES = []


def _concurrent(jobs):
    """jobs: [(name, fn, args)]。同一 barrier 放行，各线程走 TestClient → 各自的 Session / 连接。"""
    out = []
    barrier = threading.Barrier(len(jobs))

    def run(name, fn, args):
        barrier.wait(timeout=10)
        try:
            out.append((name, fn(*args)))
        except Exception as exc:  # noqa: BLE001 —— 线程里的异常要带回主线程断言
            out.append((name, exc))

    threads = [threading.Thread(target=run, args=job) for job in jobs]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=120)
    assert len(out) == len(jobs), "有线程没有返回（卡死？）"
    return out


def _bad(results):
    return [
        (name, getattr(r, "status_code", None), getattr(r, "text", repr(r))[:200])
        for name, r in results
        if getattr(r, "status_code", None) != 200
    ]


def _checkout(client, admin, lease_id, **body):
    body.setdefault("compensation", "0")
    r = client.post(f"{API}/leases/{lease_id}/checkout", headers=admin, json=body)
    assert r.status_code == 200, r.text
    return r.json()["data"]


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


def _gen(client, h, period):
    r = client.post(f"{API}/bills/generate", headers=h, json={"period": period})
    assert r.status_code == 200, r.text
    return r.json()["data"]


def _lease_a2(client, h, room, tenant, start, end, rent="1000", deposit="1000", pay_deposit=True):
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


def _tenant_a2(client, h, name, phone):
    r = client.post(f"{API}/tenants", headers=h, json={"name": name, "phone": phone})
    assert r.status_code == 200, r.text
    return r.json()["data"]["id"]


@pytest.fixture()
def frozen_day_0929(client):
    previous = clock_module.use(FrozenClock(DAY))
    yield
    clock_module.use(previous)
    while _ENGINES:
        _ENGINES.pop().dispose()


def _rent(client, h, lease_id, period=None, live=True):
    return [
        b for b in bills_of(client, h, lease_id)
        if b["type"] == "rent" and (period is None or b["period"] == period) and (not live or b["status"] != "voided")
    ]


@pytest.mark.parametrize("cycle", ["quarterly", "semiyearly", "yearly"])
def test_sign_rejects_non_monthly_cycle(client, admin, base_data, cycle):
    r = client.post("/api/v1/leases", headers=admin, json=_lease_payload(
        base_data["room1"], base_data["tenant_id"], "2026-09-01", "2027-08-31", payment_cycle=cycle))
    assert r.status_code == 422, r.text
    assert "仅支持月付" in r.json()["message"]


def test_sign_rejects_fixed_fees_but_accepts_empty_list(client, admin, base_data):
    r = client.post("/api/v1/leases", headers=admin, json=_lease_payload(
        base_data["room1"], base_data["tenant_id"], "2026-09-01", "2027-08-31",
        fixed_fees=[{"name": "网费", "amount": "50"}]))
    assert r.status_code == 422, r.text
    assert "不支持固定费用" in r.json()["message"]
    # 旧前端仍会带 fixed_fees: [] 与 payment_cycle: monthly，照常签约
    lease = _sign(client, admin, base_data["room1"], base_data["tenant_id"], "2026-09-01", "2027-08-31",
                  fixed_fees=[], payment_cycle="monthly")
    assert lease["payment_cycle"] == "monthly"


def test_renew_rejects_non_monthly_and_fixed_fees(client, admin, base_data):
    lease = _sign(client, admin, base_data["room1"], base_data["tenant_id"], "2026-01-01", "2026-12-31")
    r = client.post(f"/api/v1/leases/{lease['id']}/renew", headers=admin,
                    json={"end_date": "2027-12-31", "payment_cycle": "quarterly"})
    assert r.status_code == 422 and "仅支持月付" in r.json()["message"], r.text
    r = client.post(f"/api/v1/leases/{lease['id']}/renew", headers=admin,
                    json={"end_date": "2027-12-31", "fixed_fees": [{"name": "网费", "amount": "50"}]})
    assert r.status_code == 422 and "不支持固定费用" in r.json()["message"], r.text


@needs_frozen_today
def test_new_lease_cannot_start_before_previous_checkout_but_same_day_ok(client, admin, base_data):
    room = base_data["room1"]
    a = _sign(client, admin, room, base_data["tenant_id"], "2026-07-01", "2027-06-30")
    r = client.post(f"/api/v1/leases/{a['id']}/checkout", headers=admin, json={"checkout_date": "2026-09-10"})
    assert r.status_code == 200, r.text
    other = _tenant(client, admin, "换租")
    r = client.post("/api/v1/leases", headers=admin, json=_lease_payload(room, other, "2026-09-05", "2027-09-04"))
    assert r.status_code == 400 and r.json()["error"] == "lease_overlap", r.text
    assert "2026-09-10" in r.json()["message"]
    # 同日换租（起租日 = 退租日）允许
    c = _sign(client, admin, room, other, "2026-09-10", "2027-09-09")
    assert c["status"] in ("active", "expiring")


@needs_frozen_today
def test_cancelled_lease_does_not_block_room(client, admin, base_data):
    """取消的合同（退租日 = 起租日前一天，从未入住）不占用房间。"""
    room = base_data["room1"]
    a = _sign(client, admin, room, base_data["tenant_id"], "2026-10-10", "2027-10-09")
    assert client.post(f"/api/v1/leases/{a['id']}/cancel", headers=admin).status_code == 200
    other = _tenant(client, admin, "取消后签")
    _sign(client, admin, room, other, "2026-10-10", "2027-10-09")


@pytest.mark.parametrize("start,end", [("0001-01-01", "0001-12-31"), ("1999-12-31", "2000-12-31"), ("2099-01-01", "2100-01-01")])
def test_sign_dates_out_of_range_422(client, admin, base_data, start, end):
    r = client.post("/api/v1/leases", headers=admin, json=_lease_payload(base_data["room1"], base_data["tenant_id"], start, end))
    assert r.status_code == 422, r.text
    assert "2000-01-01 ~ 2099-12-31" in r.json()["message"]
    # 没有落库，列表 / 工作台 / 自检照常
    assert client.get("/api/v1/leases", headers=admin).json()["data"]["total"] == 0
    assert client.get("/api/v1/dashboard/stats", headers=admin).status_code == 200
    assert client.get("/api/v1/system/invariants", headers=admin).status_code == 200


def test_renew_end_date_out_of_range_422(client, admin, base_data):
    lease = _sign(client, admin, base_data["room1"], base_data["tenant_id"], "2026-01-01", "2026-12-31")
    r = client.post(f"/api/v1/leases/{lease['id']}/renew", headers=admin, json={"end_date": "9999-12-31"})
    assert r.status_code == 422, r.text


def test_renew_legacy_lease_ending_at_max_date_is_not_500(client, admin, base_data):
    """存量合同结束日在范围上限：续约起租日 +1 天会越界，拒绝而不是 500。"""
    lease = _sign(client, admin, base_data["room1"], base_data["tenant_id"], "2026-01-01", "2099-12-31")
    r = client.post(f"/api/v1/leases/{lease['id']}/renew", headers=admin, json={"end_date": "2099-12-31"})
    assert r.status_code in (400, 422), r.text


def test_concurrent_signing_on_different_rooms_never_returns_500(client, admin, base_data):
    """4 个线程同时给 4 间不同的房签约（各自新租客）：互不冲突，全部 200。
    修复前每轮 2~3 个 1213 → 500（find_overlaps 的 S 间隙锁 × next_no 的 sys_sequence 行锁 × 插 lease）。"""
    def sign(room_id, name, phone):
        return client.post("/api/v1/leases", headers=admin, json={
            "room_id": room_id, "new_tenant": {"name": name, "phone": phone},
            "start_date": "2043-02-01", "end_date": "2043-12-31",
            "rent_price": "1000", "deposit": "0", "electric_deposit": "0",
        })

    signed = 0
    for rnd in range(4):
        rooms = [_room(client, admin, base_data, f"G2S{rnd}{i}") for i in range(4)]
        jobs = [("sign", sign, (r, f"并发签约{rnd}{i}", f"1370000{rnd}{i:03d}")) for i, r in enumerate(rooms)]
        results = _concurrent(jobs)
        assert not _bad(results), _bad(results)
        signed += len(results)
    db = SessionLocal()
    try:
        assert db.query(Lease).filter(Lease.start_date == date(2043, 2, 1)).count() == signed
        # 合同号不重复（取号与插入都在锁内）
        nos = [n for (n,) in db.query(Lease.lease_no).all()]
        assert len(nos) == len(set(nos))
    finally:
        db.close()
    _invariants_ok(client, admin)


def test_concurrent_signing_same_room_still_one_wins_with_overlap_400(client, admin, base_data):
    """串行化不改变冲突语义：同一间房同时签两份，一份 200、一份 400 lease_overlap，不是 500。"""
    room = _room(client, admin, base_data, "G2SAME")
    t1, t2 = _tenant(client, admin, "同房甲"), _tenant(client, admin, "同房乙")

    def sign(tenant_id):
        return client.post("/api/v1/leases", headers=admin,
                           json=_lease_payload(room, tenant_id, "2044-01-01", "2044-12-31"))

    results = _concurrent([("a", sign, (t1,)), ("b", sign, (t2,))])
    codes = sorted(r.status_code for _, r in results)
    assert codes == [200, 400], [(r.status_code, r.text[:160]) for _, r in results]
    loser = next(r for _, r in results if r.status_code == 400)
    assert loser.json()["error"] == "lease_overlap"


@pytest.mark.usefixtures("frozen_day_0929")
def test_concurrent_renewals_with_generate_never_return_500(client, admin, base_data):
    """3 份不相干合同同时续约，同时还有 2 个出账请求：全部 200，每份合同恰好一份接续合同。"""
    for rnd in range(3):
        leases = []
        for i in range(3):
            room = _room(client, admin, base_data, f"G2R{rnd}{i}")
            tenant = _tenant(client, admin, f"并发续约{rnd}{i}")
            lease = _sign(client, admin, room, tenant, "2026-09-01", "2026-12-31")
            assert lease["status"] == "active"
            leases.append(lease)

        def renew(lease_id):
            return client.post(f"/api/v1/leases/{lease_id}/renew", headers=admin, json={"end_date": "2027-06-30"})

        def generate(period):
            return client.post("/api/v1/bills/generate", headers=admin, json={"period": period})

        jobs = [("renew", renew, (l["id"],)) for l in leases]
        jobs += [("generate", generate, (period,)) for period in ("2026-09", "2026-10")]
        results = _concurrent(jobs)
        assert not _bad(results), _bad(results)
        db = SessionLocal()
        try:
            for lease in leases:
                assert db.query(Lease).filter(
                    Lease.room_id == lease["room_id"], Lease.start_date == date(2027, 1, 1)
                ).count() == 1
        finally:
            db.close()
    _invariants_ok(client, admin)


def test_concurrent_import_and_page_signing_never_return_500(client, admin, base_data):
    """Excel 合同导入（整批持锁）与页面签约同时进行：都 200，导入行与页面签约各自成功。"""
    rooms = [_room(client, admin, base_data, f"G2I{i}") for i in range(4)]
    tenants = [_tenant(client, admin, f"导入并发{i}") for i in range(4)]
    db = SessionLocal()
    try:
        phones = {t.id: t.phone for t in db.query(Tenant).filter(Tenant.id.in_(tenants))}
    finally:
        db.close()
    buf = _xlsx({"合同": _lease_rows([
        ["测试小院", f"G2I{i}", f"导入并发{i}", phones[tenants[i]], "2046-01-01", "2046-12-31", "1000", "0", "月付", "1", "", "0"]
        for i in (0, 1)
    ])})

    def do_import():
        return _upload(client, admin, "leases", buf, dry_run=False)

    def sign(i):
        return client.post("/api/v1/leases", headers=admin,
                           json=_lease_payload(rooms[i], tenants[i], "2046-01-01", "2046-12-31"))

    results = _concurrent([("import", do_import, ()), ("sign", sign, (2,)), ("sign", sign, (3,))])
    assert not _bad(results), _bad(results)
    report = next(r for name, r in results if name == "import").json()["data"]
    assert report["summary"]["imported"] == 2 and report["summary"]["failed"] == 0, report


@pytest.mark.parametrize("rent", ["0.004", "0.001", "1e-999"])
def test_sign_rent_rounding_to_zero_is_rejected(client, admin, base_data, rent):
    r = client.post("/api/v1/leases", headers=admin, json=_lease_payload(
        base_data["room1"], base_data["tenant_id"], "2040-01-01", "2040-12-31", rent_price=rent))
    assert r.status_code == 422, r.text
    assert "大于 0" in r.json()["message"]
    db = SessionLocal()
    try:
        assert db.query(Lease).filter(Lease.room_id == base_data["room1"]).count() == 0
    finally:
        db.close()


def test_sign_rent_half_cent_rounds_up_to_one_cent(client, admin, base_data):
    lease = _sign(client, admin, base_data["room1"], base_data["tenant_id"], "2040-01-01", "2040-12-31",
                  rent_price="0.005")
    assert lease["rent_price"] == 0.01


def test_renew_rent_rounding_to_zero_is_rejected(client, admin, base_data):
    a = _sign(client, admin, base_data["room1"], base_data["tenant_id"], "2040-01-01", "2040-06-30")
    r = client.post(f"/api/v1/leases/{a['id']}/renew", headers=admin,
                    json={"end_date": "2040-12-31", "rent_price": "0.004"})
    assert r.status_code == 422, r.text
    db = SessionLocal()
    try:
        assert db.query(Lease).filter(Lease.room_id == base_data["room1"]).count() == 1
    finally:
        db.close()


def test_create_lease_owner_rejects_rent_rounding_to_zero(client, base_data):
    """签约所有者的兜底：绕过 schemas 直接调 create_lease 也拦（导入的行级错误靠它的 AppError）。"""
    db = SessionLocal()
    try:
        room, tenant = db.get(Room, base_data["room1"]), db.get(Tenant, base_data["tenant_id"])
        with pytest.raises(AppError) as exc:
            lease_creation.create_lease(
                db, room=room, tenant=tenant, start_date=date(2040, 1, 1), end_date=date(2040, 12, 31),
                rent_price=Decimal("0.004"), electric_deposit=Decimal("0"),
            )
        assert exc.value.status_code == 422 and exc.value.error == "amount_invalid"
        db.rollback()
    finally:
        db.close()


@pytest.mark.parametrize("deposit", ["1000"])
def test_renew_without_increase_still_inherits(client, admin, base_data, deposit):
    a = _lease_a1(client, admin, base_data["room2"], base_data["tenant_id"], date(2026, 1, 1), date(2026, 9, 15), deposit=deposit)
    r = client.post(f"{API}/leases/{a['id']}/renew", headers=admin, json={"end_date": "2027-09-15"})
    b = r.json()["data"]
    assert not [x for x in bills_of(client, admin, b["id"]) if x["type"] == "deposit"]
    s = _checkout(client, admin, b["id"])
    assert s["deposit"] == 1000.0


@pytest.mark.usefixtures("frozen_day_0929")
def test_renew_rejects_overlap_with_other_tenants_booking(client, admin, base_data):
    room, x = base_data["room1"], base_data["tenant_id"]
    y = _tenant_a2(client, admin, "李四", "13800000002")
    _lease_a2(client, admin, room, y, date(2026, 11, 1), date(2027, 10, 31), deposit="0")
    lx = _lease_a2(client, admin, room, x, date(2026, 9, 1), date(2026, 10, 31), deposit="0")
    r = client.post(f"{API}/leases/{lx['id']}/renew", headers=admin, json={"end_date": "2027-03-31"})
    assert r.status_code == 400 and r.json()["error"] == "lease_overlap", r.text
    live = [l for l in client.get(f"{API}/leases", headers=admin, params={"room_id": room}).json()["data"]["items"]
            if l["status"] != "terminated"]
    assert len(live) == 2, "被拒的续约不能留下合同"


@pytest.mark.usefixtures("frozen_day_0929")
def test_concurrent_renew_creates_single_successor(client, admin, base_data):
    lease = _lease_a2(client, admin, base_data["room1"], base_data["tenant_id"], date(2026, 9, 1), date(2026, 12, 31), deposit="0")
    codes = []
    barrier = threading.Barrier(4)

    def worker():
        c = TestClient(app, raise_server_exceptions=False)
        barrier.wait(timeout=5)
        codes.append(c.post(f"{API}/leases/{lease['id']}/renew", headers=admin, json={"end_date": "2027-12-31"}).status_code)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    items = client.get(f"{API}/leases", headers=admin, params={"room_id": base_data["room1"]}).json()["data"]["items"]
    successors = [i for i in items if i["start_date"] == "2027-01-01"]
    assert len(successors) == 1, f"并发续约只能成一份：codes={codes}"
    assert sorted(codes) == [200, 400, 400, 400], codes


@pytest.mark.usefixtures("frozen_day_0929")
def test_cancel_pending_voids_rent_bills(client, admin, base_data):
    lease = _lease_a2(client, admin, base_data["room2"], base_data["tenant_id"], date(2026, 10, 15), date(2027, 10, 14))
    assert lease["status"] == "pending"
    assert _gen(client, admin, "2026-10")["created_count"] == 1
    r = client.post(f"{API}/leases/{lease['id']}/cancel", headers=admin)
    assert r.status_code == 200, r.text
    assert all(b["status"] == "voided" for b in _rent(client, admin, lease["id"], live=False))
    with travel_to(date(2026, 11, 5)):
        od = client.get(f"{API}/bills", headers=admin, params={"status": "overdue", "lease_id": lease["id"]}).json()["data"]
        assert od["items"] == []
        inv = client.get(f"{API}/system/invariants", headers=admin).json()["data"]
        assert inv["ok"], [c for c in inv["checks"] if not c["ok"]]
    # 押金已收 1000：退款单全额退押金
    refund = [b for b in bills_of(client, admin, lease["id"]) if b["type"] == "deposit_refund"]
    assert [b["amount_due"] for b in refund] == [1000.0]


@pytest.mark.usefixtures("frozen_day_0929")
def test_cancel_pending_splits_refund_over_money_max(client, admin, base_data):
    """取消合同的应退 = 已收押金 + 已收租金（多缴），超过金额列上限时与退租一样拆单（U-23）。
    以前取消合同自己开一张退还单，漏了拆单：DataError 500，合同永远取消不了。"""
    top = "99999999.99"
    lease = _lease_a2(client, admin, base_data["room2"], base_data["tenant_id"], date(2026, 10, 15), date(2027, 10, 14),
                      rent=top, deposit=top)
    assert _gen(client, admin, "2026-10")["created_count"] == 1
    rent = _rent(client, admin, lease["id"])[0]
    pay_off(client, admin, rent["id"], str(rent["amount_due"]))
    r = client.post(f"{API}/leases/{lease['id']}/cancel", headers=admin)
    assert r.status_code == 200, r.text
    refund = [b for b in bills_of(client, admin, lease["id"]) if b["type"] == "deposit_refund"]
    assert sorted(b["amount_due"] for b in refund) == sorted([99999999.99, rent["amount_due"]])
    _invariants_ok(client, admin)


@pytest.mark.usefixtures("frozen_day_0929")
def test_renew_one_day_after_end_is_400(client, admin, base_data):
    lease = _lease_a2(client, admin, base_data["room1"], base_data["tenant_id"], date(2026, 9, 1), date(2026, 12, 31), deposit="0")
    r = client.post(f"{API}/leases/{lease['id']}/renew", headers=admin, json={"end_date": "2027-01-01"})
    assert r.status_code == 400 and r.json()["error"] == "renew_date_invalid", r.text


@pytest.mark.usefixtures("frozen_day_0929")
def test_renew_into_past_uses_owner_initial_status(client, admin, base_data):
    lease = _lease_a2(client, admin, base_data["room1"], base_data["tenant_id"], date(2026, 5, 1), date(2026, 6, 30), deposit="0")
    assert lease["status"] == "expired"
    r = client.post(f"{API}/leases/{lease['id']}/renew", headers=admin, json={"end_date": "2026-08-31"})
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "expired", "续到已过去的日期，新合同一出生就是到期待退租"
    old = client.get(f"{API}/leases/{lease['id']}", headers=admin).json()["data"]
    assert old["status"] == "terminated"
