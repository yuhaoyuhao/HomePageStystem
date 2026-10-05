"""审查修复 A3：抄表读数链联动与「改读数不吞多缴」的回归保护。

#3 改/补历史读数要联动**下一条**读数（上次读数/用量/金额）并同步下月承载账单；
   读数必须落在 [上一条, 下一条] 之间；下月承载单已结清则拒绝。
#18 读数下调使承载单应收低于已收 → 拒绝（以前 floor 成正 discount，账单卡在 partial、余额 0）；
   同步后状态按 received/due 重新推进。

TEST_TODAY=2026-09-29。

规则变化（ADR-0010）：水表不再新录（水费按人计），读数链规则只剩电表在用。本文件原先用
水表验证，现改为电表，并把院落电价调成原水价 4.50，各用例的金额数字保持不变。
"""
import pytest

from conftest import bills_of, deposit_bill_of, pay_off

API = "/api/v1"


@pytest.fixture()
def base_data(base_data, client, admin):
    """同 conftest.base_data，院落电价改成 4.50（原水价），金额断言沿用原数字。"""
    r = client.put(f"{API}/courtyards/{base_data['courtyard_id']}", headers=admin, json={
        "name": "测试小院", "address": "幸福路1号", "water_price": "4.50", "electric_price": "4.50"})
    assert r.status_code == 200, r.text
    return base_data


def _lease(client, h, room, tenant, start="2026-07-01", end="2027-06-30"):
    r = client.post(f"{API}/leases", headers=h, json={
        "room_id": room, "tenant_id": tenant, "start_date": start, "end_date": end,
        "rent_price": "1000", "deposit": "0", "payment_cycle": "monthly", "payment_day": 1,
    })
    assert r.status_code == 200, r.text
    return r.json()["data"]["id"]


def _read(client, h, room, month, value, mtype="electric"):
    return client.post(f"{API}/meter-readings", headers=h, json={
        "room_id": room, "meter_type": mtype, "reading": value,
        "billing_month": month, "reading_date": f"{month}-25",
    })


def _readings(client, h, room, mtype="electric") -> dict:
    items = client.get(f"{API}/meter-readings", headers=h, params={"room_id": room, "page_size": 100}).json()["data"]["items"]
    return {x["billing_month"]: x for x in items if x["meter_type"] == mtype}


def _rent_bills(client, h, lease_id) -> dict:
    return {b["period"]: b for b in bills_of(client, h, lease_id) if b["type"] == "rent" and b["status"] != "voided"}


def _setup_chain(client, h, base_data, months=("2026-07", "2026-08", "2026-09"), values=("90", "100", "150")):
    room = base_data["room2"]
    lid = _lease(client, h, room, base_data["tenant_id"])
    for p in months:
        assert client.post(f"{API}/bills/generate", headers=h, json={"period": p}).status_code == 200
    ids = {}
    for p, v in zip(months, values):
        r = _read(client, h, room, p, v)
        assert r.status_code == 200, r.text
        ids[p] = r.json()["data"]["id"]
    return room, lid, ids


# ---------------------------------------------------------------- #3 改历史读数联动下一条
def test_edit_past_reading_cascades_to_next_month(client, admin, base_data):
    room, lid, ids = _setup_chain(client, admin, base_data)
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


def test_edit_reading_must_stay_between_neighbors(client, admin, base_data):
    room, lid, ids = _setup_chain(client, admin, base_data)
    r = client.put(f"{API}/meter-readings/{ids['2026-08']}", headers=admin, json={"reading": "200"})
    assert r.status_code == 400 and r.json()["error"] == "meter_reading_above_next", r.text
    r = client.put(f"{API}/meter-readings/{ids['2026-08']}", headers=admin, json={"reading": "80"})
    assert r.status_code == 400 and r.json()["error"] == "meter_reading_below_last", r.text
    # 等于两端都允许（用量 0）
    assert client.put(f"{API}/meter-readings/{ids['2026-08']}", headers=admin, json={"reading": "150"}).status_code == 200
    rows = _readings(client, admin, room)
    assert rows["2026-09"]["usage_amount"] == 0 and rows["2026-09"]["amount"] == 0


def test_backfill_middle_month_cascades(client, admin, base_data):
    room, lid, _ = _setup_chain(client, admin, base_data, months=("2026-07", "2026-09"), values=("90", "150"))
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


def test_edit_rejected_when_next_month_bill_paid(client, admin, base_data):
    room, lid, ids = _setup_chain(client, admin, base_data)
    sep = _rent_bills(client, admin, lid)["2026-09"]
    pay_off(client, admin, sep["id"], sep["amount_due"])

    r = client.put(f"{API}/meter-readings/{ids['2026-08']}", headers=admin, json={"reading": "120"})
    assert r.status_code == 400 and r.json()["error"] == "meter_reading_next_locked", r.text
    assert "2026-09" in r.json()["message"]
    rows = _readings(client, admin, room)
    assert rows["2026-08"]["reading"] == 100 and rows["2026-09"]["previous_reading"] == 100
    after = client.get(f"{API}/bills/{sep['id']}", headers=admin).json()["data"]
    assert after["amount_due"] == sep["amount_due"] and after["status"] == "paid"


def test_edit_rolled_back_when_next_month_due_drops_below_received(client, admin, base_data):
    room, lid, ids = _setup_chain(client, admin, base_data)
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


def test_batch_row_rejected_late_is_rolled_back(client, admin, base_data):
    room, lid, ids = _setup_chain(client, admin, base_data)
    sep = _rent_bills(client, admin, lid)["2026-09"]
    pay_off(client, admin, sep["id"], sep["amount_due"])
    r = client.post(f"{API}/meter-readings/batch", headers=admin, json={
        "period": "2026-08",
        "items": [
            {"room_id": room, "meter_type": "electric", "reading": "120", "reading_date": "2026-08-25"},
            {"room_id": base_data["room1"], "meter_type": "electric", "reading": "10", "reading_date": "2026-08-25"},
        ],
    })
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["created"] == 1 and len(data["errors"]) == 1, data
    # 失败条目带上归属的合同段（未指定 lease_id 时为自动判出的归属）
    assert data["errors"][0]["lease_id"] == lid and data["errors"][0]["room_id"] == room, data
    assert _readings(client, admin, room)["2026-08"]["reading"] == 100


def test_batch_error_lease_id_for_turnover_and_mismatch(client, admin, base_data):
    room, a, c, _ = _turnover(client, admin, base_data, pay_a=True)
    # 规则变化（ADR-0010）：原先水表、电表各一条放在同一批里，现在只有电表，同房同表同段
    # 不能同批两条，拆成两批验证
    r = client.post(f"{API}/meter-readings/batch", headers=admin, json={
        "period": "2026-09",
        "items": [
            # A 的结算单已结清：改 A 那段被锁，错误条目标的是 A 段
            {"room_id": room, "meter_type": "electric", "reading": "112", "reading_date": "2026-09-10", "lease_id": a},
            # 空置房间、自动判归属失败：成功录入（空置期读数不计费）
            {"room_id": base_data["room1"], "meter_type": "electric", "reading": "5", "reading_date": "2026-09-29"},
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


# ---------------------------------------------------------------- #18 下调低于已收：拒绝，不藏多缴
def _sep_partial(client, h, base_data, received):
    room = base_data["room2"]
    lid = _lease(client, h, room, base_data["tenant_id"])
    for m, v in (("2026-08", "100"), ("2026-09", "200")):
        assert _read(client, h, room, m, v).status_code == 200
    client.post(f"{API}/bills/generate", headers=h, json={"period": "2026-09"})
    sep = _rent_bills(client, h, lid)["2026-09"]
    assert sep["amount_due"] == 1450
    pay_off(client, h, sep["id"], received)
    rid = _readings(client, h, room)["2026-09"]["id"]
    return sep, rid


def test_reading_decrease_below_received_rejected(client, admin, base_data):
    sep, rid = _sep_partial(client, admin, base_data, "1300")
    r = client.put(f"{API}/meter-readings/{rid}", headers=admin, json={"reading": "120"})  # 公平值 1090 < 1300
    assert r.status_code == 400 and r.json()["error"] == "meter_reading_below_received", r.text
    assert "1300" in r.json()["message"]
    after = client.get(f"{API}/bills/{sep['id']}", headers=admin).json()["data"]
    assert after["amount_due"] == 1450 and after["status"] == "partial"
    assert "discount" not in (after["detail"] or {})
    assert _readings(client, admin, base_data["room2"])["2026-09"]["reading"] == 200


def test_reading_decrease_to_received_marks_paid(client, admin, base_data):
    sep, rid = _sep_partial(client, admin, base_data, "1360")
    r = client.put(f"{API}/meter-readings/{rid}", headers=admin, json={"reading": "180"})  # 1000 + 80×4.5 = 1360
    assert r.status_code == 200, r.text
    after = client.get(f"{API}/bills/{sep['id']}", headers=admin).json()["data"]
    assert after["amount_due"] == 1360 and after["amount_received"] == 1360
    assert after["status"] == "paid" and after["paid_at"]
    assert "discount" not in (after["detail"] or {})


def test_reading_increase_on_partial_bill_stays_partial(client, admin, base_data):
    sep, rid = _sep_partial(client, admin, base_data, "1300")
    r = client.put(f"{API}/meter-readings/{rid}", headers=admin, json={"reading": "220"})
    assert r.status_code == 200, r.text
    after = client.get(f"{API}/bills/{sep['id']}", headers=admin).json()["data"]
    assert after["amount_due"] == 1540 and after["status"] == "partial"


# ---------------------------------------------------------------- #10 月中换租：同月两段读数
def _turnover(client, h, base_data, pay_a=False):
    """A 8/1 起租、8 月读数 100；9/10 退租终读 110；C 9/11 入住。"""
    room = base_data["room2"]
    a = _lease(client, h, room, base_data["tenant_id"], start="2026-08-01", end="2027-07-31")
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


def test_turnover_new_tenant_reading_is_own_segment(client, admin, base_data):
    room, a, c, a_bill = _turnover(client, admin, base_data)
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


def test_turnover_previous_tenant_settled_does_not_block(client, admin, base_data):
    room, a, c, a_bill = _turnover(client, admin, base_data, pay_a=True)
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


def test_explicit_lease_must_cover_reading_date(client, admin, base_data):
    room, a, c, _ = _turnover(client, admin, base_data)
    r = client.post(f"{API}/meter-readings", headers=admin, json={
        "room_id": room, "meter_type": "electric", "reading": "10", "billing_month": "2026-09",
        "reading_date": "2026-09-29", "lease_id": a})
    assert r.status_code == 400 and r.json()["error"] == "meter_reading_lease_mismatch", r.text
    r = client.post(f"{API}/meter-readings", headers=admin, json={
        "room_id": base_data["room1"], "meter_type": "electric", "reading": "10", "billing_month": "2026-09", "lease_id": c})
    assert r.status_code == 400 and r.json()["error"] == "meter_reading_lease_mismatch", r.text


def test_edit_previous_tenant_final_cascades_into_new_segment(client, admin, base_data):
    room, a, c, a_bill = _turnover(client, admin, base_data)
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


def _readings_all(client, h, room):
    return client.get(f"{API}/meter-readings", headers=h, params={"room_id": room, "page_size": 100}).json()["data"]["items"]


# ---------------------------------------------------------------- 退租结算单（带水电行的租金单）也是承载单
def _monthly(client, h, room, tenant, deposit="0"):
    r = client.post(f"{API}/leases", headers=h, json={
        "room_id": room, "tenant_id": tenant, "start_date": "2026-07-01", "end_date": "2027-06-30",
        "rent_price": "1000", "deposit": deposit, "payment_day": 1,
    })
    assert r.status_code == 200, r.text
    return r.json()["data"]["id"]


def _monthly_checkout(client, h, base_data, deposit="0"):
    """月付 7/1 起租，8 月读数 100，9/10 带电表读数 110 退租（9 月租金 333.33 + 电费 45 开成结算单）。"""
    room = base_data["room2"]
    lid = _monthly(client, h, room, base_data["tenant_id"], deposit)
    if deposit != "0":
        dep = deposit_bill_of(client, h, lid)  # 房屋押金单；电费押金另有一张（ADR-0010）
        pay_off(client, h, dep["id"], deposit)
    client.post(f"{API}/bills/generate", headers=h, json={"period": "2026-07"})
    assert _read(client, h, room, "2026-08", "100").status_code == 200
    s = client.post(f"{API}/leases/{lid}/checkout", headers=h,
                    json={"checkout_date": "2026-09-10", "compensation": "0", "electric_reading": "110"})
    assert s.status_code == 200, s.text
    settle = next(b for b in bills_of(client, h, lid)
                  if b["type"] == "rent" and b["period"] == "2026-09" and b["status"] != "voided")
    assert settle["detail"].get("electric") == 45 and settle["detail"].get("rent") == 333.33, settle
    final = next(x for x in _readings_all(client, h, room) if x["billing_month"] == "2026-09")
    return room, lid, settle, final


def test_checkout_final_reading_edit_syncs_settlement(client, admin, base_data):
    room, lid, settle, final = _monthly_checkout(client, admin, base_data)
    assert settle["status"] == "unpaid"
    r = client.put(f"{API}/meter-readings/{final['id']}", headers=admin, json={"reading": "120"})
    assert r.status_code == 200, r.text
    after = client.get(f"{API}/bills/{settle['id']}", headers=admin).json()["data"]
    # 只动电费行：折算过的租金 333.33 不能被补回整月 1000
    assert after["detail"].get("electric") == 90 and after["amount_due"] == 423.33, after
    assert after["detail"].get("rent") == 333.33

    # 已收 400 后下调到 105（应收 333.33 + 22.5 = 355.83）→ 拒绝；已结清后再改 → 锁定
    pay_off(client, admin, settle["id"], "400")
    r = client.put(f"{API}/meter-readings/{final['id']}", headers=admin, json={"reading": "105"})
    assert r.status_code == 400 and r.json()["error"] == "meter_reading_below_received", r.text
    pay_off(client, admin, settle["id"], "23.33")
    r = client.put(f"{API}/meter-readings/{final['id']}", headers=admin, json={"reading": "125"})
    assert r.status_code == 400 and r.json()["error"] == "meter_reading_locked", r.text


def test_final_reading_locked_or_refund_guarded(client, admin, base_data):
    """押金够抵欠缴：结算单被押金抵扣结清（锁定），并开出押金退还单。

    结算单若因任何原因仍未结清（这里直接改库模拟），改终读会改欠缴而退款单不变——
    必须拒绝；押金退还单不能作废（决定 B），提示改退还单金额。
    """
    room, lid, settle, final = _monthly_checkout(client, admin, base_data, deposit="5000")
    refund = next(b for b in bills_of(client, admin, lid) if b["type"] == "deposit_refund")
    assert settle["status"] == "paid"
    r = client.put(f"{API}/meter-readings/{final['id']}", headers=admin, json={"reading": "120"})
    assert r.status_code == 400 and r.json()["error"] == "meter_reading_locked", r.text

    from sqlalchemy import text
    from app.core.database import SessionLocal
    db = SessionLocal()
    try:
        db.execute(text("DELETE FROM payment_record WHERE bill_id = :b"), {"b": settle["id"]})
        db.execute(text("UPDATE bill SET status='unpaid', amount_received=0, paid_at=NULL WHERE id = :b"), {"b": settle["id"]})
        db.commit()
    finally:
        db.close()
    r = client.put(f"{API}/meter-readings/{final['id']}", headers=admin, json={"reading": "120"})
    assert r.status_code == 400 and r.json()["error"] == "meter_reading_refund_issued", r.text
    assert "修改押金退还单金额" in r.json()["message"]
    assert client.get(f"{API}/bills/{refund['id']}", headers=admin).json()["data"]["amount_due"] == refund["amount_due"]
    # 押金退还单不能作废（决定 B，G3）：终读保持锁定，多扣走退还单改额
    r = client.post(f"{API}/bills/{refund['id']}/void", headers=admin)
    assert r.status_code == 400 and r.json()["error"] == "refund_bill_void_forbidden", r.text
    r = client.put(f"{API}/meter-readings/{final['id']}", headers=admin, json={"reading": "120"})
    assert r.status_code == 400 and r.json()["error"] == "meter_reading_refund_issued", r.text
