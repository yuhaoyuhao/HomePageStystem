"""全链路：登录 → 房源/租客 → 签约 → 抄表 → 出账 → 收款 → 工作台 → 退租结算 → 报表。"""
from datetime import timedelta

from conftest import (
    CUR_MONTH_STR,
    DAYS_IN_CUR_MONTH,
    PREV_MONTH,
    STAFF_PASSWORD,
    TODAY,
    bills_of,
    deposit_bill_of,
    pay_off,
)

from app.domain.periods import prorate


def test_auth_and_permission(client, admin):
    assert client.get("/api/v1/auth/me", headers=admin).json()["data"]["username"] == "admin"
    assert client.post("/api/v1/auth/login", json={"username": "admin", "password": "wrong"}).status_code == 400
    assert client.get("/api/v1/rooms").status_code == 401

    r = client.post(
        "/api/v1/users",
        headers=admin,
        json={"username": "staff1", "real_name": "房管员小王", "password": STAFF_PASSWORD, "role": "staff"},
    )
    assert r.status_code == 200, r.text
    r = client.post("/api/v1/auth/login", json={"username": "staff1", "password": STAFF_PASSWORD})
    staff = {"Authorization": f"Bearer {r.json()['data']['access_token']}"}
    # 管理员设的初始密码要先改掉才能干活
    assert client.get("/api/v1/rooms", headers=staff).status_code == 403
    client.put(
        "/api/v1/auth/password",
        headers=staff,
        json={"old_password": STAFF_PASSWORD, "new_password": "Staff#Changed2026"},
    )
    r = client.post("/api/v1/auth/login", json={"username": "staff1", "password": "Staff#Changed2026"})
    staff = {"Authorization": f"Bearer {r.json()['data']['access_token']}"}

    assert client.get("/api/v1/rooms", headers=staff).status_code == 200
    assert client.get("/api/v1/users", headers=staff).status_code == 403
    assert client.get("/api/v1/logs", headers=staff).status_code == 403


def test_room_and_tenant(client, admin, base_data):
    r = client.post(
        "/api/v1/rooms",
        json={"courtyard_id": base_data["courtyard_id"], "room_no": "101", "rent_price": "999"},
        headers=admin,
    )
    assert r.status_code == 400, "同院落房间号必须唯一"

    r = client.get(f"/api/v1/tenants/{base_data['tenant_id']}", headers=admin)
    data = r.json()["data"]
    assert "****" in data["id_card_masked"] and "199001011234" not in data["id_card_masked"]
    assert data["id_card_no"] is None, "详情默认不返回证件号原文"


def test_full_billing_flow(client, admin, base_data):
    room1, room2, tenant_id = base_data["room1"], base_data["room2"], base_data["tenant_id"]

    # ---------- 签约 ----------
    start, end = TODAY - timedelta(days=65), TODAY + timedelta(days=300)
    r = client.post(
        "/api/v1/leases",
        headers=admin,
        json={
            "room_id": room1,
            "tenant_id": tenant_id,
            "start_date": start.isoformat(),
            "end_date": end.isoformat(),
            "rent_price": "1200",
            "deposit": "1200",
            "payment_cycle": "monthly",
            "payment_day": 1,
        },
    )
    assert r.status_code == 200, r.text
    lease1 = r.json()["data"]
    assert lease1["status"] == "active" and lease1["lease_no"].startswith("HT")

    target = next(
        rm
        for rm in client.get("/api/v1/rooms", headers=admin, params={"keyword": "101"}).json()["data"]["items"]
        if rm["room_no"] == "101"
    )
    assert target["status"] == "rented" and target["current_lease"]["tenant_name"] == "张三"

    # 押金账单随签约生成
    deposit = deposit_bill_of(client, admin, lease1["id"])
    assert deposit is not None and deposit["amount_due"] == 1200.0 and deposit["status"] == "unpaid"
    pay_off(client, admin, deposit["id"], "1200")

    # 时间段重叠拦截
    r = client.post(
        "/api/v1/leases",
        headers=admin,
        json={
            "room_id": room1,
            "tenant_id": tenant_id,
            "start_date": (TODAY + timedelta(days=10)).isoformat(),
            "end_date": end.isoformat(),
            "rent_price": "1200",
            "deposit": "1200",
        },
    )
    assert r.status_code == 400

    # ---------- 抄表 ----------
    # 规则变化（ADR-0010）：水表不再新录（水费按人计），抄表流程改用电表（院落电价 1.20）
    r = client.post(
        "/api/v1/meter-readings",
        headers=admin,
        json={"room_id": room1, "meter_type": "electric", "reading": "100", "reading_date": PREV_MONTH.replace(day=1).isoformat()},
    )
    assert r.status_code == 200 and r.json()["data"]["usage_amount"] is None

    r = client.post(
        "/api/v1/meter-readings",
        headers=admin,
        json={"room_id": room1, "meter_type": "electric", "reading": "115", "reading_date": TODAY.replace(day=1).isoformat()},
    )
    data = r.json()["data"]
    assert float(data["usage_amount"]) == 15.0 and float(data["amount"]) == 18.0

    r = client.post(
        "/api/v1/meter-readings",
        headers=admin,
        json={"room_id": room1, "meter_type": "electric", "reading": "120", "reading_date": TODAY.isoformat()},
    )
    assert r.status_code == 400, "同月同表重复录入应被拦截"

    # ---------- 出账（月付：租金 + 水电合并成一条） ----------
    r = client.post("/api/v1/bills/generate", headers=admin, json={"period": CUR_MONTH_STR})
    created = r.json()["data"]
    assert created["created_count"] == 1 and created["created"][0]["type"] == "rent"
    assert client.post("/api/v1/bills/generate", headers=admin, json={"period": CUR_MONTH_STR}).json()["data"]["created_count"] == 0

    data = client.get("/api/v1/bills", headers=admin, params={"period": CUR_MONTH_STR, "type": "rent"}).json()["data"]
    assert len(data["items"]) == 1
    combined = data["items"][0]
    assert combined["type_label"] == "租金+水电"
    assert combined["detail"]["rent"] == 1200.0 and combined["detail"]["electric"] == 18.0
    assert combined["amount_due"] == 1218.0

    # ---------- 收款：部分 → 幂等 → 超额拦截 → 结清 ----------
    r = client.post(
        f"/api/v1/bills/{combined['id']}/pay",
        headers=admin,
        json={"amount": "500", "pay_method": "cash", "idempotency_key": "test-pay-1"},
    )
    assert r.json()["data"]["bill"]["status"] == "partial"
    r = client.post(
        f"/api/v1/bills/{combined['id']}/pay",
        headers=admin,
        json={"amount": "500", "pay_method": "cash", "idempotency_key": "test-pay-1"},
    )
    assert r.json()["data"]["duplicated"] is True and r.json()["data"]["bill"]["amount_received"] == 500.0
    assert client.post(f"/api/v1/bills/{combined['id']}/pay", headers=admin, json={"amount": "800", "pay_method": "wechat"}).status_code == 400
    r = client.post(f"/api/v1/bills/{combined['id']}/pay", headers=admin, json={"amount": "718", "pay_method": "wechat"})
    assert r.json()["data"]["bill"]["status"] == "paid"

    # ---------- 工作台 ----------
    kpi = client.get("/api/v1/dashboard/stats", headers=admin).json()["data"]["kpi"]
    assert kpi["month_due"] == 1218.0, "押金是负债，不能计入当月应收"
    assert kpi["month_received"] == 1218.0
    assert kpi["recovery_rate"] == 100.0
    assert kpi["occupancy_rate"] == 50.0

    # ---------- 抄表页：账单已结清 → 读数锁定 ----------
    sheet = client.get(
        "/api/v1/meter-readings/sheet", headers=admin, params={"period": CUR_MONTH_STR, "courtyard_id": base_data["courtyard_id"]}
    ).json()["data"]
    row1 = next(row for row in sheet if row["room_no"] == "101")
    assert row1["electric"]["reading"] == 115.0 and row1["electric"]["usage"] == 15.0 and row1["electric"]["locked"] is True

    # ---------- 退租结算：押金实收才退 ----------
    # 租客不能同时持有两份生效中合同，第二份合同换一个新租客
    second_start = TODAY - timedelta(days=10)
    tenant2 = client.post(
        "/api/v1/tenants", headers=admin, json={"name": "李四", "phone": "13800000002"}
    ).json()["data"]["id"]
    lease2 = client.post(
        "/api/v1/leases",
        headers=admin,
        json={
            "room_id": room2,
            "tenant_id": tenant2,
            "start_date": second_start.isoformat(),
            "end_date": (TODAY + timedelta(days=350)).isoformat(),
            "rent_price": "1000",
            "deposit": "1000",
        },
    ).json()["data"]
    pay_off(client, admin, deposit_bill_of(client, admin, lease2["id"])["id"], "1000")

    # 期望值走生产同一个折算函数，断言精确到分
    occupied_days = (TODAY - max(TODAY.replace(day=1), second_start)).days + 1
    prorated = float(prorate(1000, occupied_days, DAYS_IN_CUR_MONTH))
    expected_refund = round(1000 - prorated, 2)

    settlement = client.post(f"/api/v1/leases/{lease2['id']}/checkout", headers=admin, json={"compensation": "0"}).json()["data"]
    assert settlement["occupied_days"] == occupied_days
    assert settlement["prorated_rent"] == prorated
    assert settlement["refund"] == expected_refund
    assert settlement["refund_bill_pending"] is True

    room = next(rm for rm in client.get("/api/v1/rooms", headers=admin, params={"keyword": "102"}).json()["data"]["items"] if rm["room_no"] == "102")
    assert room["status"] == "vacant"

    lease2_bills = bills_of(client, admin, lease2["id"])
    rent_bills = [b for b in lease2_bills if b["type"] == "rent" and b["status"] != "voided"]
    assert len(rent_bills) == 1 and rent_bills[0]["amount_due"] == prorated
    refunds = [b for b in lease2_bills if b["type"] == "deposit_refund"]
    assert len(refunds) == 1 and refunds[0]["amount_due"] == expected_refund

    # 押金退还走 refund 接口，不走收款
    assert client.post(f"/api/v1/bills/{refunds[0]['id']}/pay", headers=admin, json={"amount": "1", "pay_method": "cash"}).status_code == 400
    r = client.post(f"/api/v1/bills/{refunds[0]['id']}/refund", headers=admin, json={"pay_method": "cash"})
    assert r.status_code == 200 and r.json()["data"]["bill"]["status"] == "paid"

    ledger = client.get("/api/v1/reports/deposit", headers=admin).json()["data"]["summary"]
    assert ledger["collected"] == 2200.0
    assert ledger["refunded"] == expected_refund
    assert ledger["pending_refund"] == 0.0

    # ---------- 逾期与账龄 ----------
    r = client.post(
        "/api/v1/bills",
        headers=admin,
        json={
            "lease_id": lease1["id"],
            "type": "other",
            "amount_due": "100",
            "due_date": (TODAY - timedelta(days=40)).isoformat(),
            "period": CUR_MONTH_STR,
            "remark": "换锁费",
        },
    )
    assert r.status_code == 200, r.text
    stats = client.get("/api/v1/dashboard/stats", headers=admin).json()["data"]
    assert stats["kpi"]["overdue_amount"] >= 100.0
    assert any(b["count"] >= 1 and b["min"] <= 40 <= b["max"] for b in stats["aging"])

    # ---------- 黑名单 ----------
    tenant2 = client.post("/api/v1/tenants", headers=admin, json={"name": "李四", "phone": "13800000002"}).json()["data"]["id"]
    client.put(f"/api/v1/tenants/{tenant2}/blacklist", headers=admin, json={"is_blacklist": True, "remark": "历史欠租"})
    payload = {
        "room_id": room2,
        "tenant_id": tenant2,
        "start_date": (TODAY + timedelta(days=5)).isoformat(),
        "end_date": (TODAY + timedelta(days=200)).isoformat(),
        "rent_price": "1000",
        "deposit": "1000",
    }
    assert client.post("/api/v1/leases", headers=admin, json=payload).status_code == 400
    assert client.post("/api/v1/leases", headers=admin, json={**payload, "force": True}).status_code == 200

    # ---------- 续约 ----------
    r = client.post(
        f"/api/v1/leases/{lease1['id']}/renew",
        headers=admin,
        json={"end_date": (end + timedelta(days=365)).isoformat(), "rent_price": "1300"},
    )
    renewed = r.json()["data"]
    assert renewed["status"] == "pending" and float(renewed["rent_price"]) == 1300.0

    # ---------- 日志 / 参数 / 报表 / 导出 ----------
    assert client.get("/api/v1/logs", headers=admin).json()["data"]["total"] > 0
    assert "company_name" in client.get("/api/v1/config", headers=admin).json()["data"]
    assert client.put("/api/v1/config", headers=admin, json={"items": {"company_name": "某某平房公寓"}}).status_code == 200
    assert client.put("/api/v1/config", headers=admin, json={"items": {"last_lease_sync": "x"}}).status_code == 400

    income = client.get("/api/v1/reports/income", headers=admin).json()["data"]
    assert len(income["rows"]) == 12 and "cost" in income["total"]
    assert client.get("/api/v1/reports/occupancy", headers=admin).status_code == 200
    assert client.get("/api/v1/reports/vacancy", headers=admin).status_code == 200

    r = client.get("/api/v1/bills/export", headers=admin)
    assert r.status_code == 200 and len(r.content) > 500 and "spreadsheetml" in r.headers["content-type"]

    assert len(client.get(f"/api/v1/rooms/{room1}/detail", headers=admin).json()["data"]["leases"]) >= 1
    assert len(client.get("/api/v1/rooms/board", headers=admin).json()["data"]["courtyards"]) == 1


def test_deposit_ledger_separates_overpaid_refund(client, admin, base_data):
    """多缴退还不是押金，押金台账必须拆开：「在手押金」不能被扣成负数。

    当月整月租金 1000 收清、押金 1000，月初（起租日当天）退租：租金折算到 1 天后多缴，与押金
    一并开退款单。台账里 refunded 只算押金那 1000（多缴记 refunded_overpaid），
    在手押金保持 1000；未登记退款时待退押金也只算押金，多缴单列——否则「在手押金
    = 累计收取 − 累计退还」会把多缴当押金支出，KPI 显示负数、押金对账不平。
    """
    start = TODAY.replace(day=1)
    r = client.post("/api/v1/leases", headers=admin, json={
        "room_id": base_data["room1"], "tenant_id": base_data["tenant_id"],
        "start_date": start.isoformat(),
        "end_date": (start + timedelta(days=300)).isoformat(),
        "rent_price": "1000", "deposit": "1000",
    })
    assert r.status_code == 200, r.text
    lease = r.json()["data"]
    pay_off(client, admin, deposit_bill_of(client, admin, lease["id"])["id"], "1000")
    client.post("/api/v1/bills/generate", headers=admin, json={"period": lease["start_date"][:7]})
    rent = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "rent")
    pay_off(client, admin, rent["id"], "1000")

    settlement = client.post(
        f"/api/v1/leases/{lease['id']}/checkout", headers=admin,
        json={"compensation": "0", "checkout_date": start.isoformat()},
    ).json()["data"]
    overpaid = settlement["overpaid"]
    assert overpaid > 0, "整月租金收清、起租日当天退租必然产生多缴"
    refund_bill = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "deposit_refund")
    assert refund_bill["amount_due"] == settlement["refund"] > 1000.0

    ledger = client.get("/api/v1/reports/deposit", headers=admin).json()["data"]
    summary = ledger["summary"]
    assert summary["collected"] == 1000.0
    assert summary["refunded"] == 0.0, "还没登记退款"
    assert summary["holding"] == 1000.0, f"在手押金被多缴扣成负数：{summary}"
    assert summary["pending_refund"] == 1000.0, f"待退押金不该含多缴：{summary}"
    assert summary["pending_overpaid"] == float(overpaid)
    row = next(r for r in ledger["rows"] if r["id"] == refund_bill["id"])
    assert row["overpaid"] == float(overpaid), "明细行要标出这张退款单含多缴"

    # 登记全额退款：在手押金归零，多缴单独核销
    r = client.post(
        f"/api/v1/bills/{refund_bill['id']}/refund",
        headers=admin,
        json={"amount": str(refund_bill["amount_due"]), "pay_method": "cash"},
    )
    assert r.status_code == 200, r.text
    summary = client.get("/api/v1/reports/deposit", headers=admin).json()["data"]["summary"]
    assert summary["refunded"] == 1000.0
    assert summary["refunded_overpaid"] == float(overpaid)
    assert summary["holding"] == 0.0
    assert summary["pending_refund"] == 0.0 and summary["pending_overpaid"] == 0.0
