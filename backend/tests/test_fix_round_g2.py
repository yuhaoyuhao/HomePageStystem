"""修复轮 G2：T1u 第二轮的 BUG-NEW-01 / BUG-NEW-02 与「待确认」1、3。

- BUG-NEW-01（P2）：不同房间 / 不同合同的签约、续约同时提交 → InnoDB 死锁 1213 → 500。
  修法：写合同的入口（签约、续约、取消、退租、合同导入、补开电费押金、出账）都进
  `lease_lifecycle.lease_write_lock`，外层 `run_lease_write` 兜 1213 / 1205 有限次重试。
- BUG-NEW-02（P3）：月租 0.004 先判 > 0 再舍入 → 签出月租 0.00 的合同。口径收在
  `charges.positive_q2`（先按分舍入再判 > 0），签约 / 续约 / 导入 / 手工开单共用。
- 待确认 1：超期补续约降租时，部分收款单已收 > 新应收 → 应收落到新公平值、结清，
  多缴记 `detail.overpaid_out`，退租结算时并入退还（A-05，`deposit_settlement.pending_overpaid`）。
- 待确认 3：Excel 导入按院落名匹配，同名院落有多个时报行级错误，不静默挂到先建的那个。

每条用例断言**正确期望**，金额在注释里手算。接口用例按 TEST_TODAY=2026-09-29 编排的加了跳过标记。
"""
import threading
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from conftest import FROZEN_TODAY
from tests.test_fix_round_f3 import (
    _generate, _invariants_ok, _lease_payload, _pay, _rent_bills, _room, _sign, _tenant,
)
from tests.test_imports import _lease_rows, _room_rows, _upload, _xlsx

from app.core.database import SessionLocal, engine
from app.core.errors import AppError
from app.domain.charges import positive_q2
from app.models.models import Courtyard, Lease, Room, Tenant
from app.services import lease_creation, lease_lifecycle

needs_frozen_today = pytest.mark.skipif(
    FROZEN_TODAY != date(2026, 9, 29), reason="算例按 TEST_TODAY=2026-09-29 编排"
)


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


# ======================================================== BUG-NEW-01：并发签约 / 续约不 500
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


def test_concurrent_renewals_with_generate_never_return_500(client, admin, base_data):
    """3 份不相干合同同时续约，同时还有 2 个出账请求：全部 200，每份合同恰好一份接续合同。"""
    for rnd in range(3):
        y = 2045 + rnd
        leases = []
        for i in range(3):
            room = _room(client, admin, base_data, f"G2R{rnd}{i}")
            tenant = _tenant(client, admin, f"并发续约{rnd}{i}")
            leases.append(_sign(client, admin, room, tenant, f"{y}-01-01", f"{y}-12-31"))

        def renew(lease_id):
            return client.post(f"/api/v1/leases/{lease_id}/renew", headers=admin, json={"end_date": f"{y + 1}-06-30"})

        def generate(period):
            return client.post("/api/v1/bills/generate", headers=admin, json={"period": period})

        jobs = [("renew", renew, (l["id"],)) for l in leases]
        jobs += [("generate", generate, (f"{y}-{m:02d}",)) for m in (1, 2)]
        results = _concurrent(jobs)
        assert not _bad(results), _bad(results)
        db = SessionLocal()
        try:
            for lease in leases:
                assert db.query(Lease).filter(
                    Lease.room_id == lease["room_id"], Lease.start_date == date(y + 1, 1, 1)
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


def test_run_lease_write_retries_deadlock_victim_then_succeeds(client):
    """锁外兜底：work 第一次被选为 1213 牺牲者 → 回滚重来，第二次成功；非锁冲突的错误照常抛出。"""
    class _Orig(Exception):
        pass

    def deadlock(code):
        return OperationalError("stmt", {}, _Orig(code, "Deadlock found"))

    db = SessionLocal()
    try:
        calls = []

        def flaky():
            calls.append(1)
            if len(calls) == 1:
                raise deadlock(1213)
            return "ok"

        assert lease_lifecycle.run_lease_write(db, flaky) == "ok" and len(calls) == 2

        calls.clear()

        def always():
            calls.append(1)
            raise deadlock(1205)

        with pytest.raises(OperationalError):
            lease_lifecycle.run_lease_write(db, always)
        assert len(calls) == lease_lifecycle.WRITE_ATTEMPTS  # 有限次，不无限重试

        calls.clear()

        def other_error():
            calls.append(1)
            raise deadlock(1054)  # 不是锁冲突：不重试

        with pytest.raises(OperationalError):
            lease_lifecycle.run_lease_write(db, other_error)
        assert len(calls) == 1
    finally:
        db.close()


def test_run_lease_write_is_reentrant(client):
    """嵌套调用（退租路由里再强制推进状态）不自己等自己：内层直接执行。"""
    db = SessionLocal()
    try:
        assert lease_lifecycle.run_lease_write(db, lambda: lease_lifecycle.run_lease_write(db, lambda: 42)) == 42
    finally:
        db.close()


def test_signing_while_lock_held_elsewhere_is_409_not_500(client, admin, base_data, monkeypatch):
    """另一条连接占着合同写入锁（长时间的出账 / 导入）：等锁超时返回 409 lease_write_busy，不挂死、不 500。"""
    monkeypatch.setattr(lease_lifecycle, "LOCK_TIMEOUT_SECONDS", 1)
    name = f"rental:{engine.url.database}:lease_write"[:64]
    with engine.connect() as holder:
        assert holder.execute(text("SELECT GET_LOCK(:n, 0)"), {"n": name}).scalar() == 1
        try:
            r = client.post("/api/v1/leases", headers=admin, json=_lease_payload(
                base_data["room1"], base_data["tenant_id"], "2047-01-01", "2047-12-31"))
        finally:
            holder.execute(text("SELECT RELEASE_LOCK(:n)"), {"n": name})
    assert r.status_code == 409 and r.json()["error"] == "lease_write_busy", r.text
    # 锁释放后照常签约
    _sign(client, admin, base_data["room1"], base_data["tenant_id"], "2047-01-01", "2047-12-31")


# ======================================================== BUG-NEW-02：先舍入到分再判 > 0
@pytest.mark.parametrize("raw, expected", [
    ("0.004", None), ("0.001", None), ("1e-999", None), ("0", None), ("-0.004", None), ("-1", None),
    ("0.005", Decimal("0.01")), ("0.01", Decimal("0.01")), ("1000.004", Decimal("1000.00")),
])
def test_positive_q2_rounds_to_cents_before_checking(raw, expected):
    assert positive_q2(Decimal(raw)) == expected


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


def test_import_rent_rounding_to_zero_is_row_level_error(client, admin, base_data):
    db = SessionLocal()
    try:
        phone = db.get(Tenant, base_data["tenant_id"]).phone
    finally:
        db.close()
    buf = _xlsx({"合同": _lease_rows([
        ["测试小院", "101", "张三", phone, "2040-01-01", "2040-12-31", "0.004", "0", "月付", "1", "", "0"],
    ])})
    report = _upload(client, admin, "leases", buf, dry_run=True).json()["data"]
    row = report["rows"][0]
    assert row["status"] == "failed", report
    assert any(e["field"].startswith("月租") and "大于 0" in e["message"] for e in row["errors"]), row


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


# ======================================================== 待确认 1：降租承接的部分收款单
def _overstay_partial_then_renew(client, admin, base_data, paid, new_rent):
    """A 3/1~6/30 月租 1000 到期未退，出 3~9 月（7/8/9 为超期整月单），7 月只收 `paid`，再续约到 2027-06-30。"""
    room = _room(client, admin, base_data, "G2OV")
    tenant = _tenant(client, admin, "降租承接")
    a = _sign(client, admin, room, tenant, "2026-03-01", "2026-06-30")
    for m in range(3, 10):
        _generate(client, admin, f"2026-{m:02d}")
    a_rent = {b["period"]: b for b in _rent_bills(client, admin, a["id"])}
    _pay(client, admin, a_rent["2026-07"]["id"], paid)
    r = client.post(f"/api/v1/leases/{a['id']}/renew", headers=admin,
                    json={"end_date": "2027-06-30", "rent_price": new_rent})
    assert r.status_code == 200, r.text
    b = r.json()["data"]
    return a, b, {x["period"]: x for x in _rent_bills(client, admin, b["id"])}


@needs_frozen_today
def test_overstay_renew_rent_cut_below_partial_received_records_overpaid(client, admin, base_data):
    """7 月原应收 1000、已收 950，续约降到 900：不 floor（ADR-0005）——应收 900、结清，
    多缴 950 − 900 = 50.00 记 overpaid_out，备注写「续约降租后多缴 50.00，退租结算时随押金退还或抵欠缴」（A-05）。"""
    _a, b, got = _overstay_partial_then_renew(client, admin, base_data, "950", "900")
    jul = got["2026-07"]
    assert (jul["amount_due"], jul["amount_received"], jul["status"]) == (900.0, 950.0, "paid")
    assert jul["detail"]["rent"] == 900.0 and jul["detail"]["overpaid_out"] == 50.0
    assert "续约降租后多缴 50.00，退租结算时随押金退还或抵欠缴" in jul["remark"]
    assert "低于已收" not in jul["remark"]  # 不再是「金额未改」那条备注
    # 已结清：不进欠缴与逾期
    detail = client.get(f"/api/v1/leases/{b['id']}", headers=admin).json()["data"]
    assert detail["unpaid_amount"] == 900.0 + 900.0  # 只剩 8、9 月各 900
    # 账期口径实收 least(950, 900) = 900，经营已收不超过经营应收
    summary = client.get("/api/v1/bills", headers=admin, params={
        "lease_id": b["id"], "period": "2026-07"}).json()["data"]["summary"]
    assert (summary["income_due"], summary["income_received"], summary["income_remaining"]) == (900.0, 900.0, 0.0)
    # 自检：未退租合同「已收 > 应收」只在超出额 ≤ overpaid_out 时放行
    _invariants_ok(client, admin)


@needs_frozen_today
def test_overstay_renew_rent_cut_not_below_partial_received_just_reprices(client, admin, base_data):
    """7 月已收 850 ≤ 新应收 900：正常改额、仍部分收款（欠 50），不记多缴。"""
    _a, _b, got = _overstay_partial_then_renew(client, admin, base_data, "850", "900")
    jul = got["2026-07"]
    assert (jul["amount_due"], jul["amount_received"], jul["status"]) == (900.0, 850.0, "partial")
    assert "overpaid_out" not in (jul["detail"] or {})
    _invariants_ok(client, admin)


@needs_frozen_today
def test_overstay_renew_rent_cut_equal_to_partial_received_settles(client, admin, base_data):
    """已收 900 = 新应收 900：改额后结清，没有多缴。"""
    _a, _b, got = _overstay_partial_then_renew(client, admin, base_data, "900", "900")
    jul = got["2026-07"]
    assert (jul["amount_due"], jul["status"]) == (900.0, "paid")
    assert "overpaid_out" not in (jul["detail"] or {})
    _invariants_ok(client, admin)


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


# ======================================================== 待确认 3：同名院落导入歧义
def _second_courtyard_same_name(client, admin, base_data):
    """再建一个同名「测试小院」，里面也有 101。"""
    r = client.post("/api/v1/courtyards", headers=admin, json={"name": "测试小院", "address": "别处"})
    assert r.status_code == 200, r.text
    cid = r.json()["data"]["id"]
    r = client.post("/api/v1/rooms", headers=admin, json={"courtyard_id": cid, "room_no": "101", "rent_price": "900"})
    assert r.status_code == 200, r.text
    return cid


def test_lease_import_with_duplicate_courtyard_name_is_row_error(client, admin, base_data):
    _second_courtyard_same_name(client, admin, base_data)
    db = SessionLocal()
    try:
        phone = db.get(Tenant, base_data["tenant_id"]).phone
    finally:
        db.close()
    buf = _xlsx({"合同": _lease_rows([
        ["测试小院", "101", "张三", phone, "2040-01-01", "2040-12-31", "1000", "0", "月付", "1", "", "0"],
    ])})
    for dry_run in (True, False):
        buf.seek(0)
        report = _upload(client, admin, "leases", buf, dry_run=dry_run).json()["data"]
        row = report["rows"][0]
        assert row["status"] == "failed", report
        assert any(e["field"] == "院落名称" and "重复" in e["message"] and "改名" in e["message"]
                   for e in row["errors"]), row
    db = SessionLocal()
    try:
        assert db.query(Lease).count() == 0  # 没有静默挂到先建的那间 101
    finally:
        db.close()


def test_room_import_with_duplicate_courtyard_name_is_row_error(client, admin, base_data):
    _second_courtyard_same_name(client, admin, base_data)
    buf = _xlsx({"房源": _room_rows("测试小院", [["测试小院", "301", "1000", "", "", "", "", ""]])})
    report = _upload(client, admin, "rooms", buf, dry_run=True).json()["data"]
    row = report["rows"][0]
    assert row["status"] == "failed" and any("重复" in e["message"] for e in row["errors"]), row


def test_lease_import_unique_courtyard_name_still_matches(client, admin, base_data):
    """对照：院落名唯一时照常按「院落名 + 房间号」匹配。"""
    db = SessionLocal()
    try:
        phone = db.get(Tenant, base_data["tenant_id"]).phone
        assert db.query(Courtyard).filter(Courtyard.name == "测试小院").count() == 1
    finally:
        db.close()
    buf = _xlsx({"合同": _lease_rows([
        ["测试小院", "101", "张三", phone, "2040-01-01", "2040-12-31", "1000", "0", "月付", "1", "", "0"],
    ])})
    report = _upload(client, admin, "leases", buf, dry_run=False).json()["data"]
    assert report["summary"]["imported"] == 1, report
    db = SessionLocal()
    try:
        assert db.query(Lease).filter(Lease.room_id == base_data["room1"]).count() == 1
    finally:
        db.close()
