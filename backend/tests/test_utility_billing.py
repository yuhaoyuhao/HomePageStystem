"""抄表读数链、读数联动与锁定、承载单水电同步（所有者 `services/utility_billing`）。

按所有者模块归组（原先按修复轮次分散在 test_fix_round_* / test_review_fix_* / test_p*_fixes）。
"""
from decimal import Decimal

import pytest

from conftest import bills_of, pay_off, TODAY
from tests.lease_helpers import _generate, _invariants_ok, _room, _sign, _tenant, needs_frozen_today

API = "/api/v1"


def _sep_partial(client, h, base_data_old_water_price, received):
    room = base_data_old_water_price["room2"]
    lid = _lease(client, h, room, base_data_old_water_price["tenant_id"])
    for m, v in (("2026-08", "100"), ("2026-09", "200")):
        assert _read(client, h, room, m, v).status_code == 200
    client.post(f"{API}/bills/generate", headers=h, json={"period": "2026-09"})
    sep = _rent_bills(client, h, lid)["2026-09"]
    assert sep["amount_due"] == 1450
    pay_off(client, h, sep["id"], received)
    rid = _readings(client, h, room)["2026-09"]["id"]
    return sep, rid


def _read(client, h, room, month, value, mtype="electric"):
    return client.post(f"{API}/meter-readings", headers=h, json={
        "room_id": room, "meter_type": mtype, "reading": value,
        "billing_month": month, "reading_date": f"{month}-25",
    })


def _lease(client, h, room, tenant, start="2026-07-01", end="2027-06-30"):
    r = client.post(f"{API}/leases", headers=h, json={
        "room_id": room, "tenant_id": tenant, "start_date": start, "end_date": end,
        "rent_price": "1000", "deposit": "0", "payment_cycle": "monthly", "payment_day": 1,
    })
    assert r.status_code == 200, r.text
    return r.json()["data"]["id"]


@pytest.fixture()
def base_data_old_water_price(base_data, client, admin):
    """同 conftest.base_data，院落电价改成 4.50（原水价），金额断言沿用原数字。"""
    r = client.put(f"{API}/courtyards/{base_data['courtyard_id']}", headers=admin, json={
        "name": "测试小院", "address": "幸福路1号", "water_price": "4.50", "electric_price": "4.50"})
    assert r.status_code == 200, r.text
    return base_data


def _readings(client, h, room, mtype="electric") -> dict:
    items = client.get(f"{API}/meter-readings", headers=h, params={"room_id": room, "page_size": 100}).json()["data"]["items"]
    return {x["billing_month"]: x for x in items if x["meter_type"] == mtype}


def _rent_bills(client, h, lease_id) -> dict:
    return {b["period"]: b for b in bills_of(client, h, lease_id) if b["type"] == "rent" and b["status"] != "voided"}


def _readings_all(client, h, room):
    return client.get(f"{API}/meter-readings", headers=h, params={"room_id": room, "page_size": 100}).json()["data"]["items"]


def _turnover(client, h, base_data_old_water_price, pay_a=False):
    """A 8/1 起租、8 月读数 100；9/10 退租终读 110；C 9/11 入住。"""
    room = base_data_old_water_price["room2"]
    a = _lease(client, h, room, base_data_old_water_price["tenant_id"], start="2026-08-01", end="2027-07-31")
    assert client.post(f"{API}/meter-readings", headers=h, json={
        "room_id": room, "meter_type": "electric", "reading": "100",
        "billing_month": "2026-08", "reading_date": "2026-08-31"}).status_code == 200
    client.post(f"{API}/bills/generate", headers=h, json={"period": "2026-09"})
    s = client.post(f"{API}/leases/{a}/checkout", headers=h,
                    json={"checkout_date": "2026-09-10", "compensation": "0", "electric_reading": "110"})
    assert s.status_code == 200, s.text
    a_bill = _rent_bills(client, h, a)["2026-09"]
    assert a_bill["detail"]["electric"] == 45  # 10 度
    if pay_a:
        pay_off(client, h, a_bill["id"], a_bill["amount_due"])
    r = client.post(f"{API}/tenants", headers=h, json={"name": "李四", "phone": "13800000002", "id_card_no": "110101199002021234"})
    c = _lease(client, h, room, r.json()["data"]["id"], start="2026-09-11", end="2027-09-10")
    client.post(f"{API}/bills/generate", headers=h, json={"period": "2026-09"})
    return room, a, c, a_bill


def _setup_chain(client, h, base_data_old_water_price, months=("2026-07", "2026-08", "2026-09"), values=("90", "100", "150")):
    room = base_data_old_water_price["room2"]
    lid = _lease(client, h, room, base_data_old_water_price["tenant_id"])
    for p in months:
        assert client.post(f"{API}/bills/generate", headers=h, json={"period": p}).status_code == 200
    ids = {}
    for p, v in zip(months, values):
        r = _read(client, h, room, p, v)
        assert r.status_code == 200, r.text
        ids[p] = r.json()["data"]["id"]
    return room, lid, ids


@needs_frozen_today
def test_reading_that_pushes_carrier_over_limit_is_400(client, admin, base_data):
    room = _room(client, admin, base_data, "BIG2", rent="99999990", electric_price="1.50")
    _sign(client, admin, room, _tenant(client, admin, "大额2"), "2026-08-01", "2027-07-31", rent_price="99999990")
    r = client.post("/api/v1/meter-readings", headers=admin, json={
        "room_id": room, "meter_type": "electric", "reading": "0", "reading_date": "2026-07-31", "billing_month": "2026-07"})
    assert r.status_code == 200, r.text
    _generate(client, admin, "2026-08")
    r = client.post("/api/v1/meter-readings", headers=admin, json={
        "room_id": room, "meter_type": "electric", "reading": "100", "reading_date": "2026-08-31", "billing_month": "2026-08"})
    assert r.status_code == 400 and r.json()["error"] == "amount_over_limit", r.text
    _invariants_ok(client, admin)


@needs_frozen_today
def test_huge_usage_reading_is_400_not_500(client, admin, base_data):
    room = _room(client, admin, base_data, "HUGE", electric_price="1.50")
    _sign(client, admin, room, _tenant(client, admin, "跨度"), "2026-08-01", "2027-07-31")
    client.post("/api/v1/meter-readings", headers=admin, json={
        "room_id": room, "meter_type": "electric", "reading": "0", "reading_date": "2026-08-01", "billing_month": "2026-08"})
    r = client.post("/api/v1/meter-readings", headers=admin, json={
        "room_id": room, "meter_type": "electric", "reading": "70000000", "reading_date": "2026-09-28",
        "billing_month": "2026-09"})  # 7000 万度 × 1.5 = 1.05 亿 > 9999 万
    assert r.status_code == 400 and r.json()["error"] == "amount_over_limit", r.text


def test_reading_date_out_of_range_422(client, admin, base_data):
    r = client.post("/api/v1/meter-readings", headers=admin, json={
        "room_id": base_data["room1"], "meter_type": "electric", "reading": "1", "reading_date": "0001-01-01"})
    assert r.status_code == 422, r.text


@needs_frozen_today
def test_three_decimal_reading_is_quantized_before_amount(client, admin, base_data):
    room = _room(client, admin, base_data, "Q1", electric_price="1.20")
    _sign(client, admin, room, _tenant(client, admin, "小数"), "2026-08-01", "2027-07-31")
    client.post("/api/v1/meter-readings", headers=admin, json={
        "room_id": room, "meter_type": "electric", "reading": "100", "reading_date": "2026-08-31", "billing_month": "2026-08"})
    r = client.post("/api/v1/meter-readings", headers=admin, json={
        "room_id": room, "meter_type": "electric", "reading": "100.125", "reading_date": "2026-09-28", "billing_month": "2026-09"})
    assert r.status_code == 200, r.text
    rd = r.json()["data"]
    assert rd["reading"] == 100.13 and rd["usage_amount"] == 0.13
    # 金额 = 落库用量 × 单价 = 0.13 × 1.2 = 0.156 → 0.16（旧实现按 0.125 × 1.2 = 0.15）
    assert rd["amount"] == 0.16
    assert Decimal(str(rd["amount"])) == (Decimal("0.13") * Decimal("1.20")).quantize(Decimal("0.01"), "ROUND_HALF_UP")


@needs_frozen_today
def test_meter_sheet_lists_expired_overstay_lease(client, admin, base_data):
    """8/15 到期未退的合同在 9 月、10 月仍占用房间：抄表页要有这一行，否则超期月的水费永远漏收。"""
    room = _room(client, admin, base_data, "P103")
    a = _sign(client, admin, room, _tenant(client, admin, "超期抄表"), "2026-03-01", "2026-08-15")
    assert a["status"] == "expired"
    for period in ("2026-09", "2026-10"):
        rows = client.get("/api/v1/meter-readings/sheet", headers=admin, params={"period": period}).json()["data"]
        assert a["id"] in {row["lease_id"] for row in rows}, period


@needs_frozen_today
def test_meter_sheet_marks_partial_month_segments(client, admin, base_data):
    """抄表页每段标出是否满月：月中入住、本月内到期的段不满月（前端据此不按整月人数预填水费），
    整月在租与到期待退租（人还住着）的段满月。"""
    full = _sign(client, admin, _room(client, admin, base_data, "Q105"), _tenant(client, admin, "满月"), "2026-08-01", "2027-07-31")
    mid = _sign(client, admin, _room(client, admin, base_data, "Q106"), _tenant(client, admin, "月中入住"), "2026-09-15", "2027-09-14")
    ending = _sign(client, admin, _room(client, admin, base_data, "Q107"), _tenant(client, admin, "月内到期"), "2026-03-01", "2026-10-20")
    rows = {r["lease_id"]: r for r in client.get(f"{API}/meter-readings/sheet", headers=admin,
                                                   params={"period": "2026-09"}).json()["data"]}
    assert rows[full["id"]]["water"]["partial_month"] is False
    assert rows[mid["id"]]["water"]["partial_month"] is True
    rows_oct = {r["lease_id"]: r for r in client.get(f"{API}/meter-readings/sheet", headers=admin,
                                                       params={"period": "2026-10"}).json()["data"]}
    assert rows_oct[ending["id"]]["water"]["partial_month"] is True


@needs_frozen_today
def test_meter_warning_uses_previous_adjacent_period_and_batch_is_non_blocking(client, admin, base_data):
    """异常核对只参考同合同相邻账期的实际用量，保存仍成功并返回 warnings。"""
    room = _room(client, admin, base_data, "WARN101")
    lease = _lease(client, admin, room, base_data["tenant_id"])
    assert _read(client, admin, room, "2026-07", "90").status_code == 200
    assert _read(client, admin, room, "2026-08", "100").status_code == 200

    sheet = client.get(f"{API}/meter-readings/sheet", headers=admin, params={"period": "2026-09"})
    assert sheet.status_code == 200, sheet.text
    row = next(item for item in sheet.json()["data"] if item["lease_id"] == lease)
    context = row["electric"]["usage_warning_context"]
    assert context["previous_period"] == "2026-08"
    assert context["previous_usage"] == 10
    assert context["threshold"] == 30

    response = client.post(f"{API}/meter-readings/batch", headers=admin, json={
        "period": "2026-09",
        "items": [{"room_id": room, "lease_id": lease, "meter_type": "electric", "reading": "400", "reading_date": "2026-09-28"}],
    })
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["created"] == 1 and data["errors"] == []
    assert len(data["warnings"]) == 1
    warning = data["warnings"][0]
    assert warning["previous_period"] == "2026-08"
    assert warning["usage"] == 300
    assert "请再核对一次表盘" in warning["message"]

    zero_room = _room(client, admin, base_data, "WARN105")
    zero_lease = _lease(client, admin, zero_room, _tenant(client, admin, "零用量参考"))
    assert _read(client, admin, zero_room, "2026-07", "100").status_code == 200
    assert _read(client, admin, zero_room, "2026-08", "100").status_code == 200
    zero_sheet = client.get(f"{API}/meter-readings/sheet", headers=admin, params={"period": "2026-09"})
    zero_row = next(item for item in zero_sheet.json()["data"] if item["lease_id"] == zero_lease)
    zero_context = zero_row["electric"]["usage_warning_context"]
    assert zero_context["previous_usage"] == 0 and zero_context["threshold"] is None
    zero_response = client.post(f"{API}/meter-readings/batch", headers=admin, json={
        "period": "2026-09",
        "items": [{"room_id": zero_room, "lease_id": zero_lease, "meter_type": "electric", "reading": "101", "reading_date": "2026-09-28"}],
    })
    assert zero_response.status_code == 200, zero_response.text
    zero_warning = zero_response.json()["data"]["warnings"]
    assert len(zero_warning) == 1 and "上个账期" in zero_warning[0]["message"] and "为 0 度" in zero_warning[0]["message"]


@needs_frozen_today
def test_meter_warning_requires_same_contract_full_month_and_adjacent_usage(client, admin, base_data):
    """换租和缺抄都会取消参考，不能把别的合同或跨月累计量叫作上个账期。"""
    # 新合同的 9 月不能拿上一任 8 月的用量作参考。
    room = _room(client, admin, base_data, "WARN102")
    first = _sign(client, admin, room, _tenant(client, admin, "上一任"), "2026-07-01", "2026-08-31")
    second_tenant = _tenant(client, admin, "新租客")
    assert _read(client, admin, room, "2026-07", "90").status_code == 200
    assert _read(client, admin, room, "2026-08", "100").status_code == 200
    checkout = client.post(f"{API}/leases/{first['id']}/checkout", headers=admin, json={
        "checkout_date": "2026-08-31", "electric_reading": "100",
    })
    assert checkout.status_code == 200, checkout.text
    second = _sign(client, admin, room, second_tenant, "2026-09-01", "2027-08-31")
    rows = client.get(f"{API}/meter-readings/sheet", headers=admin, params={"period": "2026-09"}).json()["data"]
    second_row = next(item for item in rows if item["lease_id"] == second["id"])
    assert second_row["electric"]["usage_warning_context"] is None

    # 同一合同但 8 月为月中入住，9 月也不能拿这个不完整月作参考。
    room_partial = _room(client, admin, base_data, "WARN103")
    old = _sign(client, admin, room_partial, _tenant(client, admin, "半月前租客"), "2026-07-01", "2026-08-14")
    assert _read(client, admin, room_partial, "2026-07", "80").status_code == 200
    checkout = client.post(f"{API}/leases/{old['id']}/checkout", headers=admin, json={
        "checkout_date": "2026-08-14", "electric_reading": "80",
    })
    assert checkout.status_code == 200, checkout.text
    partial = _sign(client, admin, room_partial, _tenant(client, admin, "半月租客"), "2026-08-15", "2027-08-14")
    assert _read(client, admin, room_partial, "2026-08", "100").status_code == 200
    rows = client.get(f"{API}/meter-readings/sheet", headers=admin, params={"period": "2026-09"}).json()["data"]
    partial_row = next(item for item in rows if item["lease_id"] == partial["id"])
    assert partial_row["electric"]["usage_warning_context"] is None

    # 缺抄 8 月：9 月用量从 7 月累计到 9 月，10 月不应把它称作「上个账期用量」。
    room_gap = _room(client, admin, base_data, "WARN104")
    gap_lease = _lease(client, admin, room_gap, base_data["tenant_id"])
    assert _read(client, admin, room_gap, "2026-07", "90").status_code == 200
    assert _read(client, admin, room_gap, "2026-09", "150").status_code == 200
    rows = client.get(f"{API}/meter-readings/sheet", headers=admin, params={"period": "2026-10"}).json()["data"]
    gap_row = next(item for item in rows if item["lease_id"] == gap_lease)
    assert gap_row["electric"]["usage_warning_context"] is None


def test_batch_size_is_capped(client, admin, base_data):
    """B-13：批量抄表没有条数上限时，一个请求能塞几十万条。"""
    items = [{"room_id": base_data["room1"], "meter_type": "electric", "reading": "1"}] * 2001
    r = client.post(f"{API}/meter-readings/batch", headers=admin, json={"period": TODAY.strftime("%Y-%m"), "items": items})
    assert r.status_code == 422 and "2000" in r.json()["message"], r.text


def test_edit_past_reading_cascades_to_next_month(client, admin, base_data_old_water_price):
    room, lid, ids = _setup_chain(client, admin, base_data_old_water_price)
    r = client.put(f"{API}/meter-readings/{ids['2026-08']}", headers=admin, json={"reading": "120"})
    assert r.status_code == 200, r.text

    rows = _readings(client, admin, room)
    assert rows["2026-08"]["previous_reading"] == 90 and rows["2026-08"]["usage_amount"] == 30
    assert rows["2026-09"]["previous_reading"] == 120 and rows["2026-09"]["usage_amount"] == 30
    assert rows["2026-09"]["amount"] == 135

    bills = _rent_bills(client, admin, lid)
    assert bills["2026-08"]["detail"]["electric"] == 135 and bills["2026-08"]["amount_due"] == 1135
    assert bills["2026-09"]["detail"]["electric"] == 135 and bills["2026-09"]["amount_due"] == 1135
    # 三个月合计用量 = 150 - 90 = 60 度，不再重复计 20 度
    assert sum(x["usage_amount"] or 0 for x in rows.values()) == 60


def test_edit_reading_must_stay_between_neighbors(client, admin, base_data_old_water_price):
    room, lid, ids = _setup_chain(client, admin, base_data_old_water_price)
    r = client.put(f"{API}/meter-readings/{ids['2026-08']}", headers=admin, json={"reading": "200"})
    assert r.status_code == 400 and r.json()["error"] == "meter_reading_above_next", r.text
    r = client.put(f"{API}/meter-readings/{ids['2026-08']}", headers=admin, json={"reading": "80"})
    assert r.status_code == 400 and r.json()["error"] == "meter_reading_below_last", r.text
    # 等于两端都允许（用量 0）
    assert client.put(f"{API}/meter-readings/{ids['2026-08']}", headers=admin, json={"reading": "150"}).status_code == 200
    rows = _readings(client, admin, room)
    assert rows["2026-09"]["usage_amount"] == 0 and rows["2026-09"]["amount"] == 0


def test_backfill_middle_month_cascades(client, admin, base_data_old_water_price):
    room, lid, _ = _setup_chain(client, admin, base_data_old_water_price, months=("2026-07", "2026-09"), values=("90", "150"))
    client.post(f"{API}/bills/generate", headers=admin, json={"period": "2026-08"})
    assert _readings(client, admin, room)["2026-09"]["usage_amount"] == 60

    r = _read(client, admin, room, "2026-08", "160")
    assert r.status_code == 400 and r.json()["error"] == "meter_reading_above_next", r.text
    r = _read(client, admin, room, "2026-08", "100")
    assert r.status_code == 200, r.text

    rows = _readings(client, admin, room)
    assert rows["2026-08"]["usage_amount"] == 10 and rows["2026-08"]["amount"] == 45
    assert rows["2026-09"]["previous_reading"] == 100 and rows["2026-09"]["usage_amount"] == 50
    bills = _rent_bills(client, admin, lid)
    assert bills["2026-08"]["detail"]["electric"] == 45
    assert bills["2026-09"]["detail"]["electric"] == 225 and bills["2026-09"]["amount_due"] == 1225


def test_edit_rejected_when_next_month_bill_paid(client, admin, base_data_old_water_price):
    room, lid, ids = _setup_chain(client, admin, base_data_old_water_price)
    sep = _rent_bills(client, admin, lid)["2026-09"]
    pay_off(client, admin, sep["id"], sep["amount_due"])

    r = client.put(f"{API}/meter-readings/{ids['2026-08']}", headers=admin, json={"reading": "120"})
    assert r.status_code == 400 and r.json()["error"] == "meter_reading_next_locked", r.text
    assert "2026-09" in r.json()["message"]
    rows = _readings(client, admin, room)
    assert rows["2026-08"]["reading"] == 100 and rows["2026-09"]["previous_reading"] == 100
    after = client.get(f"{API}/bills/{sep['id']}", headers=admin).json()["data"]
    assert after["amount_due"] == sep["amount_due"] and after["status"] == "paid"


def test_edit_rolled_back_when_next_month_due_drops_below_received(client, admin, base_data_old_water_price):
    room, lid, ids = _setup_chain(client, admin, base_data_old_water_price)
    sep = _rent_bills(client, admin, lid)["2026-09"]  # 1000 + 50×4.5 = 1225
    assert sep["amount_due"] == 1225
    pay_off(client, admin, sep["id"], "1200")

    # 8 月改成 120 → 9 月用量 30 度、应收 1135 < 已收 1200：整笔拒绝，8 月读数也不能改
    r = client.put(f"{API}/meter-readings/{ids['2026-08']}", headers=admin, json={"reading": "120"})
    assert r.status_code == 400 and r.json()["error"] == "meter_reading_below_received", r.text
    rows = _readings(client, admin, room)
    assert rows["2026-08"]["reading"] == 100 and rows["2026-09"]["previous_reading"] == 100
    aug = _rent_bills(client, admin, lid)["2026-08"]
    assert aug["detail"]["electric"] == 45

    # 下调后仍不低于已收：允许，9 月单仍是 partial
    r = client.put(f"{API}/meter-readings/{ids['2026-08']}", headers=admin, json={"reading": "104"})
    assert r.status_code == 200, r.text
    after = client.get(f"{API}/bills/{sep['id']}", headers=admin).json()["data"]
    assert after["amount_due"] == 1207 and after["status"] == "partial"
    assert "discount" not in (after["detail"] or {})


def test_batch_row_rejected_late_is_rolled_back(client, admin, base_data_old_water_price):
    room, lid, ids = _setup_chain(client, admin, base_data_old_water_price)
    sep = _rent_bills(client, admin, lid)["2026-09"]
    pay_off(client, admin, sep["id"], sep["amount_due"])
    r = client.post(f"{API}/meter-readings/batch", headers=admin, json={
        "period": "2026-08",
        "items": [
            {"room_id": room, "meter_type": "electric", "reading": "120", "reading_date": "2026-08-25"},
            {"room_id": base_data_old_water_price["room1"], "meter_type": "electric", "reading": "10", "reading_date": "2026-08-25"},
        ],
    })
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["created"] == 1 and len(data["errors"]) == 1, data
    # 失败条目带上归属的合同段（未指定 lease_id 时为自动判出的归属）
    assert data["errors"][0]["lease_id"] == lid and data["errors"][0]["room_id"] == room, data
    assert _readings(client, admin, room)["2026-08"]["reading"] == 100


def test_batch_error_lease_id_for_turnover_and_mismatch(client, admin, base_data_old_water_price):
    room, a, c, _ = _turnover(client, admin, base_data_old_water_price, pay_a=True)
    # 规则变化（ADR-0010）：原先水表、电表各一条放在同一批里，现在只有电表，同房同表同段
    # 不能同批两条，拆成两批验证
    r = client.post(f"{API}/meter-readings/batch", headers=admin, json={
        "period": "2026-09",
        "items": [
            # A 的结算单已结清：改 A 那段被锁，错误条目标的是 A 段
            {"room_id": room, "meter_type": "electric", "reading": "112", "reading_date": "2026-09-10", "lease_id": a},
            # 空置房间、自动判归属失败：成功录入（空置期读数不计费）
            {"room_id": base_data_old_water_price["room1"], "meter_type": "electric", "reading": "5", "reading_date": "2026-09-29"},
        ],
    })
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["created"] == 1 and len(data["errors"]) == 1, data
    assert data["errors"][0]["lease_id"] == a and "已结清" in data["errors"][0]["error"]
    r = client.post(f"{API}/meter-readings/batch", headers=admin, json={
        "period": "2026-09",
        "items": [
            # 指定的合同不覆盖读数日期：错误条目原样带回请求里的 lease_id
            {"room_id": room, "meter_type": "electric", "reading": "5", "reading_date": "2026-09-29", "lease_id": a},
        ],
    })
    errs = r.json()["data"]["errors"]
    assert len(errs) == 1 and errs[0]["lease_id"] == a and "占用期" in errs[0]["error"], errs
    r = client.post(f"{API}/meter-readings/batch", headers=admin, json={
        "period": "2026-09", "items": [{"room_id": 999999, "meter_type": "electric", "reading": "1"}]})
    assert r.json()["data"]["errors"][0]["lease_id"] is None


def test_reading_decrease_below_received_rejected(client, admin, base_data_old_water_price):
    sep, rid = _sep_partial(client, admin, base_data_old_water_price, "1300")
    r = client.put(f"{API}/meter-readings/{rid}", headers=admin, json={"reading": "120"})  # 公平值 1090 < 1300
    assert r.status_code == 400 and r.json()["error"] == "meter_reading_below_received", r.text
    assert "1300" in r.json()["message"]
    after = client.get(f"{API}/bills/{sep['id']}", headers=admin).json()["data"]
    assert after["amount_due"] == 1450 and after["status"] == "partial"
    assert "discount" not in (after["detail"] or {})
    assert _readings(client, admin, base_data_old_water_price["room2"])["2026-09"]["reading"] == 200


def test_reading_decrease_to_received_marks_paid(client, admin, base_data_old_water_price):
    sep, rid = _sep_partial(client, admin, base_data_old_water_price, "1360")
    r = client.put(f"{API}/meter-readings/{rid}", headers=admin, json={"reading": "180"})  # 1000 + 80×4.5 = 1360
    assert r.status_code == 200, r.text
    after = client.get(f"{API}/bills/{sep['id']}", headers=admin).json()["data"]
    assert after["amount_due"] == 1360 and after["amount_received"] == 1360
    assert after["status"] == "paid" and after["paid_at"]
    assert "discount" not in (after["detail"] or {})


def test_reading_increase_on_partial_bill_stays_partial(client, admin, base_data_old_water_price):
    sep, rid = _sep_partial(client, admin, base_data_old_water_price, "1300")
    r = client.put(f"{API}/meter-readings/{rid}", headers=admin, json={"reading": "220"})
    assert r.status_code == 200, r.text
    after = client.get(f"{API}/bills/{sep['id']}", headers=admin).json()["data"]
    assert after["amount_due"] == 1540 and after["status"] == "partial"


def test_turnover_new_tenant_reading_is_own_segment(client, admin, base_data_old_water_price):
    room, a, c, a_bill = _turnover(client, admin, base_data_old_water_price)
    # 抄表页：C 这一行本段还没录，上次读数 = A 的退租终读
    sheet = client.get(f"{API}/meter-readings/sheet", headers=admin, params={"period": "2026-09"}).json()["data"]
    c_row = next(x for x in sheet if x["lease_id"] == c)
    assert c_row["electric"]["previous_reading"] == 110 and c_row["electric"]["reading_id"] is None
    assert c_row["segment_start"] == "2026-09-11"

    r = _read(client, admin, room, "2026-09", "130")
    assert r.status_code == 200, r.text
    seg = r.json()["data"]
    assert seg["lease_id"] == c and seg["previous_reading"] == 110 and seg["usage_amount"] == 20

    a_after = client.get(f"{API}/bills/{a_bill['id']}", headers=admin).json()["data"]
    assert a_after["amount_due"] == a_bill["amount_due"] and a_after["detail"]["electric"] == 45
    c_bill = _rent_bills(client, admin, c)["2026-09"]
    assert c_bill["detail"]["electric"] == 90  # 20 度 × 4.5

    # 同段重复录入仍被拒
    assert _read(client, admin, room, "2026-09", "131").json()["error"] == "meter_reading_duplicate"
    # 10 月读数的上次读数 = C 的 9 月月底 130
    r = client.post(f"{API}/meter-readings", headers=admin, json={
        "room_id": room, "meter_type": "electric", "reading": "150", "billing_month": "2026-10", "reading_date": "2026-10-31"})
    assert r.status_code == 200, r.text
    assert r.json()["data"]["previous_reading"] == 130 and r.json()["data"]["lease_id"] == c

    sheet = client.get(f"{API}/meter-readings/sheet", headers=admin, params={"period": "2026-09"}).json()["data"]
    c_row = next(x for x in sheet if x["lease_id"] == c)
    assert c_row["electric"]["reading"] == 130 and c_row["electric"]["previous_reading"] == 110


def test_turnover_previous_tenant_settled_does_not_block(client, admin, base_data_old_water_price):
    room, a, c, a_bill = _turnover(client, admin, base_data_old_water_price, pay_a=True)
    r = _read(client, admin, room, "2026-09", "130")
    assert r.status_code == 200, r.text
    assert r.json()["data"]["usage_amount"] == 20
    assert _rent_bills(client, admin, c)["2026-09"]["detail"]["electric"] == 90
    a_after = client.get(f"{API}/bills/{a_bill['id']}", headers=admin).json()["data"]
    assert a_after["status"] == "paid" and a_after["amount_due"] == a_bill["amount_due"]
    # C 这段不能低于上一段（A 的终读）
    rid = r.json()["data"]["id"]
    r = client.put(f"{API}/meter-readings/{rid}", headers=admin, json={"reading": "105"})
    assert r.status_code == 400 and r.json()["error"] == "meter_reading_below_last", r.text


def test_explicit_lease_must_cover_reading_date(client, admin, base_data_old_water_price):
    room, a, c, _ = _turnover(client, admin, base_data_old_water_price)
    r = client.post(f"{API}/meter-readings", headers=admin, json={
        "room_id": room, "meter_type": "electric", "reading": "10", "billing_month": "2026-09",
        "reading_date": "2026-09-29", "lease_id": a})
    assert r.status_code == 400 and r.json()["error"] == "meter_reading_lease_mismatch", r.text
    r = client.post(f"{API}/meter-readings", headers=admin, json={
        "room_id": base_data_old_water_price["room1"], "meter_type": "electric", "reading": "10", "billing_month": "2026-09", "lease_id": c})
    assert r.status_code == 400 and r.json()["error"] == "meter_reading_lease_mismatch", r.text


def test_edit_previous_tenant_final_cascades_into_new_segment(client, admin, base_data_old_water_price):
    room, a, c, a_bill = _turnover(client, admin, base_data_old_water_price)
    seg = _read(client, admin, room, "2026-09", "130").json()["data"]
    final = next(x for x in client.get(f"{API}/meter-readings", headers=admin, params={"room_id": room, "period": "2026-09"}).json()["data"]["items"]
                 if x["lease_id"] == a)
    r = client.put(f"{API}/meter-readings/{final['id']}", headers=admin, json={"reading": "115"})
    assert r.status_code == 200, r.text
    a_after = client.get(f"{API}/bills/{a_bill['id']}", headers=admin).json()["data"]
    assert a_after["detail"]["electric"] == 67.5  # 15 度
    c_seg = next(x for x in _readings_all(client, admin, room) if x["id"] == seg["id"])
    assert c_seg["previous_reading"] == 115 and c_seg["usage_amount"] == 15
    assert _rent_bills(client, admin, c)["2026-09"]["detail"]["electric"] == 67.5
    # A 的终读不能超过 C 那段
    r = client.put(f"{API}/meter-readings/{final['id']}", headers=admin, json={"reading": "131"})
    assert r.status_code == 400 and r.json()["error"] == "meter_reading_above_next", r.text


@needs_frozen_today
def test_electric_batch_append_warning_replay_and_partial_error(client, admin, base_data):
    rooms = [base_data["room1"], base_data["room2"]]
    leases = [_lease(client, admin, rooms[0], base_data["tenant_id"]),
              _lease(client, admin, rooms[1], _tenant(client, admin, "李四"))]

    def submit(month, readings):
        items = [dict(room_id=r, lease_id=l, meter_type="electric", reading=v, reading_date=month+"-20")
                 for r, l, v in zip(rooms, leases, readings)]
        res = client.post(f"{API}/meter-readings/batch", headers=admin, json={"period": month, "items": items})
        assert res.status_code == 200, res.text
        return res.json()["data"]

    assert submit("2026-07", [100, 200])["created"] == 2
    assert submit("2026-08", [110, 210])["created"] == 2
    saved = submit("2026-09", [151, 215])
    assert saved["created"] == 2 and not saved["errors"]
    assert [(w["lease_id"], w["usage"]) for w in saved["warnings"]] == [(leases[0], 41)]
    assert _readings(client, admin, rooms[0])["2026-09"]["amount"] == 49.2
    assert submit("2026-09", [152, 216])["updated"] == 2
    partial = submit("2026-10", [160, 190])
    assert partial["created"] == 1 and partial["errors"][0]["lease_id"] == leases[1]
    assert _readings(client, admin, rooms[0])["2026-10"]["previous_reading"] == 152
    assert "2026-10" not in _readings(client, admin, rooms[1])
    # 在已有的 10 月读数之前改 9 月，保留下一段联动。
    assert submit("2026-09", [154, 216])["updated"] == 2
    assert _readings(client, admin, rooms[0])["2026-10"]["amount"] == 7.2
