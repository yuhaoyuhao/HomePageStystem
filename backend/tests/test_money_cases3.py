"""用例执行（第三批）：OVERDUE / REPORT / LIMIT / COMBO —— 逾期、报表、上限与交叉场景。

对应 docs/testing/金额逻辑黑盒测试用例.md。
"""
from datetime import date, timedelta
from decimal import Decimal

import pytest

from conftest import TODAY, bills_of, month_str

CUR = TODAY.strftime("%Y-%m")
NEXT = month_str(1)
LAST_DAY = date(int(CUR[:4]), int(CUR[5:7]), 1) - timedelta(days=1)   # 上月末


@pytest.fixture()
def env(client, admin):
    """基线：1 院落 + 房间 101（A 月付 1000/押金 1000）+ 空白房 + 自由租客，押金已付。"""
    # 规则变化（ADR-0010）：水表不再新录，抄表算例改用电表（院落电价设成默认水价 5.00，
    # 数字不变）；签约默认电费押金不在这组冻结算例的口径内，默认值设 0（电费押金的用例见
    # test_electric_deposit_water_fee.py 与文档 DEPOSIT-013~019）
    cy = client.post("/api/v1/courtyards", headers=admin,
                     json={"name": "测试小院", "address": "测试路 1 号", "electric_price": "5.00"}).json()["data"]
    assert client.put("/api/v1/config", headers=admin,
                      json={"items": {"electric_deposit_default": "0"}}).status_code == 200
    r101 = client.post("/api/v1/rooms", headers=admin,
                       json={"courtyard_id": cy["id"], "room_no": "101", "rent_price": "1000"}).json()["data"]
    blanks = [client.post("/api/v1/rooms", headers=admin,
                          json={"courtyard_id": cy["id"], "room_no": f"1{n:02d}",
                                "rent_price": "1000"}).json()["data"] for n in (4, 5, 6)]
    t1 = client.post("/api/v1/tenants", headers=admin,
                     json={"name": "张三", "phone": "13800000001"}).json()["data"]
    free = [client.post("/api/v1/tenants", headers=admin,
                        json={"name": f"租客{i}", "phone": f"139000000{i:02d}"}).json()["data"]
            for i in (1, 2, 3)]
    a = client.post("/api/v1/leases", headers=admin, json={
        "room_id": r101["id"], "tenant_id": t1["id"],
        "start_date": (TODAY - timedelta(days=65)).isoformat(),
        "end_date": (TODAY + timedelta(days=300)).isoformat(),
        "rent_price": "1000", "deposit": "1000"}).json()["data"]
    client.post("/api/v1/bills/generate", headers=admin, json={"period": CUR})
    dep = next(x for x in bills_of(client, admin, a["id"]) if x["type"] == "deposit")
    client.post(f"/api/v1/bills/{dep['id']}/pay", headers=admin,
                json={"amount": "1000.00", "pay_method": "cash"})
    return {"client": client, "admin": admin, "cy": cy, "A": a, "r101": r101,
            "blanks": blanks, "free": free}


def gen(env, period):
    r = env["client"].post("/api/v1/bills/generate", headers=env["admin"], json={"period": period})
    assert r.status_code == 200, r.text
    return r.json()["data"]


def manual_bill(env, lease_id, amount, due_date, btype="other", period=None):
    payload = {"lease_id": lease_id, "type": btype, "amount_due": str(amount),
               "due_date": due_date.isoformat()}
    if period:
        payload["period"] = period
    r = env["client"].post("/api/v1/bills", headers=env["admin"], json=payload)
    assert r.status_code == 200, r.text
    return r.json()["data"]


def pay(env, bill_id, amount, **kw):
    payload = {"amount": str(amount), "pay_method": "cash"}
    payload.update(kw)
    return env["client"].post(f"/api/v1/bills/{bill_id}/pay", headers=env["admin"], json=payload)


def kpi(env):
    return env["client"].get("/api/v1/dashboard/stats", headers=env["admin"]).json()["data"]


# --------------------------------------------------------------------------- OVERDUE
def test_OVERDUE_001_应缴日等于今天不逾期(env):
    """宽限 0 天：应缴日 = 今天不算逾期（判定是 due_date < 今天）。"""
    b = manual_bill(env, env["A"]["id"], "100.00", TODAY)
    ids = [x["id"] for x in env["client"].get("/api/v1/bills", headers=env["admin"],
                                              params={"status": "overdue", "page_size": 100}
                                              ).json()["data"]["items"]]
    assert b["id"] not in ids, "应缴日=今天不该算逾期"


def test_OVERDUE_002_应缴日昨天算逾期(env):
    b = manual_bill(env, env["A"]["id"], "100.00", TODAY - timedelta(days=1))
    ids = [x["id"] for x in env["client"].get("/api/v1/bills", headers=env["admin"],
                                              params={"status": "overdue", "page_size": 100}
                                              ).json()["data"]["items"]]
    assert b["id"] in ids, "应缴日=昨天应算逾期"
    assert kpi(env)["kpi"]["overdue_amount"] >= 100.00


def test_OVERDUE_003_宽限期生效(env):
    assert env["client"].put("/api/v1/config", headers=env["admin"],
                             json={"items": {"overdue_grace_days": "3"}}).status_code == 200
    b = manual_bill(env, env["A"]["id"], "100.00", TODAY - timedelta(days=1))
    ids = [x["id"] for x in env["client"].get("/api/v1/bills", headers=env["admin"],
                                              params={"status": "overdue", "page_size": 100}
                                              ).json()["data"]["items"]]
    assert b["id"] not in ids, "宽限 3 天内不该逾期"


def test_OVERDUE_004_宽限期外仍逾期(env):
    env["client"].put("/api/v1/config", headers=env["admin"],
                      json={"items": {"overdue_grace_days": "3"}})
    b = manual_bill(env, env["A"]["id"], "100.00", TODAY - timedelta(days=4))
    ids = [x["id"] for x in env["client"].get("/api/v1/bills", headers=env["admin"],
                                              params={"status": "overdue", "page_size": 100}
                                              ).json()["data"]["items"]]
    assert b["id"] in ids, "超过宽限期应逾期"


def test_OVERDUE_005_退款单不算逾期(env):
    gen(env, CUR)
    env["client"].post(f"/api/v1/leases/{env['A']['id']}/checkout", headers=env["admin"],
                       json={"compensation": "0"})
    refund = next(x for x in bills_of(env["client"], env["admin"], env["A"]["id"])
                  if x["type"] == "deposit_refund")
    ids = [x["id"] for x in env["client"].get("/api/v1/bills", headers=env["admin"],
                                              params={"status": "overdue", "page_size": 100}
                                              ).json()["data"]["items"]]
    assert refund["id"] not in ids, "退款单是房东欠租客，不该算逾期"


def test_OVERDUE_006_作废单不算逾期(env):
    b = manual_bill(env, env["A"]["id"], "100.00", TODAY - timedelta(days=10))
    assert env["client"].post(f"/api/v1/bills/{b['id']}/void", headers=env["admin"]).status_code == 200
    ids = [x["id"] for x in env["client"].get("/api/v1/bills", headers=env["admin"],
                                              params={"status": "overdue", "page_size": 100}
                                              ).json()["data"]["items"]]
    assert b["id"] not in ids, "作废单不该算逾期"


def test_OVERDUE_008_账龄分桶边界(env):
    """逾期 1 / 30 / 31 / 60 / 61 / 90 / 91 天各一笔，落进对应桶。

    先把基线里 9 月的租金单作废（它 due 9/1、已逾期 28 天），避免污染分桶。
    """
    rent = next(x for x in bills_of(env["client"], env["admin"], env["A"]["id"]) if x["type"] == "rent")
    env["client"].post(f"/api/v1/bills/{rent['id']}/void", headers=env["admin"])
    for days in (1, 30, 31, 60, 61, 90, 91):
        manual_bill(env, env["A"]["id"], "10.00", TODAY - timedelta(days=days))
    aging = kpi(env)["aging"]
    got = {a["label"]: a["count"] for a in aging}
    assert got.get("1-30天") == 2, aging
    assert got.get("31-60天") == 2, aging
    assert got.get("61-90天") == 2, aging
    assert got.get("90天以上") == 1, aging


def test_OVERDUE_009_宽限天数被钳制到上限90(env):
    """配 999 天宽限：95 天前到期仍应逾期（宽限被钳到 90），85 天前不逾期。

    系统设置页现在保存时就拒绝越界值（400），所以 999 只可能来自历史数据或手工改库；
    这里直接写库模拟它，验证读取侧的钳制仍兜底。
    """
    from sqlalchemy import text

    from app.core.database import engine

    assert env["client"].put("/api/v1/config", headers=env["admin"],
                             json={"items": {"overdue_grace_days": "999"}}).status_code == 400
    with engine.begin() as conn:
        conn.execute(text("UPDATE sys_config SET value = '999' WHERE `key` = 'overdue_grace_days'"))
    old = manual_bill(env, env["A"]["id"], "100.00", TODAY - timedelta(days=95))
    recent = manual_bill(env, env["A"]["id"], "100.00", TODAY - timedelta(days=85))
    ids = [x["id"] for x in env["client"].get("/api/v1/bills", headers=env["admin"],
                                              params={"status": "overdue", "page_size": 100}
                                              ).json()["data"]["items"]]
    assert old["id"] in ids, "95 天前到期：宽限上限 90 → 仍逾期"
    assert recent["id"] not in ids, "85 天前到期：在 90 天宽限内 → 不逾期"


# --------------------------------------------------------------------------- REPORT
def test_REPORT_001_收款分摊计入减免行(env):
    """把 1000 的应收改成 800（产生 discount -200）并收 800 → 收入报表租金 800，不得记 1000。"""
    gen(env, CUR)
    rent = next(x for x in bills_of(env["client"], env["admin"], env["A"]["id"]) if x["type"] == "rent")
    upd = env["client"].put(f"/api/v1/bills/{rent['id']}", headers=env["admin"],
                           json={"amount_due": "800.00"})
    assert upd.status_code == 200, upd.text
    after_upd = env["client"].get(f"/api/v1/bills/{rent['id']}", headers=env["admin"]).json()["data"]
    assert Decimal(str(after_upd["detail"]["discount"])) == Decimal("-200.00"), after_upd["detail"]
    pay(env, rent["id"], "800.00")
    row = next(r for r in env["client"].get("/api/v1/reports/income", headers=env["admin"],
                                             params={"months": 1}).json()["data"]["rows"]
               if r["month"] == CUR)
    assert row["rent_received"] == 800.00, f"减免后不得按原租金记收入：{row}"
    assert row["received"] == 800.00, row
    assert row["rent_received"] + row["utility_received"] + row["other_received"] == row["received"], row


def test_REPORT_002_退租折算后收入不虚增(env):
    """收清 1000 退租（折算 966.67，多缴 33.33）→ 收入不是 1033.33；退给租客的多缴 33.33
    在退租账期从租金实收里冲回（ADR-0005 补充），租金实收 = 966.67。"""
    gen(env, CUR)
    rent = next(x for x in bills_of(env["client"], env["admin"], env["A"]["id"]) if x["type"] == "rent")
    pay(env, rent["id"], "1000.00")
    env["client"].post(f"/api/v1/leases/{env['A']['id']}/checkout", headers=env["admin"],
                       json={"compensation": "0"})
    row = next(r for r in env["client"].get("/api/v1/reports/income", headers=env["admin"],
                                             params={"months": 1}).json()["data"]["rows"]
               if r["month"] == CUR)
    assert row["rent_received"] == 966.67, row
    assert row["overpaid_returned"] == 33.33, row
    assert row["received"] == 966.67, f"退回的多缴不是收入：{row}"


def test_REPORT_003_押金台账不混多缴(env):
    gen(env, CUR)
    rent = next(x for x in bills_of(env["client"], env["admin"], env["A"]["id"]) if x["type"] == "rent")
    pay(env, rent["id"], "1000.00")
    data = env["client"].post(f"/api/v1/leases/{env['A']['id']}/checkout", headers=env["admin"],
                              json={"compensation": "0"}).json()["data"]
    assert data["overpaid"] > 0, "该场景应产生多缴"
    s = env["client"].get("/api/v1/reports/deposit", headers=env["admin"]).json()["data"]["summary"]
    assert s["holding"] == 1000.0, f"在手押金应为 1000（未退）：{s}"
    assert s["pending_refund"] == 1000.0, f"待退押金不该含多缴：{s}"
    assert s["pending_overpaid"] == float(data["overpaid"]), s


def test_REPORT_004_台账含多缴拆分字段(env):
    gen(env, CUR)
    rent = next(x for x in bills_of(env["client"], env["admin"], env["A"]["id"]) if x["type"] == "rent")
    pay(env, rent["id"], "1000.00")
    data = env["client"].post(f"/api/v1/leases/{env['A']['id']}/checkout", headers=env["admin"],
                              json={"compensation": "0"}).json()["data"]
    refund = next(x for x in bills_of(env["client"], env["admin"], env["A"]["id"])
                  if x["type"] == "deposit_refund")
    row = next(r for r in env["client"].get("/api/v1/reports/deposit", headers=env["admin"]
                                            ).json()["data"]["rows"] if r["id"] == refund["id"])
    assert row["overpaid"] == float(data["overpaid"]), row
    # 登记全额退款后：押金部分核销、多缴单独核销、在手押金归零
    env["client"].post(f"/api/v1/bills/{refund['id']}/refund", headers=env["admin"],
                      json={"amount": str(refund["amount_due"]), "pay_method": "cash"})
    s = env["client"].get("/api/v1/reports/deposit", headers=env["admin"]).json()["data"]["summary"]
    assert s["refunded"] == 1000.0 and s["holding"] == 0.0, s
    assert s["refunded_overpaid"] == float(data["overpaid"]), s
    assert s["pending_overpaid"] == 0.0, s


def test_REPORT_005_账期口径与到账月口径并存(env):
    gen(env, CUR)
    rent = next(x for x in bills_of(env["client"], env["admin"], env["A"]["id"]) if x["type"] == "rent")
    pay(env, rent["id"], "1000.00")
    row = next(r for r in env["client"].get("/api/v1/reports/income", headers=env["admin"],
                                             params={"months": 1}).json()["data"]["rows"]
               if r["month"] == CUR)
    assert row["period_received"] == 1000.0 and row["received"] == 1000.0, row


def test_REPORT_006_维修成本分类合计等于总计(env):
    data = env["client"].get("/api/v1/reports/cost", headers=env["admin"],
                             params={"months": 12}).json()["data"]
    total = round(sum(c["amount"] for c in data["by_category"]), 2)
    assert total == data["total"], f"分类合计 {total} ≠ 总计 {data['total']}"


def test_REPORT_007_收入导出与页面一致(env):
    gen(env, CUR)
    rent = next(x for x in bills_of(env["client"], env["admin"], env["A"]["id"]) if x["type"] == "rent")
    pay(env, rent["id"], "1000.00")
    r = env["client"].get("/api/v1/reports/income/export", headers=env["admin"], params={"months": 1})
    assert r.status_code == 200 and "spreadsheetml" in r.headers["content-type"]


def test_REPORT_009_收入合计交叉校验(env):
    gen(env, CUR)
    rent = next(x for x in bills_of(env["client"], env["admin"], env["A"]["id"]) if x["type"] == "rent")
    pay(env, rent["id"], "1000.00")
    d = env["client"].get("/api/v1/reports/income", headers=env["admin"],
                          params={"months": 3}).json()["data"]
    for row in d["rows"]:
        assert round(row["rent_received"] + row["utility_received"] + row["other_received"], 2) \
            == row["received"], row
    t = d["total"]
    assert round(t["rent"] + t["utility"] + t["other"], 2) == t["received"], t


# --------------------------------------------------------------------------- LIMIT
def test_LIMIT_001_金额上限边界(env):
    b = manual_bill(env, env["A"]["id"], "99999999.99", TODAY)
    assert b["amount_due"] == 99999999.99


def test_LIMIT_002_金额超上限不报500(env):
    r = env["client"].post("/api/v1/bills", headers=env["admin"], json={
        "lease_id": env["A"]["id"], "type": "other", "amount_due": "100000000.00",
        "due_date": TODAY.isoformat()})
    assert r.status_code == 422, f"超上限应 422：{r.status_code} {r.text}"


def test_LIMIT_005_负数入参(env):
    cid = env["cy"]["id"]
    room = env["client"].post("/api/v1/rooms", headers=env["admin"], json={
        "courtyard_id": cid, "room_no": "NEG1", "rent_price": "-1"})
    assert room.status_code == 422, f"负租金应 422：{room.status_code} {room.text}"
    lease = env["client"].post("/api/v1/leases", headers=env["admin"], json={
        "room_id": env["blanks"][0]["id"], "tenant_id": env["free"][0]["id"],
        "start_date": (TODAY - timedelta(days=5)).isoformat(), "end_date": "2027-06-30",
        "rent_price": "1000", "deposit": "-1"})
    assert lease.status_code == 422, f"负押金应 422：{lease.status_code} {lease.text}"
    reading = env["client"].post("/api/v1/meter-readings", headers=env["admin"], json={
        "room_id": env["r101"]["id"], "meter_type": "electric", "reading": "-1"})
    assert reading.status_code == 422, f"负读数应 422：{reading.status_code} {reading.text}"


def test_LIMIT_004_面积上限边界(env):
    r = env["client"].post("/api/v1/rooms", headers=env["admin"], json={
        "courtyard_id": env["cy"]["id"], "room_no": "AREA1", "rent_price": "1000", "area": "9999.99"})
    assert r.status_code == 200, r.text


def test_LIMIT_006_读数超上限(env):
    r = env["client"].post("/api/v1/meter-readings", headers=env["admin"], json={
        "room_id": env["r101"]["id"], "meter_type": "electric", "reading": "10000000000.00"})
    assert r.status_code == 422, f"读数超 READING_MAX 应 422：{r.status_code} {r.text}"


# --------------------------------------------------------------------------- COMBO
def test_COMBO_002_多期出账收款后自检绿(env):
    for p in (month_str(-2), month_str(-1), CUR):
        gen(env, p)
    rent = [x for x in bills_of(env["client"], env["admin"], env["A"]["id"]) if x["type"] == "rent"]
    for b in rent:
        assert pay(env, b["id"], str(b["amount_due"])).status_code == 200
    data = env["client"].get("/api/v1/system/invariants", headers=env["admin"]).json()["data"]
    broken = {c["key"]: c["samples"] for c in data["checks"] if not c["ok"]}
    assert not broken, broken


def test_COMBO_003_同房换租不双收(env):
    """A 退租 → 同房签新租客 → 出账：房态 rented、水电不双收。"""
    gen(env, CUR)
    env["client"].post(f"/api/v1/leases/{env['A']['id']}/checkout", headers=env["admin"],
                       json={"compensation": "0"})
    new_lease = env["client"].post("/api/v1/leases", headers=env["admin"], json={
        "room_id": env["r101"]["id"], "tenant_id": env["free"][0]["id"],
        # 规则变化（U-08 / D5）：上一任占用到退租日（今天），新合同起租日早于退租日即冲突；
        # 原来从 TODAY-2 起租会让这两天两人各收一份租金。改成同日换租（起租日 = 退租日）
        "start_date": TODAY.isoformat(),
        "end_date": (TODAY + timedelta(days=300)).isoformat(),
        "rent_price": "1200", "deposit": "1200"})
    assert new_lease.status_code == 200, new_lease.text
    gen(env, CUR)
    bills = [x for x in bills_of(env["client"], env["admin"], new_lease.json()["data"]["id"])
             if x["type"] == "rent"]
    assert len(bills) == 1, bills
    rooms = env["client"].get("/api/v1/rooms", headers=env["admin"],
                              params={"keyword": "101"}).json()["data"]["items"]
    assert rooms[0]["status"] == "rented", rooms
    assert env["client"].get("/api/v1/system/invariants", headers=env["admin"]
                             ).json()["data"]["ok"] is True


def test_COMBO_004_退租终读成为新租客的上次读数(env):
    """退租终读覆盖当月那条记录，previous 指向**上月末**（不是当月被覆盖前的 150）。"""
    env["client"].post("/api/v1/meter-readings", headers=env["admin"], json={
        "room_id": env["r101"]["id"], "meter_type": "electric", "reading": "100",
        "reading_date": date(int(month_str(-1)[:4]), int(month_str(-1)[5:7]), 1).isoformat(),
        "billing_month": month_str(-1)})
    env["client"].post("/api/v1/meter-readings", headers=env["admin"], json={
        "room_id": env["r101"]["id"], "meter_type": "electric", "reading": "150",
        "reading_date": TODAY.isoformat(), "billing_month": CUR})
    # 退租时终读 200（比当月那条 150 高）
    r = env["client"].post(f"/api/v1/leases/{env['A']['id']}/checkout", headers=env["admin"],
                          json={"compensation": "0", "electric_reading": "200"})
    assert r.status_code == 200, r.text
    readings = env["client"].get("/api/v1/meter-readings", headers=env["admin"],
                                params={"room_id": env["r101"]["id"], "period": CUR}).json()["data"]["items"]
    latest = readings[0]
    assert latest["reading"] == 200.0, latest
    assert latest["previous_reading"] == 100.0, f"previous 应为上月末读数 100：{latest}"
    assert latest["amount"] == 500.0, f"(200-100)×5.00 = 500：{latest}"


def test_COMBO_005_押金总量守恒(env):
    """押金收了多少，最终就要退多少 + 仍在手上的余额 = 实收（不多不少）。"""
    gen(env, CUR)
    rent = next(x for x in bills_of(env["client"], env["admin"], env["A"]["id"]) if x["type"] == "rent")
    pay(env, rent["id"], "966.67")   # 按折算额收清 → 无多缴
    data = env["client"].post(f"/api/v1/leases/{env['A']['id']}/checkout", headers=env["admin"],
                              json={"compensation": "0"}).json()["data"]
    assert data["deposit"] == 1000.0 and data["overpaid"] == 0.0 and data["refund"] == 1000.0, data
    s = env["client"].get("/api/v1/reports/deposit", headers=env["admin"]).json()["data"]["summary"]
    assert s["collected"] == 1000.0, s
    assert s["pending_refund"] == 1000.0 and s["pending_overpaid"] == 0.0, s
    refund = next(x for x in bills_of(env["client"], env["admin"], env["A"]["id"])
                  if x["type"] == "deposit_refund")
    env["client"].post(f"/api/v1/bills/{refund['id']}/refund", headers=env["admin"],
                      json={"amount": str(refund["amount_due"]), "pay_method": "cash"})
    s = env["client"].get("/api/v1/reports/deposit", headers=env["admin"]).json()["data"]["summary"]
    assert s["holding"] == 0.0 and s["refunded"] == 1000.0, s
