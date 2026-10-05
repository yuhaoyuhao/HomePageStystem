"""用例执行（第二批上）：PAY / REFUND / DEPOSIT / CHECKOUT —— 资金收付与退租结算。

对应 docs/testing/金额逻辑黑盒测试用例.md。函数名带用例编号，失败即该用例不通过。
依赖第一批的基线构造思路：房间/租客会被基线合同占用，另签合同要用 blanks + free。

跑法（业务日期冻结到 2026-09-29，与文档算例一致；CHECKOUT 组的 966.67 等折算数
只在冻结时钟下成立，不冻结跨天就会集体误报）：

    TEST_TODAY=2026-09-29 TEST_DATABASE_URL="mysql+pymysql://root:root@127.0.0.1:3307/rental_test?charset=utf8mb4" \
      ../.venv/bin/python -m pytest tests/test_money_cases2.py -v
"""
from datetime import date, timedelta
from decimal import Decimal

import pytest

from conftest import TODAY, bills_of, month_str

CUR = TODAY.strftime("%Y-%m")
NEXT = month_str(1)


@pytest.fixture()
def env(client, admin):
    """基线：院落 + 房间 101(A 月付押金1000) + 102(B 月付 1500) + 103 + 空白房 104/105/106 + 自由租客。"""
    # 规则变化（ADR-0010）：水表不再新录，抄表算例改用电表（院落电价设成默认水价 5.00，
    # 数字不变）；签约默认电费押金不在这组冻结算例的口径内，默认值设 0（电费押金的用例见
    # test_electric_deposit_water_fee.py 与文档 DEPOSIT-013~019）
    cy = client.post("/api/v1/courtyards", headers=admin,
                     json={"name": "测试小院", "address": "测试路 1 号", "electric_price": "5.00"}).json()["data"]
    assert client.put("/api/v1/config", headers=admin,
                      json={"items": {"electric_deposit_default": "0"}}).status_code == 200

    def room(no):
        return client.post("/api/v1/rooms", headers=admin,
                           json={"courtyard_id": cy["id"], "room_no": no, "rent_price": "1000"}).json()["data"]

    r101, r102, r103 = room("101"), room("102"), room("103")
    blanks = [room(f"1{n:02d}") for n in (4, 5, 6)]
    t1 = client.post("/api/v1/tenants", headers=admin,
                     json={"name": "张三", "phone": "13800000001"}).json()["data"]
    t2 = client.post("/api/v1/tenants", headers=admin,
                     json={"name": "李四", "phone": "13800000002"}).json()["data"]
    t3 = client.post("/api/v1/tenants", headers=admin,
                     json={"name": "王五", "phone": "13800000003"}).json()["data"]
    free = [client.post("/api/v1/tenants", headers=admin,
                        json={"name": f"租客{i}", "phone": f"139000000{i:02d}"}).json()["data"]
            for i in (1, 2, 3, 4)]

    def lease(room_id, tenant_id, **kw):
        payload = {"room_id": room_id, "tenant_id": tenant_id,
                   "start_date": (TODAY - timedelta(days=65)).isoformat(),
                   "end_date": (TODAY + timedelta(days=300)).isoformat(),
                   "rent_price": "1000", "deposit": "1000",
                   "payment_cycle": "monthly", "payment_day": 1}
        payload.update(kw)
        r = client.post("/api/v1/leases", headers=admin, json=payload)
        assert r.status_code == 200, r.text
        return r.json()["data"]

    a = lease(r101["id"], t1["id"])                                   # 月付 1000/押金 1000
    b = lease(r102["id"], t2["id"], rent_price="1500", deposit="1500")
    c = lease(r103["id"], t3["id"], rent_price="800", deposit="0")
    client.post("/api/v1/bills/generate", headers=admin, json={"period": CUR})
    # A/B/C 押金都付掉：未收的押金单本身就是逾期欠款，会污染逾期指标（CHECKOUT-016）
    for lease, amount in ((a, "1000.00"), (b, "1500.00"), (c, None)):
        if amount is None:
            continue
        d = next(x for x in bills_of(client, admin, lease["id"]) if x["type"] == "deposit")
        r = client.post(f"/api/v1/bills/{d['id']}/pay", headers=admin,
                        json={"amount": amount, "pay_method": "cash"})
        assert r.status_code == 200, r.text
    return {"client": client, "admin": admin, "courtyard": cy, "blanks": blanks, "free": free,
            "r101": r101, "r102": r102, "r103": r103, "A": a, "B": b, "C": c}


def gen(env, period):
    r = env["client"].post("/api/v1/bills/generate", headers=env["admin"], json={"period": period})
    assert r.status_code == 200, r.text
    return r.json()["data"]


def pay(env, bill_id, amount, **kw):
    payload = {"amount": str(amount), "pay_method": "cash"}
    payload.update(kw)
    return env["client"].post(f"/api/v1/bills/{bill_id}/pay", headers=env["admin"], json=payload)


def bills(env, lease_id, btype=None, period=None):
    out = bills_of(env["client"], env["admin"], lease_id)
    return [b for b in out
            if (btype is None or b["type"] == btype) and (period is None or b["period"] == period)]


def one(env, lease_id, btype, period=None):
    got = bills(env, lease_id, btype, period)
    assert got, f"没有 {btype} 账单：{[b['type'] for b in bills_of(env['client'], env['admin'], lease_id)]}"
    return got[0]


def pay_bill(env, lease_id, btype, amount, period=None, **kw):
    b = one(env, lease_id, btype, period)
    r = pay(env, b["id"], amount, **kw)
    assert r.status_code == 200, r.text
    return b["id"]


def checkout(env, lease_id, **kw):
    payload = {"compensation": "0"}
    payload.update(kw)
    r = env["client"].post(f"/api/v1/leases/{lease_id}/checkout", headers=env["admin"], json=payload)
    assert r.status_code == 200, r.text
    return r.json()["data"]


def invariants(env):
    data = env["client"].get("/api/v1/system/invariants", headers=env["admin"]).json()["data"]
    return {c["key"]: c for c in data["checks"] if not c["ok"]}


# --------------------------------------------------------------------------- PAY
def test_PAY_001_全额收款(env):
    gen(env, CUR)
    bid = pay_bill(env, env["A"]["id"], "rent", "1000.00")
    after = env["client"].get(f"/api/v1/bills/{bid}", headers=env["admin"]).json()["data"]
    assert after["status"] == "paid" and after["amount_received"] == 1000.00
    assert after["paid_at"]


def test_PAY_002_部分收款(env):
    gen(env, CUR)
    bid = pay_bill(env, env["A"]["id"], "rent", "300.00")
    after = env["client"].get(f"/api/v1/bills/{bid}", headers=env["admin"]).json()["data"]
    assert after["status"] == "partial" and after["amount_received"] == 300.00
    assert round(after["amount_due"] - after["amount_received"], 2) == 700.00


def test_PAY_003_多次部分收款累计(env):
    gen(env, CUR)
    b = one(env, env["A"]["id"], "rent")
    pay(env, b["id"], "300.00")
    pay(env, b["id"], "700.00")
    after = env["client"].get(f"/api/v1/bills/{b['id']}", headers=env["admin"]).json()["data"]
    assert after["amount_received"] == 1000.00 and after["status"] == "paid"


def test_PAY_004_超收拦截(env):
    gen(env, CUR)
    b = one(env, env["A"]["id"], "rent")
    r = pay(env, b["id"], "1000.01")
    assert r.status_code == 400, r.text
    after = env["client"].get(f"/api/v1/bills/{b['id']}", headers=env["admin"]).json()["data"]
    assert after["amount_received"] == 0.00


def test_PAY_005_结清后再收(env):
    gen(env, CUR)
    b = one(env, env["A"]["id"], "rent")
    pay(env, b["id"], "1000.00")
    r = pay(env, b["id"], "1.00")
    assert r.status_code == 400, r.text


def test_PAY_006_幂等重放只入账一次(env):
    gen(env, CUR)
    b = one(env, env["A"]["id"], "rent")
    r1 = pay(env, b["id"], "300.00", idempotency_key="K1")
    r2 = pay(env, b["id"], "300.00", idempotency_key="K1")
    assert r1.status_code == 200 and r2.status_code == 200, r2.text
    v1 = r1.json()["data"]["payment"]["voucher_no"]
    v2 = r2.json()["data"]["payment"]["voucher_no"]
    assert v1 == v2, f"幂等重放应返回同一流水：{v1} != {v2}"
    after = env["client"].get(f"/api/v1/bills/{b['id']}", headers=env["admin"]).json()["data"]
    assert after["amount_received"] == 300.00, "幂等重放不得二次入账"


def test_PAY_007_幂等键跨账单冲突(env):
    gen(env, CUR)
    b1 = one(env, env["A"]["id"], "rent")
    gen(env, NEXT)
    b2 = one(env, env["A"]["id"], "rent", NEXT)
    assert pay(env, b1["id"], "100.00", idempotency_key="K1").status_code == 200
    r = pay(env, b2["id"], "100.00", idempotency_key="K1")
    assert r.status_code == 409, f"跨账单复用幂等键应 409：{r.status_code} {r.text}"


def test_PAY_008_幂等键金额不一致不二次入账(env):
    gen(env, CUR)
    b = one(env, env["A"]["id"], "rent")
    pay(env, b["id"], "300.00", idempotency_key="K1")
    pay(env, b["id"], "500.00", idempotency_key="K1")
    after = env["client"].get(f"/api/v1/bills/{b['id']}", headers=env["admin"]).json()["data"]
    assert after["amount_received"] == 300.00, f"同键不同金额仍应只认首次：{after['amount_received']}"


def test_PAY_009_作废单不能收款(env):
    gen(env, CUR)
    b = one(env, env["A"]["id"], "rent")
    assert env["client"].post(f"/api/v1/bills/{b['id']}/void", headers=env["admin"]).status_code == 200
    r = pay(env, b["id"], "100.00")
    assert r.status_code == 400, r.text


def test_PAY_010_退款单走收款接口被拒(env):
    """押金退还单不能用收款接口入账（方向规则：退款走 refund 接口）。"""
    gen(env, CUR)
    checkout(env, env["A"]["id"])
    r = one(env, env["A"]["id"], "deposit_refund")
    res = pay(env, r["id"], "10.00")
    assert res.status_code == 400, f"退款单收款应 400：{res.status_code} {res.text}"
    assert "退款" in res.json()["message"], res.json()


def test_PAY_012_收款方式枚举(env):
    gen(env, CUR)
    b = one(env, env["A"]["id"], "rent")
    for m in ("cash", "wechat", "alipay", "bank"):
        # 文档 PAY-012：四种合法方式均 200。放宽成 in (200,400) 会让
        # 「wechat/alipay/bank 被整体拒收」这类回归也绿灯
        assert pay(env, b["id"], "100.00", idempotency_key=f"K-{m}", pay_method=m).status_code == 200
    bad = env["client"].post(f"/api/v1/bills/{b['id']}/pay", headers=env["admin"],
                             json={"amount": "1.00", "pay_method": "bitcoin"})
    assert bad.status_code == 422, bad.text


def test_PAY_013_收款上限不报500(env):
    gen(env, CUR)
    b = one(env, env["A"]["id"], "rent")
    r = pay(env, b["id"], "99999999.99")
    assert r.status_code == 400, f"超收应 400：{r.status_code} {r.text}"


def test_PAY_014_收款后自检一致(env):
    gen(env, CUR)
    b = one(env, env["A"]["id"], "rent")
    pay(env, b["id"], "400.00")
    assert invariants(env) == {}, invariants(env)


# --------------------------------------------------------------------------- REFUND
@pytest.fixture()
def refunded(env):
    """已退租且生成退款单的环境（押金 1000、当月未收 → refund 33.33）。"""
    gen(env, CUR)
    data = checkout(env, env["A"]["id"])
    return env, data


def test_REFUND_001_全额退款缺省金额(refunded):
    env, data = refunded
    r = one(env, env["A"]["id"], "deposit_refund")
    res = env["client"].post(f"/api/v1/bills/{r['id']}/refund", headers=env["admin"],
                             json={"pay_method": "cash"})
    assert res.status_code == 200, res.text
    after = env["client"].get(f"/api/v1/bills/{r['id']}", headers=env["admin"]).json()["data"]
    assert after["status"] == "paid" and after["amount_received"] == after["amount_due"]


def test_REFUND_002_部分退款(refunded):
    env, data = refunded
    r = one(env, env["A"]["id"], "deposit_refund")
    res = env["client"].post(f"/api/v1/bills/{r['id']}/refund", headers=env["admin"],
                             json={"amount": "30.00", "pay_method": "cash"})
    assert res.status_code == 200, res.text
    after = env["client"].get(f"/api/v1/bills/{r['id']}", headers=env["admin"]).json()["data"]
    assert after["status"] == "partial" and after["amount_received"] == 30.00


def test_REFUND_003_超退拦截(refunded):
    env, data = refunded
    r = one(env, env["A"]["id"], "deposit_refund")
    res = env["client"].post(f"/api/v1/bills/{r['id']}/refund", headers=env["admin"],
                             json={"amount": str(data["refund"] + 0.01), "pay_method": "cash"})
    assert res.status_code == 400, res.text


def test_REFUND_004_非押金单退款被拒(env):
    gen(env, CUR)
    b = one(env, env["A"]["id"], "rent")
    res = env["client"].post(f"/api/v1/bills/{b['id']}/refund", headers=env["admin"],
                             json={"pay_method": "cash"})
    assert res.status_code == 400, res.text


def test_REFUND_005_退款单不能作废(refunded):
    """决定 B（G3）：押金退还单不能作废（400 refund_bill_void_forbidden），之后照常可退。"""
    env, data = refunded
    r = one(env, env["A"]["id"], "deposit_refund")
    res = env["client"].post(f"/api/v1/bills/{r['id']}/void", headers=env["admin"])
    assert res.status_code == 400 and res.json()["error"] == "refund_bill_void_forbidden", res.text
    res = env["client"].post(f"/api/v1/bills/{r['id']}/refund", headers=env["admin"],
                             json={"pay_method": "cash"})
    assert res.status_code == 200, res.text


def test_REFUND_006_幂等退款只退一次(refunded):
    env, data = refunded
    r = one(env, env["A"]["id"], "deposit_refund")
    kw = {"amount": "30.00", "pay_method": "cash", "idempotency_key": "R1"}
    a1 = env["client"].post(f"/api/v1/bills/{r['id']}/refund", headers=env["admin"], json=kw)
    a2 = env["client"].post(f"/api/v1/bills/{r['id']}/refund", headers=env["admin"], json=kw)
    assert a1.status_code == 200 and a2.status_code == 200, a2.text
    assert a1.json()["data"]["payment"]["voucher_no"] == a2.json()["data"]["payment"]["voucher_no"]
    after = env["client"].get(f"/api/v1/bills/{r['id']}", headers=env["admin"]).json()["data"]
    assert after["amount_received"] == 30.00


def test_REFUND_007_退款后押金自检绿(refunded):
    env, data = refunded
    r = one(env, env["A"]["id"], "deposit_refund")
    env["client"].post(f"/api/v1/bills/{r['id']}/refund", headers=env["admin"],
                      json={"pay_method": "cash"})
    assert invariants(env) == {}, invariants(env)


# --------------------------------------------------------------------------- DEPOSIT
def test_DEPOSIT_001_签约生成押金单(env):
    gen(env, CUR)
    b = one(env, env["A"]["id"], "deposit")
    assert b["amount_due"] == 1000.00
    assert b["due_date"] == (TODAY - timedelta(days=65)).isoformat()


def test_DEPOSIT_002_零押金不建单(env):
    r = env["client"].post("/api/v1/leases", headers=env["admin"], json={
        "room_id": env["blanks"][0]["id"], "tenant_id": env["free"][0]["id"],
        "start_date": (TODAY - timedelta(days=10)).isoformat(), "end_date": "2027-06-30",
        "rent_price": "1000", "deposit": "0"})
    assert r.status_code == 200, r.text
    lease_id = r.json()["data"]["id"]
    gen(env, CUR)
    assert [b for b in bills(env, lease_id, "deposit")] == [], "零押金不该生成押金单"


def test_DEPOSIT_003_押金实计入实收(env):
    d = env["client"].get(f"/api/v1/leases/{env['A']['id']}", headers=env["admin"]).json()["data"]
    assert d["deposit_paid"] == 1000.00, d


def test_DEPOSIT_004_续约不重建押金单(env):
    gen(env, CUR)
    res = env["client"].post(f"/api/v1/leases/{env['A']['id']}/renew", headers=env["admin"],
                             json={"end_date": (TODAY + timedelta(days=600)).isoformat(), "rent_price": "1100"})
    assert res.status_code == 200, res.text
    new_id = res.json()["data"]["id"]
    assert [b for b in bills(env, new_id, "deposit")] == [], "续约不该再收一次押金"


def test_DEPOSIT_005_续约后退押金沿接续链(env):
    """A 已付押金 1000（fixture 已付）→ 续约 → 新合同押金实收仍是 1000（沿接续链查）。

    续约生成的新合同尚未生效（start_date 在未来），所以这里查它的押金实收而不是退租。
    """
    gen(env, CUR)
    res = env["client"].post(f"/api/v1/leases/{env['A']['id']}/renew", headers=env["admin"],
                             json={"end_date": (TODAY + timedelta(days=600)).isoformat()})
    assert res.status_code == 200, res.text
    d = env["client"].get(f"/api/v1/leases/{res.json()['data']['id']}",
                         headers=env["admin"]).json()["data"]
    assert d["deposit_paid"] == 1000.00, f"押金应沿接续链继承：{d}"


def test_DEPOSIT_006_续约填0押金不丢失(env):
    gen(env, CUR)
    res = env["client"].post(f"/api/v1/leases/{env['A']['id']}/renew", headers=env["admin"],
                             json={"end_date": (TODAY + timedelta(days=600)).isoformat(), "deposit": "0"})
    assert res.status_code == 200, res.text
    d = env["client"].get(f"/api/v1/leases/{res.json()['data']['id']}",
                         headers=env["admin"]).json()["data"]
    assert d["deposit_paid"] == 1000.00, f"续约填 0 不该让押金丢失：{d}"


def test_DEPOSIT_008_作废的押金单仍计实收(env):
    """新签合同未收押金 → 退租时押金单被作废 → 实收押金必须是 0，不能回退成合同上的 1000。"""
    r = env["client"].post("/api/v1/leases", headers=env["admin"], json={
        "room_id": env["blanks"][0]["id"], "tenant_id": env["free"][0]["id"],
        "start_date": (TODAY - timedelta(days=30)).isoformat(), "end_date": "2027-06-30",
        "rent_price": "1000", "deposit": "1000"})
    assert r.status_code == 200, r.text
    lease_id = r.json()["data"]["id"]
    gen(env, CUR)
    d = one(env, lease_id, "deposit")
    assert env["client"].post(f"/api/v1/bills/{d['id']}/void", headers=env["admin"]).status_code == 200
    data = checkout(env, lease_id)
    assert data["deposit"] == 0.0, f"未收押金不该凭空变成实收：{data}"
    assert data["refund"] <= 0, f"不该凭空退钱：{data}"


def test_DEPOSIT_009_押金上限(env):
    r = env["client"].post("/api/v1/leases", headers=env["admin"], json={
        "room_id": env["blanks"][0]["id"], "tenant_id": env["free"][0]["id"],
        "start_date": (TODAY - timedelta(days=10)).isoformat(), "end_date": "2027-06-30",
        "rent_price": "1000", "deposit": "100000000.00"})
    assert r.status_code == 422, f"押金超上限应 422：{r.status_code} {r.text}"


# --------------------------------------------------------------------------- CHECKOUT
def test_CHECKOUT_001_按折算额收清退全押金(env):
    """折算 966.67、按折算额收清 → 无多缴，退全押金 1000。"""
    gen(env, CUR)
    pay_bill(env, env["A"]["id"], "rent", "966.67")
    data = checkout(env, env["A"]["id"])
    assert data["unpaid_total"] == 0.0, data
    assert data["overpaid"] == 0.0, data
    assert data["refund"] == 1000.0, data
    assert data["refund_bill_pending"] is True


def test_CHECKOUT_001b_收清整月退押金含多缴(env):
    """收清整月 1000、退租（折算 966.67）→ 多缴 33.33 随押金退还。"""
    gen(env, CUR)
    pay_bill(env, env["A"]["id"], "rent", "1000.00")
    data = checkout(env, env["A"]["id"])
    assert data["overpaid"] == 33.33, data
    assert data["refund"] == 1033.33, data
    r = one(env, env["A"]["id"], "deposit_refund")
    assert r["amount_due"] == 1033.33
    assert Decimal(str(r["detail"]["overpaid"])) == Decimal("33.33"), r["detail"]


def test_CHECKOUT_002_当月未收折算扣押金(env):
    gen(env, CUR)
    data = checkout(env, env["A"]["id"])
    assert data["unpaid_total"] == 966.67, data
    assert data["overpaid"] == 0.0, data
    assert data["refund"] == 33.33, data
    assert data["prorated_rent"] == 966.67 and data["occupied_days"] == 29, data


def test_CHECKOUT_004_赔偿从押金扣一次(env):
    gen(env, CUR)
    pay_bill(env, env["A"]["id"], "rent", "966.67")
    data = checkout(env, env["A"]["id"], compensation="200.00")
    assert data["compensation"] == 200.0, data
    assert data["refund"] == 800.0, f"押金1000-赔偿200：{data}"


def test_CHECKOUT_005_押金不足不开发票并提示(env):
    gen(env, CUR)
    pay_bill(env, env["A"]["id"], "rent", "966.67")
    data = checkout(env, env["A"]["id"], compensation="1500.00")
    assert data["refund"] == -500.0, data
    assert data["refund_bill_pending"] is False
    assert [b for b in bills(env, env["A"]["id"], "deposit_refund")] == [], "负数退款不该开单"
    assert "还需另付" in data["note"] and "500" in data["note"], data["note"]


def test_CHECKOUT_006_未来账期预收不扣押金(env):
    """下月账单收 800（应收 1000），当月未收：欠缴只含当月折算 966.67。"""
    gen(env, CUR)
    gen(env, NEXT)
    nxt = one(env, env["A"]["id"], "rent", NEXT)
    pay(env, nxt["id"], "800.00")
    data = checkout(env, env["A"]["id"])
    assert data["unpaid_total"] == 966.67, f"未来账期未收 200 不该进欠缴：{data}"
    assert data["refund"] == 33.33, data
    assert "预收" in data["note"], data["note"]


def test_CHECKOUT_008_退租日期早于起租(env):
    gen(env, CUR)
    r = env["client"].post(f"/api/v1/leases/{env['A']['id']}/checkout", headers=env["admin"],
                           json={"compensation": "0", "checkout_date": (TODAY - timedelta(days=70)).isoformat()})
    assert r.status_code == 400, r.text


def test_CHECKOUT_009_退租日期晚于今天(env):
    gen(env, CUR)
    r = env["client"].post(f"/api/v1/leases/{env['A']['id']}/checkout", headers=env["admin"],
                           json={"compensation": "0", "checkout_date": (TODAY + timedelta(days=1)).isoformat()})
    assert r.status_code == 400, r.text


def test_CHECKOUT_010_重复退租被拒(env):
    gen(env, CUR)
    checkout(env, env["A"]["id"])
    r = env["client"].post(f"/api/v1/leases/{env['A']['id']}/checkout", headers=env["admin"],
                           json={"compensation": "0"})
    assert r.status_code == 400, r.text
    assert len(bills(env, env["A"]["id"], "deposit_refund")) <= 1, "重复退租不得开第二张退款单"


def test_CHECKOUT_011_退租后当月单作废并留结算单(env):
    gen(env, CUR)
    old = one(env, env["A"]["id"], "rent", CUR)
    checkout(env, env["A"]["id"])
    after = env["client"].get(f"/api/v1/bills/{old['id']}", headers=env["admin"]).json()["data"]
    assert after["status"] == "voided", "未收的当月单应作废"
    settle = [b for b in bills(env, env["A"]["id"], "rent", CUR) if b["id"] != old["id"]]
    assert settle and settle[0]["amount_due"] == 966.67, settle
    assert settle[0]["due_date"] == TODAY.isoformat()


def test_CHECKOUT_012_退租后自检全绿(env):
    gen(env, CUR)
    pay_bill(env, env["A"]["id"], "rent", "966.67")
    checkout(env, env["A"]["id"])
    assert invariants(env) == {}, invariants(env)


def test_CHECKOUT_013_退租后工作台无红条(env):
    gen(env, CUR)
    pay_bill(env, env["A"]["id"], "rent", "1000.00")
    checkout(env, env["A"]["id"])
    stats = env["client"].get("/api/v1/dashboard/stats", headers=env["admin"]).json()["data"]
    # 逐字段断言而不是整字典相等：integrity 后来多了 issues / checked_at，
    # 精确相等会让这条用例在"结构增强但结论没变"时误报红条。
    integrity = stats["integrity"]
    assert integrity["ok"] is True, integrity
    assert integrity["broken"] == [], integrity


def test_CHECKOUT_014_退租后房态(env):
    gen(env, CUR)
    checkout(env, env["A"]["id"])
    rooms = env["client"].get("/api/v1/rooms", headers=env["admin"],
                             params={"keyword": "101"}).json()["data"]["items"]
    assert rooms and rooms[0]["status"] == "vacant", rooms


def test_CHECKOUT_015_退租传抄表读数按新值重算(env):
    """传 electric_reading 时当月水电按新读数重算，多退/少补进结算（水表已退役，改用电表，ADR-0010）。"""
    # 上月读数 100、本月先录 130（电 150.00）
    env["client"].post("/api/v1/meter-readings", headers=env["admin"], json={
        "room_id": env["r101"]["id"], "meter_type": "electric", "reading": "100",
        "reading_date": date(int(month_str(-1)[:4]), int(month_str(-1)[5:7]), 1).isoformat(),
        "billing_month": month_str(-1)})
    env["client"].post("/api/v1/meter-readings", headers=env["admin"], json={
        "room_id": env["r101"]["id"], "meter_type": "electric", "reading": "130",
        "reading_date": TODAY.isoformat(), "billing_month": CUR})
    gen(env, CUR)
    # 退租时把电表读数改成 160 → 用量 60 → 300.00
    data = checkout(env, env["A"]["id"], electric_reading="160.00")
    assert data["prorated_rent"] == 966.67, data
    # 结算单里水电按 300.00（160-100）而不是 150.00
    settle = [b for b in bills(env, env["A"]["id"], "rent", CUR) if b["status"] != "voided"]
    assert settle, "应有结算单"
    assert Decimal(str(settle[0]["detail"].get("electric", 0))) == Decimal("300.00"), settle[0]["detail"]


def test_CHECKOUT_016_退租后未来账期不计欠缴(env):
    """CHECKOUT-006 的断言延伸：未来 partial 单不计入逾期欠款。"""
    gen(env, CUR)
    gen(env, NEXT)
    # 基线 B、C 的当月租金单已过应缴日：先收清，免得它们本身算逾期欠款
    for key in ("B", "C"):
        due = one(env, env[key]["id"], "rent", CUR)
        pay(env, due["id"], str(due["amount_due"]))
    nxt = one(env, env["A"]["id"], "rent", NEXT)
    pay(env, nxt["id"], "800.00")
    checkout(env, env["A"]["id"])
    stats = env["client"].get("/api/v1/dashboard/stats", headers=env["admin"]).json()["data"]
    assert stats["kpi"]["overdue_amount"] == 0.0, stats["kpi"]
