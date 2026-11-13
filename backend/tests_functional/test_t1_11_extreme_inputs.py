"""T1-11：极端入参与日期 / 账期合理范围（2000-01-01 ~ 2099-12-31，U-12 / U-13 / U-24）——不得 500，更不得把库「毒化」。

占用数据：自建房间 `T1-xxxx`；不碰 SC 场景。

第二轮变化：上一轮 6 个 xfail（BUG-01 账期 0000-01 的 4 个入口、BUG-12 `PUT /config` 1e999、BUG-11 起租日 0001-01-01
毒化列表/工作台/自检）全部去掉 xfail，按修复后的规则断言 4xx；新增范围边界：下界 2000-01-01、上界 2099-12-31 可签，
1999-12-31 / 2100-01-01 → 422（中文提示带范围），续约到 2100 年、原合同结束日在上界时续约都是 4xx 而不是 500。
「毒化」用例保留了兜底清理（万一又建出 0001 年的合同，用 SQL 把它删掉，免得后面的列表/自检全部 500）。
"""
from datetime import date

import pytest

from t1_helpers import assert_invariants_green, env, money, per

RANGE_MSG = "2000-01-01 ~ 2099-12-31"


def _is_client_error(r) -> bool:
    return r.status in (400, 404, 422)


# ------------------------------------------------------------------ 账期 0000-xx（原 BUG-01，U-13）
def test_meter_reading_billing_month_year_0000(env):
    room = env.room()
    r = env.reading(room["id"], "10", "2040-01-10", period="0000-01")
    assert r.status == 422, f"实际 {r.status} {r.error}"


def test_meter_batch_period_year_0000(env):
    room = env.room()
    r = env.post("/meter-readings/batch", json={"period": "0000-01", "items": [
        {"room_id": room["id"], "meter_type": "electric", "reading": "1"}]})
    assert r.status == 422, f"实际 {r.status} {r.error}"


def test_water_batch_period_year_0000(env):
    y = env.next_year()
    lease = env.lease(date(y, 1, 1), date(y, 12, 31), "1000")
    r = env.post("/water-charges/batch", json={"period": "0000-01", "items": [{"lease_id": lease["id"], "adults": 1}]})
    assert r.status == 422, f"实际 {r.status} {r.error}"


@pytest.mark.parametrize("p", ["0000-01", "1999-12", "2100-01"])
def test_meter_sheet_period_out_of_range(env, p):
    r = env.get("/meter-readings/sheet", params={"period": p})
    assert _is_client_error(r), f"实际 {r.status} {r.error}"


def test_config_water_price_huge_exponent_is_400_not_500(env):
    """原 BUG-12（U-19）：PUT /config 水费单价 1e999 → 400（金额范围），不是 500。"""
    r = env.set_config(water_fee_per_adult="1e999")
    try:
        assert r.status == 400, f"实际 {r.status} {r.error}"
    finally:
        env.set_config(water_fee_per_adult="15", water_fee_per_child="5")
    assert money(env.ok("GET", "/config")["water_fee_per_adult"]["value"]) == money("15")


@pytest.mark.parametrize("value", ["1e999", "-1e999", "1e-999", "Infinity", "-Infinity", "sNaN"])
def test_config_water_price_exotic_decimals_are_client_errors(env, value):
    try:
        r = env.set_config(water_fee_per_child=value)
        assert r.status in (400, 422), f"{value!r} → {r.status} {r.error}"
    finally:
        env.set_config(water_fee_per_adult="15", water_fee_per_child="5")


def test_filters_with_period_year_0000_are_harmless(env):
    """账期筛选传 0000-01：接口只能返回空结果或固定的 422，不能把非法条件当成正常查询。"""
    for path in ("/bills", "/meter-readings", "/water-charges"):
        r = env.get(path, params={"period": "0000-01"})
        assert r.status in (200, 422), (path, r.status)
        if r.status == 200:
            payload = r.data
            if isinstance(payload, dict):
                assert payload["items"] == [] and payload["total"] == 0, (path, payload)
            else:
                assert payload == [], (path, payload)


# ------------------------------------------------------------------ 账期范围（抄表 / 水费入口）
@pytest.mark.parametrize("p", ["1999-12", "2100-01", "1900-06", "3000-01"])
def test_meter_and_water_entries_reject_period_out_of_range(env, p):
    y = env.next_year()
    room = env.room()
    lease = env.lease(date(y, 1, 1), date(y, 12, 31), "1000", room=room)
    assert env.reading(room["id"], "10", f"{y}-01-10", period=p).status == 422
    assert env.post("/meter-readings/batch", json={"period": p, "items": [
        {"room_id": room["id"], "meter_type": "electric", "reading": "1", "reading_date": f"{y}-01-10"}]}).status == 422
    assert env.post("/water-charges/batch", json={"period": p, "items": [{"lease_id": lease["id"], "adults": 1}]}).status == 422
    assert env.readings(room["id"]) == [] and env.water_rec(lease["id"]) is None


@pytest.mark.parametrize("d", ["1999-12-31", "2100-01-01", "0001-01-01", "9999-12-31"])
def test_meter_reading_date_out_of_range_is_422(env, d):
    room = env.room()
    r = env.post("/meter-readings", json={"room_id": room["id"], "meter_type": "electric", "reading": "1", "reading_date": d,
                                         "billing_month": "2040-01"})
    assert r.status == 422 and RANGE_MSG in (r.message or ""), repr(r)


# ------------------------------------------------------------------ 合同日期范围（U-12 / U-24）
@pytest.mark.parametrize("start,end", [
    (date(1999, 12, 31), date(2000, 12, 31)),
    (date(2099, 1, 1), date(2100, 1, 1)),
    (date(1, 1, 1), date(1, 12, 31)),
    (date(9999, 1, 1), date(9999, 12, 31)),
], ids=["start-1999", "end-2100", "0001", "9999"])
def test_sign_lease_dates_out_of_range_are_422_and_not_persisted(env, start, end):
    room = env.room()
    r = env.lease_req(room["id"], start, end, "1000", deposit="1000")
    assert r.status == 422 and RANGE_MSG in (r.message or ""), repr(r)
    assert [x for x in env.ok("GET", "/leases", params={"room_id": room["id"]})["items"] if x["room_id"] == room["id"]] == []


def test_sign_date_out_of_range_is_422(env):
    y = env.next_year()
    room = env.room()
    r = env.lease_req(room["id"], date(y, 1, 1), date(y, 12, 31), "1000", sign_date="1999-12-31")
    assert r.status == 422 and RANGE_MSG in (r.message or ""), repr(r)


def test_sign_lease_at_range_upper_bound_is_accepted(env):
    lease = env.lease(date(2099, 12, 1), date(2099, 12, 31), "1000")
    assert lease["end_date"] == "2099-12-31" and lease["status"] == "pending"
    # 原合同结束日已在上界：续约 + 1 天会越界 → 4xx（原 9999-12-31 续约 500，U-24）
    r = env.renew(lease["id"], date(2099, 12, 31))
    assert _is_client_error(r), repr(r)
    r = env.renew(lease["id"], date(2100, 6, 30))
    assert r.status == 422, repr(r)
    assert env.ok("GET", "/leases", params={"page_size": 5}) is not None


def test_renew_end_date_beyond_range_is_422(env):
    y = env.next_year()
    lease = env.lease(date(y, 1, 1), date(y, 6, 30), "1000")
    r = env.renew(lease["id"], date(2100, 1, 1))
    assert r.status == 422 and RANGE_MSG in (r.message or ""), repr(r)
    assert env.renew(lease["id"], date(2099, 12, 31)).status == 200  # 续到上界可以


def test_sign_lease_at_range_lower_bound_is_accepted(env):
    """下界 2000-01-01 可签（历史合同补录）。签完马上退租结算（不然到期未退的合同会在之后每次全局出账都出一张超期单），
    结算单 2000-01 整月 1000 收清。"""
    room = env.room()
    lease = env.lease(date(2000, 1, 1), date(2000, 1, 31), "1000", room=room)
    assert lease["start_date"] == "2000-01-01"
    r = env.post(f"/leases/{lease['id']}/checkout", json={"checkout_date": "2000-01-31"})
    assert r.status == 200, repr(r)
    assert money(r.data["prorated_rent"]) == money("1000")
    bills = [b for b in env.bills(lease["id"]) if b["type"] == "rent"]
    assert [(b["period"], money(b["amount_due"])) for b in bills] == [("2000-01", money("1000"))]
    assert env.pay(bills[0]["id"], "1000").status == 200
    assert env.ok("GET", f"/leases/{lease['id']}")["status"] == "terminated"
    assert_invariants_green(env, "下界合同")


# ------------------------------------------------------------------ 起租日 0001-01-01（原 BUG-11）
def _purge_min_date_leases() -> int:
    """兜底：直接 SQL 清掉 0001 年合同及其房间/租客（本代理自己的测试库）。返回清掉的条数（期望 0）。"""
    from sqlalchemy import text

    from app.core.database import SessionLocal

    db = SessionLocal()
    try:
        rows = db.execute(text("SELECT l.id, l.room_id, l.tenant_id, r.room_no FROM lease l JOIN room r ON r.id = l.room_id "
                               "WHERE l.start_date < '1000-01-01'")).all()
        for lid, rid, tid, room_no in rows:
            assert str(room_no).startswith("T1-"), f"拒绝清理非 T1 房间 {room_no}"
            db.execute(text("DELETE FROM payment_record WHERE bill_id IN (SELECT id FROM bill WHERE lease_id = :l)"), {"l": lid})
            db.execute(text("DELETE FROM bill WHERE lease_id = :l"), {"l": lid})
            db.execute(text("DELETE FROM lease WHERE id = :l"), {"l": lid})
            db.execute(text("DELETE FROM room WHERE id = :r"), {"r": rid})
            db.execute(text("DELETE FROM tenant WHERE id = :t"), {"t": tid})
        db.commit()
        return len(rows)
    finally:
        db.close()


def test_lease_starting_on_date_min_is_rejected_and_harmless(env):
    room = env.room()
    r = env.lease_req(room["id"], date(1, 1, 1), date(1, 12, 31), "1000")
    listing = env.get("/leases", params={"page_size": 5})
    dash = env.get("/dashboard/stats")
    inv = env.get("/system/invariants")
    purged = _purge_min_date_leases()
    assert r.status == 422, f"创建返回 {r.status}"
    assert purged == 0, "0001 年的合同不应落库"
    assert listing.status == 200 and dash.status == 200 and inv.status == 200, (
        f"创建后：GET /leases={listing.status} 工作台={dash.status} 自检={inv.status}")


def test_state_clean_after_extreme_inputs(env):
    assert env.get("/leases", params={"page_size": 5}).status == 200
    assert env.get("/dashboard/stats").status == 200
    assert_invariants_green(env, "极端入参之后")
