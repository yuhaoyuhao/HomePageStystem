"""退租结算公平性与幂等键作用域的回归测试。

对应质量审计（4 代理全面验证）确认的三个资金 P1/P2：
1. 幂等键跨账单复用必须 409 冲突，不能静默重放别的账单的结果
2. 退租时「部分收款」的当期租金单要按天折算（否则租客被按整月多收）
3. 已收款的当期租金单不作废（否则已收的钱蒸发），多缴并入押金退还
4. 未收赔偿账单 + compensation 参数不再双扣
"""
from datetime import timedelta
from decimal import Decimal

from conftest import TODAY, bills_of, deposit_bill_of, month_str
from app.core.database import SessionLocal
from app.domain.periods import occupied_days_in, prorate
from app.models.models import Bill, PaymentRecord
from datetime import date


def _lease(client, admin, base_data, *, start_days_ago=65, pay_deposit=True, start=None):
    payload = {
        "room_id": base_data["room2"],
        "tenant_id": base_data["tenant_id"],
        "start_date": (start or TODAY - timedelta(days=start_days_ago)).isoformat(),
        "end_date": (TODAY + timedelta(days=300)).isoformat(),
        "rent_price": "1000",
        "deposit": "1000",
        "payment_day": 1,
    }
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


def test_checkout_adjusts_fully_paid_rent_bill(client, admin, base_data):
    """已全额收清的当月租金单：折算后多缴的部分随押金退还，不再重复收费。"""
    start = TODAY.replace(day=1)
    lease = _lease(client, admin, base_data, start=start)
    cur_period = TODAY.strftime("%Y-%m")
    client.post("/api/v1/bills/generate", headers=admin, json={"period": cur_period})
    rent = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "rent" and b["period"] == cur_period)
    client.post(
        f"/api/v1/bills/{rent['id']}/pay", headers=admin, json={"amount": str(rent["amount_due"]), "pay_method": "cash"}
    )

    settlement = client.post(
        f"/api/v1/leases/{lease['id']}/checkout", headers=admin, json={"compensation": "0"}
    ).json()["data"]

    occupied, days_in_month = occupied_days_in(cur_period, start, TODAY)
    prorated = prorate(1000, occupied, days_in_month)
    expect_overpaid = round(1000.0 - float(prorated), 2)
    assert settlement["overpaid"] == expect_overpaid
    assert settlement["unpaid_total"] == 0.0, "当月租金已收清，不能再生成结算单重复收"
    assert settlement["refund"] == round(1000.0 + expect_overpaid, 2)
    after = next(b for b in bills_of(client, admin, lease["id"]) if b["id"] == rent["id"])
    assert after["amount_due"] == float(prorated) and after["status"] == "paid"


def test_checkout_deducts_prior_manual_compensation_bill_from_deposit(client, admin, base_data):
    """先开赔偿账单、退租又传 compensation：两张都是真实的赔偿，都从押金扣。

    规则变化（D3，2026-10）：以前退租前手工开的赔偿单「不从押金扣、单独追缴」，本用例断言
    欠缴里不含它、note 提示「会继续单独追缴」。现在退租的押金抵扣范围是该合同全部未结清的
    租客应付单，手工单在结果里单独列出（manual_offset_bills），由预览提醒房东别重复填赔偿。
    """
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
    manual = client.post(
        "/api/v1/bills",
        headers=admin,
        json={"lease_id": lease["id"], "type": "compensation", "amount_due": "200", "due_date": TODAY.isoformat()},
    ).json()["data"]
    settlement = client.post(
        f"/api/v1/leases/{lease['id']}/checkout", headers=admin, json={"compensation": "200"}
    ).json()["data"]

    occupied, days_in_month = occupied_days_in(cur_period, date.fromisoformat(lease["start_date"]), TODAY)
    prorated = prorate(1000, occupied, days_in_month)
    # 押金 1000 − 当月折算租金 − 手工赔偿单 200（欠缴）− 结算参数赔偿 200
    assert settlement["unpaid_total"] == round(float(prorated) + 200.0, 2)
    assert settlement["refund"] == round(1000.0 - float(prorated) - 200.0 - 200.0, 2)
    assert [r["bill_id"] for r in settlement["manual_offset_bills"]] == [manual["id"]]
    assert "从押金中扣除" in settlement["note"] and "继续单独追缴" not in settlement["note"]
    # 押金 1000 不够扣 966.67 + 200 + 200：手工赔偿单（账期同为当月、id 更早）先于结算单抵扣、
    # 结清；本次新开的赔偿单排在最后，押金用完后留待追缴
    by_id = {b["id"]: b for b in bills_of(client, admin, lease["id"]) if b["type"] == "compensation"}
    assert len(by_id) == 2 and by_id[manual["id"]]["status"] == "paid"


def test_checkout_does_not_charge_future_period_shortfall_to_deposit(client, admin, base_data):
    """未来账期只交了一部分就退租：未收部分不能从押金里扣。

    人已经离开，未来账期不追缴——那笔没收的 200 元不是租客欠款，更不该从押金
    抵扣。修复前它被算进欠缴合计：押金 1000 被扣穿、refund 变成负数、一张退款单
    都不开，租客的钱无声消失，而结算提示只说「预收 800 不自动退」，与实际扣款金额
    完全对不上。保留的 partial 单还会让自检 terminated_unpaid 报红，工作台红条常驻。
    """
    start = TODAY.replace(day=1)  # 起租=当月 1 号，上月无账、当月应收整月 1000
    lease = _lease(client, admin, base_data, start=start, pay_deposit=True)
    # 当月账单不收（退租时按天折算），下月账单只交 800
    client.post("/api/v1/bills/generate", headers=admin, json={"period": TODAY.strftime("%Y-%m")})
    client.post("/api/v1/bills/generate", headers=admin, json={"period": month_str(1)})
    next_bill = next(
        b for b in bills_of(client, admin, lease["id"])
        if b["period"] == month_str(1) and b["type"] == "rent"
    )
    client.post(
        f"/api/v1/bills/{next_bill['id']}/pay", headers=admin,
        json={"amount": "800", "pay_method": "cash"},
    )

    settlement = client.post(
        f"/api/v1/leases/{lease['id']}/checkout", headers=admin, json={"compensation": "0"}
    ).json()["data"]

    # 当月按天折算的应收才是欠缴；未来账期未收的 200 不进欠缴
    occupied, days_in_month = occupied_days_in(
        TODAY.strftime("%Y-%m"), start, TODAY
    )
    expect_unpaid = round(float(prorate(1000, occupied, days_in_month)), 2)
    assert settlement["unpaid_total"] == expect_unpaid, (
        f"未来账期未收部分不该进欠缴：期望 {expect_unpaid}，实际 {settlement['unpaid_total']}"
    )
    # 押金 1000 - 当月折算欠缴 → 正数退款，且真的开出退款单
    expect_refund = round(1000.0 - expect_unpaid, 2)
    assert settlement["refund"] == expect_refund
    assert settlement["refund_bill_pending"] is True
    refund_bill = next(
        (b for b in bills_of(client, admin, lease["id"]) if b["type"] == "deposit_refund"), None
    )
    assert refund_bill is not None, f"押金应退 {expect_refund}，却没有退款单"
    assert refund_bill["amount_due"] == expect_refund
    # 提示与实际扣款对得上：只有当押金不足以抵扣欠缴时才提示补缴
    if expect_refund <= 0:
        assert "押金" in settlement["note"] and str(abs(expect_refund)) in settlement["note"]

    # 保留的预收挂账单不应让自检报红
    data = client.get("/api/v1/system/invariants", headers=admin).json()["data"]
    broken = {c["key"]: c["samples"] for c in data["checks"] if not c["ok"]}
    assert not broken, f"预收挂账是合法状态，不该让自检报红：{broken}"
    # 未来账期也不该计入工作台逾期欠款
    stats = client.get("/api/v1/dashboard/stats", headers=admin).json()["data"]
    assert stats["kpi"]["overdue_amount"] == 0.0, (
        f"未来账期未收不该算逾期：{stats['kpi']}"
    )


def test_checkout_preserves_future_bill_with_refunded_payment_history(client, admin, base_data):
    lease = _lease(client, admin, base_data, start=TODAY.replace(day=1))
    for offset in (1, 2):
        response = client.post("/api/v1/bills/generate", headers=admin, json={"period": month_str(offset)})
        assert response.status_code == 200, response.text
    historical = _bill_by_period(client, admin, lease["id"], month_str(1))
    unused = _bill_by_period(client, admin, lease["id"], month_str(2))
    response = client.post(
        f"/api/v1/bills/{historical['id']}/pay", headers=admin,
        json={"amount": str(historical["amount_due"]), "pay_method": "cash"},
    )
    assert response.status_code == 200, response.text
    with SessionLocal() as db:
        bill = db.get(Bill, historical["id"])
        payment = db.query(PaymentRecord).filter(PaymentRecord.bill_id == bill.id).one()
        db.add(PaymentRecord(
            bill_id=bill.id, amount=-payment.amount, pay_method=payment.pay_method,
            direction="out", paid_at=payment.paid_at, refund_of_payment_id=payment.id,
            refund_effect="restore_due",
        ))
        bill.amount_received = Decimal("0")
        bill.status = "unpaid"
        bill.paid_at = None
        db.commit()

    response = client.post(f"/api/v1/bills/{historical['id']}/void", headers=admin)
    assert response.status_code == 400, response.text
    response = client.post(f"/api/v1/leases/{lease['id']}/checkout", headers=admin, json={"compensation": "0"})
    assert response.status_code == 200, response.text
    with SessionLocal() as db:
        preserved = db.get(Bill, historical["id"])
        assert preserved.status != "voided"
        assert preserved.amount_due == Decimal("0")
        assert db.get(Bill, unused["id"]).status == "voided"
        payments = db.query(PaymentRecord).filter(PaymentRecord.bill_id == historical["id"]).all()
        assert len(payments) == 2
        assert {record.direction for record in payments} == {"in", "out"}
        assert sum(record.amount for record in payments) == Decimal("0")
    response = client.post(
        f"/api/v1/bills/{historical['id']}/pay", headers=admin,
        json={"amount": "1", "pay_method": "cash"},
    )
    assert response.status_code == 400, response.text


def test_partial_future_prepayment_can_be_returned_without_reopening_due(client, admin, base_data):
    lease = _lease(client, admin, base_data, start=TODAY.replace(day=1))
    result = client.post("/api/v1/bills/generate", headers=admin, json={"period": month_str(1)})
    assert result.status_code == 200, result.text
    future = _bill_by_period(client, admin, lease["id"], month_str(1))
    paid = client.post(f"/api/v1/bills/{future['id']}/pay", headers=admin, json={"amount": "100", "pay_method": "cash"})
    assert paid.status_code == 200, paid.text
    source = paid.json()["data"]["payment"]["id"]
    checkout = client.post(f"/api/v1/leases/{lease['id']}/checkout", headers=admin, json={"compensation": "0"})
    assert checkout.status_code == 200, checkout.text
    returned = client.post(f"/api/v1/bills/{future['id']}/payments/{source}/refund", headers=admin, json={
        "amount": "100", "pay_method": "cash", "effect": "discount", "idempotency_key": "return-future-prepayment",
    })
    assert returned.status_code == 200, returned.text
    bill = returned.json()["data"]["bill"]
    assert (bill["amount_due"], bill["amount_received"], bill["status"]) == (0, 0, "paid")
