"""用例执行：MONEY / PRORATE / CYCLE / UTILITY 四组（对应 docs/testing/金额逻辑黑盒测试用例.md）。

规则变化（D1 / D8）：平房只有月付、没有固定费用，季付 / 半年付 / 年付周期单与固定费用的代码已删除，
原本覆盖它们的算例（PRORATE-006、CYCLE-002/003/004/006/007/009/010、UTILITY-014）一并删除。

每个测试函数对应一条用例，函数名带用例编号；失败即代表该用例不通过。
跑法（业务日期冻结到 2026-09-29，与文档算例一致）：

    TEST_TODAY=2026-09-29 TEST_DATABASE_URL="mysql+pymysql://root:root@127.0.0.1:3307/rental_test?charset=utf8mb4" \
      ../.venv/bin/python -m pytest tests/test_money_cases.py -v
"""
from datetime import timedelta
from decimal import Decimal

import pytest

from conftest import TODAY, bills_of, month_str

CUR = TODAY.strftime("%Y-%m")           # 2026-09
NEXT = month_str(1)


# --------------------------------------------------------------------------- 基线
@pytest.fixture()
def env(client, admin):
    """D0-D6：院落 1 + 房间 101/102/103 + 租客 3 人 + 三份月付合同（A 月租 1000，B 月租 1500，C 月租 800 无押金）。"""
    # 规则变化（ADR-0010）：
    # - 水表不再新录（水费按人计），本文件的抄表算例（UTILITY / CYCLE）改用电表验证；
    #   院落电价设成与默认水价相同的 5.00，算例数字保持不变
    # - 签约默认另开电费押金单。本文件是上线前冻结的金额算例，电费押金不在其口径内
    #   （专门的用例见 test_electric_deposit_water_fee.py 与文档 DEPOSIT-013~019），默认值设 0
    cy = client.post("/api/v1/courtyards", headers=admin,
                     json={"name": "测试小院", "address": "测试路 1 号", "electric_price": "5.00"}).json()["data"]
    assert client.put("/api/v1/config", headers=admin,
                      json={"items": {"electric_deposit_default": "0"}}).status_code == 200

    def room(no, **kw):
        return client.post("/api/v1/rooms", headers=admin,
                           json={"courtyard_id": cy["id"], "room_no": no, "rent_price": "1000", **kw}).json()["data"]

    r101, r102, r103 = room("101"), room("102"), room("103")
    # 空白房：需要「另签一份合同」的用例用它（101/102/103 已被 A/B/C 占用，
    # 房间在租时再签约会被 room_not_rentable 拒绝）
    blanks = [room(f"1{n:02d}") for n in (4, 5, 6)]
    t1 = client.post("/api/v1/tenants", headers=admin,
                     json={"name": "张三", "phone": "13800000001"}).json()["data"]
    t2 = client.post("/api/v1/tenants", headers=admin,
                     json={"name": "李四", "phone": "13800000002"}).json()["data"]
    # 第三个租客：同一租客不能同时持有多份生效合同（tenant_lease_overlap）
    t3 = client.post("/api/v1/tenants", headers=admin,
                     json={"name": "王五", "phone": "13800000003"}).json()["data"]

    # 自由租客：需要「另签一份合同」的用例用他们（同一租客不能同时持两份生效合同）
    free = [client.post("/api/v1/tenants", headers=admin,
                        json={"name": f"租客{i}", "phone": f"139000000{i:02d}"}).json()["data"]
            for i in (1, 2, 3, 4)]

    def lease(room_id, tenant_id, **kw):
        payload = {
            "room_id": room_id, "tenant_id": tenant_id,
            "start_date": (TODAY - timedelta(days=65)).isoformat(),
            "end_date": (TODAY + timedelta(days=300)).isoformat(),
            "rent_price": "1000", "deposit": "1000", "payment_cycle": "monthly", "payment_day": 1,
        }
        payload.update(kw)
        r = client.post("/api/v1/leases", headers=admin, json=payload)
        assert r.status_code == 200, r.text
        return r.json()["data"]

    a = lease(r101["id"], t1["id"])                                              # D4 月付 1000
    b = lease(r102["id"], t2["id"], rent_price="1500", deposit="1500")           # D5 月付 1500
    c = lease(r103["id"], t3["id"], rent_price="800", deposit="0")               # D6 月付 800 无押金
    return {"client": client, "admin": admin, "courtyard": cy,
            "r101": r101, "r102": r102, "r103": r103, "blanks": blanks, "free": free,
            "t1": t1, "t2": t2, "t3": t3,
            "A": a, "B": b, "C": c}


def gen(env, period):
    r = env["client"].post("/api/v1/bills/generate", headers=env["admin"], json={"period": period})
    assert r.status_code == 200, r.text
    return r.json()["data"]


def pay(env, bill_id, amount, **kw):
    payload = {"amount": str(amount), "pay_method": "cash"}
    payload.update(kw)
    return env["client"].post(f"/api/v1/bills/{bill_id}/pay", headers=env["admin"], json=payload)


def bill_of(env, lease_id, period, btype="rent"):
    return next(b for b in bills_of(env["client"], env["admin"], lease_id)
                if b["period"] == period and b["type"] == btype and b["status"] != "voided")


def detail_of(env, lease_id, btype):
    """按类型取该合同唯一一张非作废账单。"""
    return next(b for b in bills_of(env["client"], env["admin"], lease_id)
                if b["type"] == btype and b["status"] != "voided")


def reading(env, room_id, mtype, value, when, month=None):
    payload = {"room_id": room_id, "meter_type": mtype, "reading": str(value),
               "reading_date": when.isoformat()}
    if month:
        payload["billing_month"] = month
    return env["client"].post("/api/v1/meter-readings", headers=env["admin"], json=payload)


# --------------------------------------------------------------------------- MONEY
def test_MONEY_001_半月折算_30天月(env):
    """月付合同出账当月：整月不折算时应为 1000.00；半月场景见 PRORATE-002。"""
    gen(env, CUR)
    b = detail_of(env, env["A"]["id"], "rent")
    assert Decimal(str(b["amount_due"])) == Decimal("1000.00")


def test_MONEY_002_31天月折算(env):
    """账期 2026-01（31 天）、月中起租 16 天：1000×16/31 = 516.13。"""
    r = env["client"].post("/api/v1/leases", headers=env["admin"], json={
        "room_id": env["blanks"][0]["id"], "tenant_id": env["free"][0]["id"],
        "start_date": "2026-01-16", "end_date": "2026-12-31",
        "rent_price": "1000", "deposit": "0", "payment_cycle": "monthly"})
    assert r.status_code == 200, r.text
    lease_id = r.json()["data"]["id"]
    gen(env, "2026-01")
    b = bill_of(env, lease_id, "2026-01")
    assert b["amount_due"] == 516.13, b


def test_MONEY_003_平年2月折算(env):
    """2026-02（28 天）月中起租 14 天：1000×14/28 = 500.00。"""
    r = env["client"].post("/api/v1/leases", headers=env["admin"], json={
        "room_id": env["blanks"][0]["id"], "tenant_id": env["free"][0]["id"],
        "start_date": "2026-02-15", "end_date": "2027-01-31",
        "rent_price": "1000", "deposit": "0"})
    assert r.status_code == 200, r.text
    gen(env, "2026-02")
    b = bill_of(env, r.json()["data"]["id"], "2026-02")
    assert b["amount_due"] == 500.00, b


def test_MONEY_004_中值舍入HALF_UP(env):
    """月租 5.35、占 15/30 天 → 2.675 中值必须舍成 2.68（HALF_UP）。

    规则变化（D8：去掉固定费用）：原算例用「网费 5.35」造中值，改成月租 5.35 的月付合同，
    验证的仍是同一个折算口径 `prorate`。
    """
    r = env["client"].post("/api/v1/leases", headers=env["admin"], json={
        "room_id": env["blanks"][0]["id"], "tenant_id": env["free"][0]["id"],
        "start_date": (TODAY.replace(day=16)).isoformat(), "end_date": "2027-06-30",
        "rent_price": "5.35", "deposit": "0"})
    assert r.status_code == 200, r.text
    lease_id = r.json()["data"]["id"]
    gen(env, CUR)
    b = bill_of(env, lease_id, CUR)
    # 租金 5.35×15/30=2.675→2.68（银行家舍入或 float 会得 2.67）
    assert b["amount_due"] == 2.68, b
    assert Decimal(str(b["detail"]["rent"])) == Decimal("2.68")


def test_MONEY_005_收款1分钱(env):
    gen(env, CUR)
    b = detail_of(env, env["A"]["id"], "rent")
    r = pay(env, b["id"], "0.01")
    assert r.status_code == 200, r.text
    after = env["client"].get(f"/api/v1/bills/{b['id']}", headers=env["admin"]).json()["data"]
    assert after["amount_received"] == 0.01 and after["status"] == "partial"


def test_MONEY_006_累计收款刚好结清(env):
    gen(env, CUR)
    b = detail_of(env, env["A"]["id"], "rent")
    pay(env, b["id"], "0.01")
    r = pay(env, b["id"], "999.99")
    assert r.status_code == 200, r.text
    after = env["client"].get(f"/api/v1/bills/{b['id']}", headers=env["admin"]).json()["data"]
    assert after["amount_received"] == 1000.00 and after["status"] == "paid"
    assert after["paid_at"]


def test_MONEY_007_超收1分(env):
    gen(env, CUR)
    b = detail_of(env, env["A"]["id"], "rent")
    r = pay(env, b["id"], "1000.01")
    assert r.status_code == 400, r.text
    after = env["client"].get(f"/api/v1/bills/{b['id']}", headers=env["admin"]).json()["data"]
    assert after["amount_received"] == 0.00


def test_MONEY_008_收款0与负数(env):
    gen(env, CUR)
    b = detail_of(env, env["A"]["id"], "rent")
    assert pay(env, b["id"], "0").status_code == 400
    assert pay(env, b["id"], "-1.00").status_code in (400, 422)


def test_MONEY_009_全额收款后自检一致(env):
    gen(env, CUR)
    b = detail_of(env, env["A"]["id"], "rent")
    pay(env, b["id"], "1000.00")
    data = env["client"].get("/api/v1/system/invariants", headers=env["admin"]).json()["data"]
    check = next(c for c in data["checks"] if c["key"] == "received_sum")
    assert check["violations"] == 0, check


def test_MONEY_010_大额不丢精度(env):
    gen(env, CUR)
    lease_id = env["A"]["id"]
    r = env["client"].post("/api/v1/bills", headers=env["admin"], json={
        "lease_id": lease_id, "type": "other", "amount_due": "99999999.99",
        "due_date": CUR + "-01"})
    assert r.status_code == 200, r.text
    bill_id = r.json()["data"]["id"]
    assert pay(env, bill_id, "99999999.99").status_code == 200
    after = env["client"].get(f"/api/v1/bills/{bill_id}", headers=env["admin"]).json()["data"]
    assert after["amount_received"] == 99999999.99 and after["status"] == "paid"


def test_MONEY_011_金额超两位小数按四舍五入入账并回显(env):
    """D-03 口径已定：**前端限制输入 2 位小数，后端接口传入更多位时按 HALF_UP 四舍五入**。

    前端约束（el-input-number :precision="2"）是体验层的第一道防线；接口层不做拒绝，
    但必须把**实际入账值**回显——否则用户输入 2.675、看到账单 2.68 却不知发生了什么。
    """
    gen(env, CUR)
    r = env["client"].post("/api/v1/bills", headers=env["admin"], json={
        "lease_id": env["A"]["id"], "type": "other", "amount_due": "2.675",
        "due_date": CUR + "-01"})
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["amount_due"] == 2.68, f"应四舍五入为 2.68：{data}"
    assert Decimal(str(data["detail"]["other"])) == Decimal("2.68"), data["detail"]


# --------------------------------------------------------------------------- PRORATE
def test_PRORATE_002_首月折算(env):
    """9/16 起租 → 占 15 天 → 500.00。"""
    r = env["client"].post("/api/v1/leases", headers=env["admin"], json={
        "room_id": env["blanks"][0]["id"], "tenant_id": env["free"][0]["id"],
        "start_date": "2026-09-16", "end_date": "2027-06-30",
        "rent_price": "1000", "deposit": "0"})
    assert r.status_code == 200, r.text
    gen(env, CUR)
    assert bill_of(env, r.json()["data"]["id"], CUR)["amount_due"] == 500.00


def test_PRORATE_003_末月折算_退租(env):
    """8/1 起租、9/15 退租：当月应收 1000×15/30 = 500.00。"""
    r = env["client"].post("/api/v1/leases", headers=env["admin"], json={
        "room_id": env["blanks"][0]["id"], "tenant_id": env["free"][0]["id"],
        "start_date": "2026-08-01", "end_date": "2027-06-30",
        "rent_price": "1000", "deposit": "0"})
    assert r.status_code == 200, r.text
    lease_id = r.json()["data"]["id"]
    gen(env, CUR)
    b = bill_of(env, lease_id, CUR)
    r2 = env["client"].post(f"/api/v1/leases/{lease_id}/checkout", headers=env["admin"],
                            json={"compensation": "0", "checkout_date": "2026-09-15"})
    assert r2.status_code == 200, r2.text
    after = env["client"].get(f"/api/v1/bills/{b['id']}", headers=env["admin"]).json()["data"]
    assert after["status"] == "voided", "未收的当月单应作废并由结算单替代"
    settle = next(x for x in bills_of(env["client"], env["admin"], lease_id)
                  if x["type"] == "rent" and x["period"] == CUR and x["id"] != b["id"])
    assert settle["amount_due"] == 500.00, settle


def test_PRORATE_004_占满整月不折算(env):
    r = env["client"].post("/api/v1/leases", headers=env["admin"], json={
        "room_id": env["blanks"][0]["id"], "tenant_id": env["free"][0]["id"],
        "start_date": "2026-09-01", "end_date": "2027-06-30",
        "rent_price": "1000", "deposit": "0"})
    assert r.status_code == 200, r.text
    gen(env, CUR)
    assert bill_of(env, r.json()["data"]["id"], CUR)["amount_due"] == 1000.00


def test_PRORATE_005_零天不生成账单(env):
    """10/1 起租 → 9 月占用 0 天 → 该合同 9 月不出账单（其他合同照常出）。"""
    r = env["client"].post("/api/v1/leases", headers=env["admin"], json={
        "room_id": env["blanks"][0]["id"], "tenant_id": env["free"][0]["id"],
        "start_date": "2026-10-01", "end_date": "2027-06-30",
        "rent_price": "1000", "deposit": "0"})
    assert r.status_code == 200, r.text
    lease_id = r.json()["data"]["id"]
    gen(env, CUR)
    assert bills_of(env["client"], env["admin"], lease_id) == [], "10 月起租的合同不该有 9 月账单"


def test_PRORATE_008_折算后账单恒等(env):
    """折算后 amount_due 必须等于明细行项目之和（ADR-0002）。"""
    r = env["client"].post("/api/v1/leases", headers=env["admin"], json={
        "room_id": env["blanks"][0]["id"], "tenant_id": env["free"][0]["id"],
        "start_date": "2026-09-16", "end_date": "2027-06-30",
        "rent_price": "1000", "deposit": "0"})
    assert r.status_code == 200, r.text
    gen(env, CUR)
    b = bill_of(env, r.json()["data"]["id"], CUR)
    assert Decimal(str(b["amount_due"])) == sum(Decimal(str(v)) for v in b["detail"].values())


def test_PRORATE_009_不产生零值行项目(env):
    """detail 里不出现值为 0 的行项目。"""
    r = env["client"].post("/api/v1/leases", headers=env["admin"], json={
        "room_id": env["blanks"][0]["id"], "tenant_id": env["free"][0]["id"],
        "start_date": "2026-09-16", "end_date": "2027-06-30",
        # 规则变化（D8）：不再有固定费用，原来带的网费 50 去掉
        "rent_price": "1000", "deposit": "0"})
    assert r.status_code == 200, r.text
    gen(env, CUR)
    b = bill_of(env, r.json()["data"]["id"], CUR)
    assert all(Decimal(str(v)) != 0 for v in b["detail"].values()), b["detail"]


# --------------------------------------------------------------------------- CYCLE
def test_CYCLE_001_月付出账形态(env):
    """月付：一张 rent 单承载租金+水电，不再单独出 utility。"""
    reading(env, env["r101"]["id"], "electric", "100", TODAY.replace(day=1), month=month_str(-1))
    reading(env, env["r101"]["id"], "electric", "130", TODAY, month=CUR)
    out = gen(env, CUR)
    types = sorted(c["type"] for c in out["created"] if c["room_id"] == env["r101"]["id"])
    assert types == ["rent"], out["created"]
    b = detail_of(env, env["A"]["id"], "rent")
    assert Decimal(str(b["detail"]["electric"])) == Decimal("150.00")
    assert b["amount_due"] == 1150.00


def test_CYCLE_005_出账幂等(env):
    gen(env, CUR)
    out2 = gen(env, CUR)
    assert out2["created_count"] == 0, out2
    bills = [b for b in bills_of(env["client"], env["admin"], env["A"]["id"]) if b["period"] == CUR]
    assert len(bills) == 1, bills


def test_CYCLE_008_缴租日不超过当月天数(env):
    """payment_day=28、账期 2026-02 → due_date=2026-02-28。"""
    r = env["client"].post("/api/v1/leases", headers=env["admin"], json={
        "room_id": env["blanks"][0]["id"], "tenant_id": env["free"][0]["id"],
        "start_date": "2026-02-01", "end_date": "2027-01-31",
        "rent_price": "1000", "deposit": "0", "payment_day": 28})
    assert r.status_code == 200, r.text
    gen(env, "2026-02")
    b = bill_of(env, r.json()["data"]["id"], "2026-02")
    assert b["due_date"] == "2026-02-28", b


def test_CYCLE_012_自然到期末月仍出账(env):
    """合同 9/20 到期、已过期未退租：人还住着，到期月也住到月底（到期日之后是超期占用），
    出账 9 月 = 整月 1000。以前按到期日折算 666.67，9/21~9/30 白住（全面评审 A-01）。"""
    r = env["client"].post("/api/v1/leases", headers=env["admin"], json={
        "room_id": env["blanks"][0]["id"], "tenant_id": env["free"][0]["id"],
        "start_date": "2026-07-01", "end_date": "2026-09-20",
        "rent_price": "1000", "deposit": "0"})
    assert r.status_code == 200, r.text
    lease_id = r.json()["data"]["id"]
    # 读时推进把状态推到 expired
    env["client"].get("/api/v1/leases", headers=env["admin"])
    gen(env, CUR)
    b = bill_of(env, lease_id, CUR)
    assert b["amount_due"] == 1000.0, b


def test_CYCLE_011_已退租合同不出账(env):
    gen(env, CUR)
    r = env["client"].post(f"/api/v1/leases/{env['A']['id']}/checkout", headers=env["admin"],
                           json={"compensation": "0"})
    assert r.status_code == 200, r.text
    before = len(bills_of(env["client"], env["admin"], env["A"]["id"]))
    out = gen(env, NEXT)
    assert not [c for c in out["created"] if c["room_id"] == env["r101"]["id"]], out
    assert len(bills_of(env["client"], env["admin"], env["A"]["id"])) == before


# --------------------------------------------------------------------------- UTILITY
def test_UTILITY_001_读数差乘院落单价(env):
    reading(env, env["r101"]["id"], "electric", "100", TODAY.replace(day=1), month=month_str(-1))
    r = reading(env, env["r101"]["id"], "electric", "130", TODAY, month=CUR)
    assert r.status_code == 200, r.text
    d = r.json()["data"]
    assert d["usage_amount"] == 30.0 and d["unit_price"] == 5.0 and d["amount"] == 150.0, d


def test_UTILITY_002_房间单价覆盖院落(env):
    r = env["client"].put(f"/api/v1/rooms/{env['r101']['id']}", headers=env["admin"],
                         json={"courtyard_id": env["courtyard"]["id"], "room_no": "101",
                               "rent_price": "1000", "electric_price": "4.20"})
    assert r.status_code == 200, r.text
    reading(env, env["r101"]["id"], "electric", "100", TODAY.replace(day=1), month=month_str(-1))
    d = reading(env, env["r101"]["id"], "electric", "130", TODAY, month=CUR).json()["data"]
    assert d["unit_price"] == 4.2 and d["amount"] == 126.0, d


def test_UTILITY_003_房间单价0是免费而非继承(env):
    """D-边界：房间电价 0 表示这间房免费用电，不能回退到院落默认价。"""
    r = env["client"].put(f"/api/v1/rooms/{env['r101']['id']}", headers=env["admin"],
                         json={"courtyard_id": env["courtyard"]["id"], "room_no": "101",
                               "rent_price": "1000", "electric_price": "0"})
    assert r.status_code == 200, r.text
    reading(env, env["r101"]["id"], "electric", "100", TODAY.replace(day=1), month=month_str(-1))
    d = reading(env, env["r101"]["id"], "electric", "130", TODAY, month=CUR).json()["data"]
    assert d["unit_price"] == 0.0, f"单价 0 应保留 0，实际继承为 {d['unit_price']}"
    assert d["usage_amount"] == 30.0


def test_UTILITY_004_首条读数不计费(env):
    d = reading(env, env["r102"]["id"], "electric", "50", TODAY, month=CUR).json()["data"]
    assert d["usage_amount"] is None and d["amount"] is None, d


def test_UTILITY_005_读数倒退被拒(env):
    reading(env, env["r101"]["id"], "electric", "100", TODAY.replace(day=1), month=month_str(-1))
    reading(env, env["r101"]["id"], "electric", "130", TODAY, month=CUR)
    r = reading(env, env["r101"]["id"], "electric", "80", TODAY, month=CUR)
    assert r.status_code == 400, r.text


def test_UTILITY_006_抄表金额中值(env):
    """D-01：用量 1.25 × 单价 0.10 = 0.125，期望 0.13（与 q2 的 HALF_UP 一致）。"""
    r = env["client"].put(f"/api/v1/rooms/{env['r101']['id']}", headers=env["admin"],
                         json={"courtyard_id": env["courtyard"]["id"], "room_no": "101",
                               "rent_price": "1000", "electric_price": "0.10"})
    assert r.status_code == 200, r.text
    reading(env, env["r101"]["id"], "electric", "100", TODAY.replace(day=1), month=month_str(-1))
    d = reading(env, env["r101"]["id"], "electric", "101.25", TODAY, month=CUR).json()["data"]
    assert d["amount"] == 0.13, f"中值应舍成 0.13（q2 HALF_UP），实际 {d['amount']}"


def test_UTILITY_007_同月重复录入被拒(env):
    reading(env, env["r101"]["id"], "electric", "130", TODAY, month=CUR)
    r = reading(env, env["r101"]["id"], "electric", "140", TODAY, month=CUR)
    assert r.status_code == 400, r.text


def test_UTILITY_008_修改读数重算金额(env):
    reading(env, env["r101"]["id"], "electric", "100", TODAY.replace(day=1), month=month_str(-1))
    d = reading(env, env["r101"]["id"], "electric", "130", TODAY, month=CUR).json()["data"]
    r = env["client"].put(f"/api/v1/meter-readings/{d['id']}", headers=env["admin"],
                         json={"reading": "150"})
    assert r.status_code == 200, r.text
    after = r.json()["data"]
    assert after["usage_amount"] == 50.0 and after["amount"] == 250.0, after


def test_UTILITY_009_抄表后出账承载(env):
    reading(env, env["r101"]["id"], "electric", "100", TODAY.replace(day=1), month=month_str(-1))
    reading(env, env["r101"]["id"], "electric", "130", TODAY, month=CUR)
    gen(env, CUR)
    b = detail_of(env, env["A"]["id"], "rent")
    assert Decimal(str(b["detail"]["electric"])) == Decimal("150.0")
    assert b["amount_due"] == 1150.00


def test_UTILITY_011_批量抄表(env):
    r = env["client"].post("/api/v1/meter-readings/batch", headers=env["admin"], json={
        "period": CUR,
        "items": [
            {"room_id": env["r101"]["id"], "meter_type": "electric", "reading": "200"},
            {"room_id": env["r102"]["id"], "meter_type": "electric", "reading": "300"},
        ]})
    assert r.status_code == 200, r.text


def test_UTILITY_012_读数上限边界(env):
    r = reading(env, env["r102"]["id"], "electric", "9999999999.99", TODAY, month=CUR)
    assert r.status_code == 200, r.text


def test_UTILITY_013_读数超上限(env):
    r = reading(env, env["r102"]["id"], "electric", "10000000000.00", TODAY, month=CUR)
    assert r.status_code == 422, f"超上限应 422，实际 {r.status_code} {r.text}"


def test_UTILITY_015_固定费上限(env):
    # 规则变化（D8）：固定费用整体取消，任何非空 fixed_fees 都 422（超上限更是如此）
    r = env["client"].post("/api/v1/leases", headers=env["admin"], json={
        "room_id": env["blanks"][0]["id"], "tenant_id": env["free"][0]["id"],
        "start_date": (TODAY - timedelta(days=10)).isoformat(), "end_date": "2027-06-30",
        "rent_price": "1000", "deposit": "0",
        "fixed_fees": [{"name": "网费", "amount": "100000"}]})
    assert r.status_code == 422, f"固定费超 99999 应 422，实际 {r.status_code}"
