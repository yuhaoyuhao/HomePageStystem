"""退租结算公平性与幂等键作用域的回归测试。

对应质量审计（4 代理全面验证）确认的三个资金 P1/P2：
1. 幂等键跨账单复用必须 409 冲突，不能静默重放别的账单的结果
2. 退租时「部分收款」的当期租金单要按天折算（否则租客被按整月多收）
3. 部分收款的水电/固定费单不作废（否则已收的钱蒸发），多缴并入押金退还
4. 未收赔偿账单 + compensation 参数不再双扣
"""
from datetime import timedelta

from conftest import TODAY, bills_of, deposit_bill_of
from app.services.bill_service import prorate, occupied_days_in
from datetime import date


def _lease(client, admin, base_data, *, cycle="monthly", fixed=None, start_days_ago=65, pay_deposit=True):
    payload = {
        "room_id": base_data["room2"],
        "tenant_id": base_data["tenant_id"],
        "start_date": (TODAY - timedelta(days=start_days_ago)).isoformat(),
        "end_date": (TODAY + timedelta(days=300)).isoformat(),
        "rent_price": "1000",
        "deposit": "1000",
        "payment_cycle": cycle,
        "payment_day": 1,
    }
    if fixed:
        payload["fixed_fees"] = fixed
    r = client.post("/api/v1/leases", headers=admin, json=payload)
    assert r.status_code == 200, r.text
    lease = r.json()["data"]
    if pay_deposit:
        deposit = deposit_bill_of(client, admin, lease["id"])
        client.post(
            f"/api/v1/bills/{deposit['id']}/pay", headers=admin, json={"amount": "1000", "pay_method": "cash"}
        )
    return lease


def _bill_by_period(client, admin, lease_id, period):
    return next(
        (b for b in bills_of(client, admin, lease_id) if b["period"] == period and b["type"] != "deposit"),
        None,
    )


def test_idempotency_key_reuse_across_bills_conflicts(client, admin, base_data):
    """跨账单复用幂等键 = 客户端缺陷：409 冲突，而不是把 A 的结果发给 B。"""
    r = client.post(
        "/api/v1/leases",
        headers=admin,
        json={
            "room_id": base_data["room2"],
            "tenant_id": base_data["tenant_id"],
            "start_date": (TODAY - timedelta(days=40)).isoformat(),
            "end_date": (TODAY + timedelta(days=340)).isoformat(),
            "rent_price": "1000",
            "deposit": "1000",
        },
    )
    assert r.status_code == 200, r.text
    lease_id = r.json()["data"]["id"]
    deposit = deposit_bill_of(client, admin, lease_id)

    first = client.post(
        f"/api/v1/bills/{deposit['id']}/pay",
        headers=admin,
        json={"amount": "1000", "pay_method": "cash", "idempotency_key": "key-cross"},
    )
    assert first.status_code == 200

    # 再开一张手工账单，用同一把 key 收款
    other = client.post(
        "/api/v1/bills",
        headers=admin,
        json={"lease_id": lease_id, "type": "other", "amount_due": "88", "due_date": TODAY.isoformat()},
    ).json()["data"]
    r = client.post(
        f"/api/v1/bills/{other['id']}/pay",
        headers=admin,
        json={"amount": "88", "pay_method": "cash", "idempotency_key": "key-cross"},
    )
    assert r.status_code == 409, r.text
    assert r.json()["error"] == "idempotency_key_conflict"
    after = client.get(f"/api/v1/bills/{other['id']}", headers=admin).json()["data"]
    assert after["amount_received"] == 0.0, "被拒绝的收款不能入账"


def _prev_and_cur_period():
    prev_first = (TODAY.replace(day=1) - timedelta(days=1)).replace(day=1)
    return prev_first.strftime("%Y-%m"), TODAY.strftime("%Y-%m")


def _cycle_target_to_checkout(lease, checkout):
    """年付周期单截断后的应收：从出账月逐月 prorate 到退租日（与 service 同口径）。"""
    start = date.fromisoformat(lease["start_date"])
    total = 0.0
    cursor = start.strftime("%Y-%m")
    cur_period = checkout.strftime("%Y-%m")
    while cursor <= cur_period:
        occ, dim = occupied_days_in(cursor, start, checkout)
        total = round(total + float(prorate(1000, occ, dim)), 2)
        y, m = int(cursor[:4]), int(cursor[5:7])
        ny, nm = divmod(y * 12 + m, 12)
        cursor = f"{ny:04d}-{nm + 1:02d}"
    return total


def test_checkout_prorates_partially_paid_rent_bill(client, admin, base_data):
    """交了一部分租再退租：应收按天折算，多缴部分随押金退还，而不是按整月追缴。"""
    lease = _lease(client, admin, base_data)
    prev_period, cur_period = _prev_and_cur_period()

    # 出上月账，全部结清；当月账只收一部分
    client.post("/api/v1/bills/generate", headers=admin, json={"period": prev_period})
    prev_bill = _bill_by_period(client, admin, lease["id"], prev_period)
    client.post(f"/api/v1/bills/{prev_bill['id']}/pay", headers=admin, json={"amount": str(prev_bill["amount_due"]), "pay_method": "cash"})
    client.post("/api/v1/bills/generate", headers=admin, json={"period": cur_period})
    cur_bill = _bill_by_period(client, admin, lease["id"], cur_period)
    client.post(f"/api/v1/bills/{cur_bill['id']}/pay", headers=admin, json={"amount": "500", "pay_method": "cash"})

    settlement = client.post(
        f"/api/v1/leases/{lease['id']}/checkout", headers=admin, json={"compensation": "0"}
    ).json()["data"]

    occupied, days_in_month = occupied_days_in(cur_period, date.fromisoformat(lease["start_date"]), TODAY)
    prorated = prorate(1000, occupied, days_in_month)
    assert settlement["prorated_rent"] == float(prorated)

    cur_after = client.get(f"/api/v1/bills/{cur_bill['id']}", headers=admin).json()["data"]
    assert cur_after["status"] != "voided", "部分收款的租金单不能作废，已收的钱会蒸发"
    assert cur_after["amount_due"] == max(float(prorated), 500.0), "应收调到折算公平值，且不低于已收"
    # 服务端按 Decimal 算完 round 到分，本地浮点直接 == 会撞尾巴
    # （733.33 - 500.0 == 233.33000000000004），两边都 round 再比
    overpaid = round(max(500.0 - float(prorated), 0.0), 2)
    unpaid = round(max(float(prorated) - 500.0, 0.0), 2)
    assert settlement["overpaid"] == overpaid
    assert settlement["unpaid_total"] == unpaid
    assert settlement["refund"] == round(1000.0 - unpaid + overpaid, 2)


def test_checkout_keeps_partially_paid_utility_bill(client, admin, base_data):
    """部分收款的水电/固定费单不作废：折算后多缴的固定费并入押金退还。

    用年付而非季付：起租日固定在 65 天前，距当月恒差 2~3 个月，季付时每月 1~4 号
    跑，当月恰好是周期起始月（delta%3==0），会另生成一张当月租金单，断言的
    「周期单已覆盖当月租金」不成立；年付 delta%12 恒不为 0，任何日期跑结论一致。
    """
    lease = _lease(client, admin, base_data, cycle="yearly", fixed=[{"name": "网络", "amount": 50}])
    cur_period = TODAY.strftime("%Y-%m")

    # 起始月到上个月逐月出账并结清（起始月是周期租金单，之前月份是水电/固定费单）；
    # 当月只生成账单，稍后收一部分
    start = date.fromisoformat(lease["start_date"])
    total = (TODAY.year * 12 + TODAY.month) - (start.year * 12 + start.month)
    for offset in range(total):
        y, m = divmod(start.year * 12 + start.month - 1 + offset, 12)
        period = f"{y:04d}-{m + 1:02d}"
        client.post("/api/v1/bills/generate", headers=admin, json={"period": period})
        for b in bills_of(client, admin, lease["id"]):
            if b["period"] == period and b["type"] not in ("deposit",) and b["status"] in ("unpaid", "partial"):
                client.post(
                    f"/api/v1/bills/{b['id']}/pay",
                    headers=admin,
                    json={"amount": str(b["amount_due"] - b["amount_received"]), "pay_method": "cash"},
                )
    client.post("/api/v1/bills/generate", headers=admin, json={"period": cur_period})

    utility = next(
        (b for b in bills_of(client, admin, lease["id"]) if b["type"] == "utility" and b["period"] == cur_period),
        None,
    )
    assert utility is not None, "非月付合同当月应有独立水电/固定费账单"
    client.post(f"/api/v1/bills/{utility['id']}/pay", headers=admin, json={"amount": "20", "pay_method": "cash"})

    settlement = client.post(
        f"/api/v1/leases/{lease['id']}/checkout", headers=admin, json={"compensation": "0"}
    ).json()["data"]

    occupied, days_in_month = occupied_days_in(cur_period, date.fromisoformat(lease["start_date"]), TODAY)
    prorated_fixed = prorate(50, occupied, days_in_month)

    util_after = client.get(f"/api/v1/bills/{utility['id']}", headers=admin).json()["data"]
    assert util_after["status"] != "voided"
    assert util_after["amount_due"] == max(float(prorated_fixed), 20.0)
    # 周期租金单已覆盖当月租金 → 租金不再重复收；固定费多退少补随押金结算
    assert settlement["unpaid_total"] == round(max(float(prorated_fixed) - 20.0, 0.0), 2)
    # 年付周期单被截断到退租日：预付的未住月份转 overpaid 随押金退还
    cycle = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "rent")
    cycle_overpaid = round(cycle["amount_received"] - _cycle_target_to_checkout(lease, TODAY), 2)
    assert settlement["overpaid"] == cycle_overpaid
    assert settlement["refund"] == round(1000.0 - settlement["unpaid_total"] + cycle_overpaid, 2)


def test_checkout_adjusts_fully_paid_utility_bill(client, admin, base_data):
    """已全额收清的当月水电/固定费单：折算后多缴的部分随押金退还，不再重复收费。"""
    # 年付：理由同上一个用例——季付在每月 1~4 号跑时当月是周期起始月，断言会随日期翻脸
    lease = _lease(client, admin, base_data, cycle="yearly", fixed=[{"name": "网络", "amount": 50}])
    cur_period = TODAY.strftime("%Y-%m")

    start = date.fromisoformat(lease["start_date"])
    total = (TODAY.year * 12 + TODAY.month) - (start.year * 12 + start.month)
    for offset in range(total):
        y, m = divmod(start.year * 12 + start.month - 1 + offset, 12)
        period = f"{y:04d}-{m + 1:02d}"
        client.post("/api/v1/bills/generate", headers=admin, json={"period": period})
        for b in bills_of(client, admin, lease["id"]):
            if b["period"] == period and b["type"] not in ("deposit",) and b["status"] in ("unpaid", "partial"):
                client.post(
                    f"/api/v1/bills/{b['id']}/pay",
                    headers=admin,
                    json={"amount": str(b["amount_due"] - b["amount_received"]), "pay_method": "cash"},
                )
    client.post("/api/v1/bills/generate", headers=admin, json={"period": cur_period})
    utility = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "utility" and b["period"] == cur_period)
    client.post(
        f"/api/v1/bills/{utility['id']}/pay", headers=admin, json={"amount": str(utility["amount_due"]), "pay_method": "cash"}
    )

    settlement = client.post(
        f"/api/v1/leases/{lease['id']}/checkout", headers=admin, json={"compensation": "0"}
    ).json()["data"]

    occupied, days_in_month = occupied_days_in(cur_period, start, TODAY)
    prorated_fixed = prorate(50, occupied, days_in_month)
    # 年付周期单截断的预付未住月份 + 当月固定费多缴，全部并入 overpaid
    cycle = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "rent")
    cycle_overpaid = round(cycle["amount_received"] - _cycle_target_to_checkout(lease, TODAY), 2)
    assert settlement["overpaid"] == round(cycle_overpaid + 50.0 - float(prorated_fixed), 2)
    assert settlement["unpaid_total"] == 0.0, "当月费用已收清，不能再生成结算单重复收"
    assert settlement["refund"] == round(1000.0 + cycle_overpaid + 50.0 - float(prorated_fixed), 2)


def test_checkout_does_not_double_count_unpaid_compensation_bill(client, admin, base_data):
    """先开赔偿账单、退租又传 compensation：只从押金扣一次，账单照常追缴。"""
    lease = _lease(client, admin, base_data)
    prev_period, cur_period = _prev_and_cur_period()

    # 出上月账并结清；当月不出账 → 退租时结算单按天折算当月租金，属正常欠缴
    client.post("/api/v1/bills/generate", headers=admin, json={"period": prev_period})
    for b in bills_of(client, admin, lease["id"]):
        if b["period"] == prev_period and b["type"] not in ("deposit",) and b["status"] in ("unpaid", "partial"):
            client.post(
                f"/api/v1/bills/{b['id']}/pay",
                headers=admin,
                json={"amount": str(b["amount_due"] - b["amount_received"]), "pay_method": "cash"},
            )
    client.post(
        "/api/v1/bills",
        headers=admin,
        json={"lease_id": lease["id"], "type": "compensation", "amount_due": "200", "due_date": TODAY.isoformat()},
    )
    settlement = client.post(
        f"/api/v1/leases/{lease['id']}/checkout", headers=admin, json={"compensation": "200"}
    ).json()["data"]

    occupied, days_in_month = occupied_days_in(cur_period, date.fromisoformat(lease["start_date"]), TODAY)
    prorated = prorate(1000, occupied, days_in_month)
    # 押金 1000 - 当月折算租金 - 赔偿 200；赔偿账单的 200 不再进欠缴重复扣
    assert settlement["unpaid_total"] == float(prorated)
    assert settlement["refund"] == round(1000.0 - float(prorated) - 200.0, 2)
    assert "赔偿账单" in settlement["note"]
    comp_bill = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "compensation")
    assert comp_bill["status"] != "voided"


def test_checkout_truncates_unpaid_cycle_bill(client, admin, base_data):
    """季付合同周期中段退租：未收周期单截断到退租账期，不再按整周期追缴。"""
    lease = _lease(client, admin, base_data, cycle="quarterly", start_days_ago=90, pay_deposit=True)
    # 手动造一张季付周期单：出账月=7 月，覆盖 7-9 月，未收
    from app.models.models import Bill
    from app.domain.charges import Charges
    from app.utils.seq import next_no
    from app.core.database import SessionLocal
    # 直接通过 API 造数据不可行（generate 按今天算），改用 service 层
    db = SessionLocal()
    try:
        from app.models.models import Lease as LeaseModel
        lm = db.get(LeaseModel, lease["id"])
        bill = Bill(
            bill_no=next_no(db, "ZD"), lease_id=lm.id, room_id=lm.room_id, type="rent",
            period="2026-07", amount_received=0, due_date=date(2026, 7, 1), status="unpaid",
        )
        Charges.single("rent", 3000).set_meta(cycle_months=3, cycle_end="2026-09").apply_to(bill)
        db.add(bill)
        db.commit()
    finally:
        db.close()

    settlement = client.post(
        f"/api/v1/leases/{lease['id']}/checkout", headers=admin,
        json={"compensation": "0", "checkout_date": "2026-09-15"},
    ).json()["data"]

    assert settlement["unpaid_total"] == 2500.0, "7、8 月整月 + 9 月折算 500，共 2500"
    assert settlement["refund"] == round(1000.0 - 2500.0, 2)


def test_checkout_truncates_paid_cycle_bill(client, admin, base_data):
    """预收的周期单中段退租：覆盖退租后月份的已收租金转 overpaid 随押金退还。"""
    lease = _lease(client, admin, base_data, cycle="quarterly", start_days_ago=90, pay_deposit=True)
    from app.models.models import Bill
    from app.domain.charges import Charges
    from app.utils.seq import next_no
    from app.core.database import SessionLocal
    db = SessionLocal()
    try:
        from app.models.models import Lease as LeaseModel
        lm = db.get(LeaseModel, lease["id"])
        bill = Bill(
            bill_no=next_no(db, "ZD"), lease_id=lm.id, room_id=lm.room_id, type="rent",
            period="2026-07", amount_received=3000, due_date=date(2026, 7, 1), status="paid",
            paid_at=date(2026, 7, 1),
        )
        Charges.single("rent", 3000).set_meta(cycle_months=3, cycle_end="2026-09").apply_to(bill)
        db.add(bill)
        db.commit()
    finally:
        db.close()

    settlement = client.post(
        f"/api/v1/leases/{lease['id']}/checkout", headers=admin,
        json={"compensation": "0", "checkout_date": "2026-09-15"},
    ).json()["data"]

    assert settlement["overpaid"] == 500.0, "预收的 9 月下半月 500 转多缴"
    assert settlement["unpaid_total"] == 0.0
    assert settlement["refund"] == 1500.0, "押金 1000 + 多缴 500"
    bills = bills_of(client, admin, lease["id"])
    cycle = next(b for b in bills if b["type"] == "rent" and b["period"] == "2026-07")
    assert cycle["status"] == "paid" and cycle["amount_due"] == 2500.0
