"""不变量自检：正常数据全绿、人为破坏能查出、告警一天一条、工作台红条数据、CHECK 约束生效。"""
import re

import pytest
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.database import engine

CHECK_KEYS = {
    "bill_due",
    "received_sum",
    "amount_bounds",
    "room_status",
    "deposit_refund",
    "meter_without_bill",
    "terminated_unpaid",
    "income_allocation",
}


def _broken(client, admin) -> dict:
    """跑一次自检，返回 {key: check}（只含报红的项）。"""
    data = client.get("/api/v1/system/invariants", headers=admin).json()["data"]
    return {c["key"]: c for c in data["checks"] if not c["ok"]}


def _lease_with_bill(client, admin, base_data):
    """建一份带账单的合同，返回 (lease_id, bill_id)。"""
    from datetime import timedelta

    from conftest import TODAY

    r = client.post(
        "/api/v1/leases",
        headers=admin,
        json={
            "room_id": base_data["room1"],
            "tenant_id": base_data["tenant_id"],
            "start_date": (TODAY - timedelta(days=10)).isoformat(),
            "end_date": (TODAY + timedelta(days=300)).isoformat(),
            "rent_price": "1000",
            "deposit": "1000",
        },
    )
    assert r.status_code == 200, r.text
    lease = r.json()["data"]
    bills = client.get(
        "/api/v1/bills", headers=admin, params={"lease_id": lease["id"], "page_size": 10}
    ).json()["data"]["items"]
    assert bills, "签约后至少要有一张押金账单"
    return lease["id"], bills[0]["id"]


def test_check_received_sum_can_actually_fire(client, admin, base_data):
    """检查 2 必须证明自己会响。

    一个从没被证明会报红的检查器，和一个永远返回零的检查器看不出区别。这里直连改库
    把 amount_received 改成与流水不符——绕过 payment_service 的唯一写入口。
    """
    _lease_id, bill_id = _lease_with_bill(client, admin, base_data)
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE bill SET amount_received = amount_due + 1 WHERE id = :id"), {"id": bill_id}
        )
    broken = _broken(client, admin)
    assert "received_sum" in broken, "直改了 amount_received，检查 2 必须报红"
    assert broken["received_sum"]["violations"] >= 1
    assert broken["received_sum"]["samples"]


def test_check_amount_bounds_can_actually_fire(client, admin, base_data):
    """检查 3 必须证明自己会响：作废单带着收款。

    金额非负那两条已交给 DB CHECK 约束（负值根本插不进来），这一项剩下的职责就是
    「未退租合同超收」与「作废单有收款」。至少要有人证明它会响。
    """
    _lease_id, bill_id = _lease_with_bill(client, admin, base_data)
    with engine.begin() as conn:
        # 正常路径禁止这么干：作废要求未收款
        conn.execute(
            text("UPDATE bill SET status = 'voided', amount_received = amount_due WHERE id = :id"),
            {"id": bill_id},
        )
    broken = _broken(client, admin)
    assert "amount_bounds" in broken, "作废单有收款必须报红"
    assert broken["amount_bounds"]["samples"]


def test_check_terminated_unpaid_can_actually_fire(client, admin, base_data):
    """检查 7 必须证明自己会响：已退租合同在退租账期之后还有一分没收的账单。"""
    from datetime import timedelta

    from conftest import TODAY

    lease_id, bill_id = _lease_with_bill(client, admin, base_data)
    checkout = (TODAY - timedelta(days=5)).strftime("%Y-%m-%d")
    after = (TODAY + timedelta(days=200)).strftime("%Y-%m")
    with engine.begin() as conn:
        # 改成出账周期单（rent）：「退租账期之后不再追缴」只对出账周期单成立，
        # 手工单/押金单退租后照常追缴，不算残留（overdue.BILLING_CYCLE_CODES）
        conn.execute(
            text("UPDATE bill SET type = 'rent', period = :p, status = 'unpaid', amount_received = 0 WHERE id = :id"),
            {"p": after, "id": bill_id},
        )
        conn.execute(
            text("UPDATE lease SET status = 'terminated', checkout_date = :d WHERE id = :id"),
            {"d": checkout, "id": lease_id},
        )
    broken = _broken(client, admin)
    assert "terminated_unpaid" in broken, "已退租合同不该有未收残单，检查 7 必须报红"
    assert broken["terminated_unpaid"]["samples"]


def test_check_income_allocation_can_actually_fire(client, admin, base_data):
    """检查 8 必须证明自己会响：计收入的收款流水被抹掉入账分桶就报红；押金单的流水不算收入，不报。"""
    from conftest import TODAY

    lease_id, deposit_bill_id = _lease_with_bill(client, admin, base_data)
    other = client.post("/api/v1/bills", headers=admin, json={
        "lease_id": lease_id, "type": "other", "amount_due": "50", "due_date": TODAY.isoformat(),
    })
    assert other.status_code == 200, other.text
    other_id = other.json()["data"]["id"]
    for bill_id, amount in ((other_id, "50"), (deposit_bill_id, "100")):
        r = client.post(f"/api/v1/bills/{bill_id}/pay", headers=admin, json={"amount": amount, "pay_method": "wechat"})
        assert r.status_code == 200, r.text
    assert "income_allocation" not in _broken(client, admin)

    with engine.begin() as conn:
        conn.execute(text("UPDATE payment_record SET income_allocation = NULL WHERE bill_id IN (:a, :b)"),
                     {"a": other_id, "b": deposit_bill_id})
    broken = _broken(client, admin)
    assert "income_allocation" in broken, "计收入的流水缺分桶必须报红"
    assert broken["income_allocation"]["violations"] == 1, broken["income_allocation"]


def test_check_deposit_refund_shares_the_production_deposit_definition(client, admin, base_data):
    """检查 5 的押金侧必须与退租结算用同一套口径（含接续链、含作废单）。

    这条以前是反过来的：检查器自己写了一份聚合 SQL，把作废单过滤掉，而生产口径刻意
    保留作废单。两份口径不一致，逼得退租结算在写路径上加一个「结转押金账单」的补丁
    来对齐检查器（注释原文：「自检的『退款 ≤ 押金实收』才对得上」）。

    现在检查器读 `deposit_settlement` 的口径，补丁不再是检查通过的前提。
    这里断言的是「干净的退租流程不会让检查 5 报红」——若检查器与生产口径再次漂移，
    正常业务会开始报错，这条会红。
    """
    broken = _broken(client, admin)
    assert "deposit_refund" not in broken, f"正常数据不该触发押金检查：{broken.get('deposit_refund')}"


def test_invariants_green_on_clean_data(client, admin, base_data):
    r = client.get("/api/v1/system/invariants", headers=admin)
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["ok"] is True
    assert {c["key"] for c in data["checks"]} == CHECK_KEYS
    assert all(c["violations"] == 0 for c in data["checks"])
    # 干净数据也带 checked_at，方便对日志排查「什么时候看的」
    assert data["checked_at"]


def test_invariants_requires_auth(client):
    assert client.get("/api/v1/system/invariants").status_code == 401


def test_invariants_detects_broken_status_and_alerts_once(client, admin, base_data):
    # 绕过接口直连改库：房间改成「在租」但没有任何合同 → 房态派生不变量被破坏
    with engine.begin() as conn:
        conn.execute(text("UPDATE room SET status = 'rented' WHERE id = :id"), {"id": base_data["room1"]})

    data = client.get("/api/v1/system/invariants", headers=admin).json()["data"]
    assert data["ok"] is False
    broken = {c["key"]: c for c in data["checks"] if not c["ok"]}
    assert "room_status" in broken
    assert broken["room_status"]["violations"] >= 1
    assert broken["room_status"]["samples"], "给出可读样本，人才知道去修哪间房"
    # 每条样本带一个「去哪儿处理」的目标，与样本一一对应；页面据此放跳转按钮
    assert broken["room_status"]["targets"] == [{"type": "room", "room_id": base_data["room1"]}]
    assert all(len(c["targets"]) == len(c["samples"]) for c in data["checks"])

    # 告警一天只写一条：再刷一次端点，操作日志里「系统自检」仍只有一条
    client.get("/api/v1/system/invariants", headers=admin)
    logs = client.get("/api/v1/logs", headers=admin, params={"module": "系统自检"}).json()["data"]["items"]
    assert len(logs) == 1
    assert logs[0]["action"] == "发现数据不一致"

    # 工作台直接展示问题位置及建议，不再只给一条校验名称。
    stats = client.get("/api/v1/dashboard/stats", headers=admin).json()["data"]
    assert stats["integrity"]["ok"] is False
    assert "房态与合同派生一致" in stats["integrity"]["broken"]
    issue = next(c for c in stats["integrity"]["issues"] if c["key"] == "room_status")
    assert issue["title"] == "房间状态与合同记录不一致"
    assert issue["advice"]
    assert "当前为「在租」" in issue["samples"][0]
    assert "合同记录对应「空置」" in issue["samples"][0]
    assert stats["integrity"]["checked_at"]

    # 直接处理：管理员点「按合同重算房态」，这间房回到合同派生的状态，留操作日志；
    # 自检与工作台摘要都立刻转绿（不等缓存过期）
    fix_url = "/api/v1/system/invariants/room-status/fix"
    fixed = client.post(fix_url, headers=admin, params={"room_id": base_data["room1"]})
    assert fixed.status_code == 200, fixed.text
    assert fixed.json()["data"] == {
        "room_id": base_data["room1"], "room_no": "101", "from": "rented", "to": "vacant", "changed": True,
    }
    again = client.get("/api/v1/system/invariants", headers=admin).json()["data"]
    assert next(c for c in again["checks"] if c["key"] == "room_status")["ok"] is True
    assert client.get("/api/v1/dashboard/stats", headers=admin).json()["data"]["integrity"]["ok"] is True
    with engine.begin() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM operation_log WHERE action = '按合同重算房态'")).scalar() == 1
    # 已经一致的房间再点一次：不改、不记日志
    assert client.post(fix_url, headers=admin, params={"room_id": base_data["room1"]}).json()["data"]["changed"] is False
    with engine.begin() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM operation_log WHERE action = '按合同重算房态'")).scalar() == 1
    assert client.post(fix_url, headers=admin, params={"room_id": 999999}).status_code == 404


def test_room_fix_rolls_back_daily_sync_when_invalidation_fails(client, admin, base_data, monkeypatch):
    from app.api.v1 import system
    from app.core.errors import AppError
    from app.services.lease_lifecycle import SYNC_KEY

    room = {"id": base_data["room1"]}
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM sys_state WHERE `key` = :key"), {"key": SYNC_KEY})
        conn.execute(text("UPDATE room SET status = 'rented' WHERE id = :id"), room)

    def fail(db):
        raise AppError(409, "测试：失效失败", "test_invalidation_failed")

    monkeypatch.setattr(system, "forget_summary", fail)
    response = client.post("/api/v1/system/invariants/room-status/fix", headers=admin, params={"room_id": room["id"]})
    assert response.json()["error"] == "test_invalidation_failed"
    with engine.connect() as conn:
        assert conn.execute(text("SELECT status FROM room WHERE id = :id"), room).scalar_one() == "rented"
        assert conn.execute(text("SELECT value FROM sys_state WHERE `key` = :key"), {"key": SYNC_KEY}).first() is None
        assert conn.execute(text("SELECT COUNT(*) FROM operation_log WHERE action = '按合同重算房态'")).scalar() == 0


def test_invariants_single_check_query_does_not_alert(client, admin, base_data):
    # 单项查询(check_key)只看被查那一项；告警写的是当天全量结论，
    # 单项查询不得占用「每天一条」的告警额度
    with engine.begin() as conn:
        conn.execute(text("UPDATE room SET status = 'rented' WHERE id = :id"), {"id": base_data["room1"]})

    single = client.get("/api/v1/system/invariants", headers=admin,
                        params={"check_key": "room_status"}).json()["data"]
    assert single["ok"] is False
    logs = client.get("/api/v1/logs", headers=admin, params={"module": "系统自检"}).json()["data"]["items"]
    assert logs == []

    client.get("/api/v1/system/invariants", headers=admin)
    logs = client.get("/api/v1/logs", headers=admin, params={"module": "系统自检"}).json()["data"]["items"]
    assert len(logs) == 1
    assert logs[0]["action"] == "发现数据不一致"


def test_invariants_integrity_ok_on_clean_dashboard(client, admin, base_data):
    stats = client.get("/api/v1/dashboard/stats", headers=admin).json()["data"]
    assert stats["integrity"]["ok"] is True
    assert stats["integrity"]["broken"] == []
    assert stats["integrity"]["issues"] == []
    assert stats["integrity"]["checked_at"]


def _supports_check_constraint() -> bool:
    with engine.connect() as conn:
        version = conn.exec_driver_sql("SELECT VERSION()").scalar() or ""
    nums = tuple(int(x) for x in re.findall(r"\d+", version)[:3])
    if "mariadb" in version.lower():
        return nums >= (10, 2)
    return nums >= (8, 0, 16)


def test_checkout_proration_never_breaks_bill_due(client, admin, base_data):
    """正常退租折算不应让自检变红：已收 > 按天公平值时，floor 抬应收必须同步行项目。

    构造：上月账单留欠缴、本月收满 1000 后退租（住 29/30 天，公平值 966.67）。
    floor 把应收抬回已收额 1000——若只抬 amount_due 不同步明细，明细合计仍是 966.67，
    bill_due（amount_due = 行项目之和，ADR-0002）永久违规，工作台红条常驻。
    """
    from datetime import timedelta

    from app.domain.charges import Charges, q2
    from conftest import TODAY, bills_of, deposit_bill_of, month_str, pay_off

    lease = client.post(
        "/api/v1/leases",
        headers=admin,
        json={
            "room_id": base_data["room2"], "tenant_id": base_data["tenant_id"],
            "start_date": (TODAY - timedelta(days=50)).isoformat(),
            "end_date": (TODAY + timedelta(days=300)).isoformat(),
            "rent_price": "1000", "deposit": "1000",
        },
    ).json()["data"]
    deposit = deposit_bill_of(client, admin, lease["id"])
    pay_off(client, admin, deposit["id"], "1000")

    prev_period, cur_period = month_str(-1), month_str(0)
    client.post("/api/v1/bills/generate", headers=admin, json={"period": prev_period})  # 上月留欠缴，押金退款不超押金
    client.post("/api/v1/bills/generate", headers=admin, json={"period": cur_period})
    cur_bill = next(
        b for b in bills_of(client, admin, lease["id"]) if b["type"] == "rent" and b["period"] == cur_period
    )
    pay_off(client, admin, cur_bill["id"], "1000")

    r = client.post(f"/api/v1/leases/{lease['id']}/checkout", headers=admin, json={"compensation": "0"})
    assert r.status_code == 200, r.text

    # 修复点：应收被抬回已收额时，明细行项目必须同步——amount_due 是行项目之和
    after = next(b for b in bills_of(client, admin, lease["id"]) if b["id"] == cur_bill["id"])
    assert q2(after["amount_due"]) == Charges(after["detail"]).total(), (
        f"应收 {after['amount_due']} ≠ 明细合计 {Charges(after['detail']).total()}"
    )

    data = client.get("/api/v1/system/invariants", headers=admin).json()["data"]
    broken = {c["key"]: c["samples"] for c in data["checks"] if not c["ok"]}
    assert not broken, f"正常退租业务不应触发自检：{broken}"


def test_prepaid_checkout_refund_flow_stays_green(client, admin, base_data):
    """整月租金收清后月初退租（折算 + 多缴退款）全链路不得让自检变红。

    当月租金 1000 收清、月初（起租日当天）退租折算到 1 天：账面已收 1000 > 应收（多缴待退），
    登记退款（押金 1000 + 多缴）后退款实收 > 押金实收。两条都是正常业务：
    「已收 > 应收」只对未退租合同才是违规（未退租时收款接口本身禁止超收）；
    退款上限是押金 + 退款单注明的多缴（detail.overpaid），不是只比押金——否则
    每笔预收后退租都会让自检永久红灯。
    """
    from datetime import timedelta
    from decimal import Decimal

    from conftest import TODAY, bills_of, deposit_bill_of, pay_off

    from app.domain.periods import occupied_days_in, prorate

    def broken() -> dict:
        data = client.get("/api/v1/system/invariants", headers=admin).json()["data"]
        return {c["key"]: c["samples"] for c in data["checks"] if not c["ok"]}

    start = TODAY.replace(day=1)
    r = client.post("/api/v1/leases", headers=admin, json={
        "room_id": base_data["room2"], "tenant_id": base_data["tenant_id"],
        "start_date": start.isoformat(),
        "end_date": (start + timedelta(days=300)).isoformat(),
        "rent_price": "1000", "deposit": "1000",
    })
    assert r.status_code == 200, r.text
    lease = r.json()["data"]
    dep = deposit_bill_of(client, admin, lease["id"])
    pay_off(client, admin, dep["id"], "1000")
    client.post("/api/v1/bills/generate", headers=admin, json={"period": TODAY.strftime("%Y-%m")})
    rent_bill = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "rent")
    assert rent_bill["amount_due"] == 1000.0
    pay_off(client, admin, rent_bill["id"], "1000")
    assert broken() == {}

    # 月初（起租日当天）退租：应收折算到 1 天，已收 1000 不动，差额是多缴待退
    days, days_in_month = occupied_days_in(TODAY.strftime("%Y-%m"), start, start)
    overpaid = Decimal("1000") - prorate(1000, days, days_in_month)
    r = client.post(
        f"/api/v1/leases/{lease['id']}/checkout", headers=admin,
        json={"compensation": "0", "checkout_date": start.isoformat()},
    )
    assert r.status_code == 200, r.text
    assert Decimal(str(r.json()["data"]["overpaid"])) == overpaid
    assert broken() == {}

    # 登记全额退款（> 押金实收 1000，差额是多缴）后仍不得变红
    refund_bill = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "deposit_refund")
    assert Decimal(str(refund_bill["detail"]["overpaid"])) == overpaid
    rr = client.post(
        f"/api/v1/bills/{refund_bill['id']}/refund",
        headers=admin,
        json={"amount": str(refund_bill["amount_due"]), "pay_method": "cash"},
    )
    assert rr.status_code == 200, rr.text
    assert broken() == {}


def test_check_constraint_blocks_negative_amount(client, admin, base_data):
    """schema CHECK（迁移 0006）：绕过应用层直连写负数金额，数据库必须拒绝。"""
    if not _supports_check_constraint():
        pytest.skip("数据库版本不支持 CHECK 约束（需 MySQL 8.0.16+）")

    with engine.connect() as conn:
        # MySQL 的 CHECK 违规走 pymysql OperationalError(3819)，不是 IntegrityError；
        # 断言错误信息里带约束名，确保拒的是 CHECK 而不是外键/唯一约束
        with pytest.raises(SQLAlchemyError) as exc:
            conn.execute(
                text("INSERT INTO room (courtyard_id, room_no, rent_price, status) VALUES (:c, 'NEG', -1, 'rented')"),
                {"c": base_data["courtyard_id"]},
            )
        assert "ck_room_rent_nonneg" in str(exc.value)
        # 合法数据不受影响
        conn.execute(
            text("INSERT INTO room (courtyard_id, room_no, rent_price, status) VALUES (:c, 'CKOK', 100, 'vacant')"),
            {"c": base_data["courtyard_id"]},
        )
        conn.commit()


def test_invariants_detects_bill_due_tampering(client, admin, base_data):
    """绕过单点入口直连改 amount_due、不同步 detail → 检查1 必须报红。

    这是「bill_due 检查 SQL 化」（JSON 行项目求和从 Python 挪进数据库）的回归保护：
    改造不能丢检测力——detail 合计与 amount_due 不等必须照常抓出来。
    """
    from datetime import timedelta

    from conftest import TODAY, bills_of

    lease = client.post(
        "/api/v1/leases",
        headers=admin,
        json={
            "room_id": base_data["room2"], "tenant_id": base_data["tenant_id"],
            "start_date": (TODAY - timedelta(days=50)).isoformat(),
            "end_date": (TODAY + timedelta(days=300)).isoformat(),
            "rent_price": "1000", "deposit": "1000",
        },
    ).json()["data"]
    client.post("/api/v1/bills/generate", headers=admin, json={"period": TODAY.strftime("%Y-%m")})
    bill = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "rent")

    with engine.begin() as conn:
        conn.execute(text("UPDATE bill SET amount_due = amount_due + 1 WHERE id = :id"), {"id": bill["id"]})

    data = client.get("/api/v1/system/invariants", headers=admin).json()["data"]
    broken = {c["key"]: c for c in data["checks"] if not c["ok"]}
    assert "bill_due" in broken, "amount_due 与明细行项目之和不等必须被抓出来"
    assert broken["bill_due"]["violations"] >= 1
    assert broken["bill_due"]["samples"], "给出可读样本，人才知道去修哪张单"


def test_invariants_bill_due_no_false_positive_on_meta_only_detail(client, admin, base_data):
    """SQL 化的 detail 求和必须复刻 Charges.of 的兜底：detail 无金额键的历史形态
    （只有 meta）走 amount_due 单行兜底恒等，不报 bill_due 误报——同时这条路径
    也执行了 json_contains_path，函数编译错会在这里炸出来。
    """
    from datetime import timedelta

    from conftest import TODAY, bills_of

    lease = client.post(
        "/api/v1/leases",
        headers=admin,
        json={
            "room_id": base_data["room2"], "tenant_id": base_data["tenant_id"],
            "start_date": (TODAY - timedelta(days=50)).isoformat(),
            "end_date": (TODAY + timedelta(days=300)).isoformat(),
            "rent_price": "1000", "deposit": "1000",
        },
    ).json()["data"]
    client.post("/api/v1/bills/generate", headers=admin, json={"period": TODAY.strftime("%Y-%m")})
    bill = next(b for b in bills_of(client, admin, lease["id"]) if b["type"] == "rent")

    with engine.begin() as conn:
        conn.execute(
            text("UPDATE bill SET detail = :d WHERE id = :id"),
            {"d": '{"note": 1}', "id": bill["id"]},
        )

    data = client.get("/api/v1/system/invariants", headers=admin).json()["data"]
    broken = {c["key"] for c in data["checks"] if not c["ok"]}
    assert "bill_due" not in broken, "无金额键的 detail 走兜底，不该被报成应收≠明细"


def test_invariants_detects_meter_without_carrier(client, admin, base_data):
    """直连插抄表记录、当月没有承载账单 → 检查6 必须报红。

    这是「meter_without_bill 的 N+1 改 correlated EXISTS」的回归保护：
    改成单条 SQL 后检测力不能丢。
    """
    # 读数要有归属合同才进账单（meter_chain）；空置期读数（lease_id 为空）不算漏收
    lease_id, _bill_id = _lease_with_bill(client, admin, base_data)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO meter_reading (room_id, lease_id, meter_type, reading, unit_price, amount, "
                "reading_date, billing_month) VALUES (:rid, :lid, 'water', 100, 3.5, 35, '1999-05-01', '1999-05')"
            ),
            {"rid": base_data["room1"], "lid": lease_id},
        )

    data = client.get("/api/v1/system/invariants", headers=admin).json()["data"]
    broken = {c["key"]: c for c in data["checks"] if not c["ok"]}
    assert "meter_without_bill" in broken, "有抄表金额却无承载账单（漏收）必须被抓出来"
    assert broken["meter_without_bill"]["violations"] >= 1
    assert broken["meter_without_bill"]["samples"]
    sample = broken["meter_without_bill"]["samples"][0]
    assert "1999-05" in sample
    assert "35.00 元" in sample
    assert "院" in sample
    assert "账期" in sample


@pytest.mark.parametrize("status,missing", [
    ("unpaid", False),
    ("partial", False),
    ("paid", False),
    ("voided", True),
])
def test_meter_carrier_accepts_paid_but_excludes_voided(client, admin, base_data, status, missing):
    """存在性检查含已结清、排除已作废；写路径的未结清限制不能挪进自检。"""
    from datetime import timedelta
    from conftest import TODAY, CUR_MONTH_STR
    from app.core.database import SessionLocal
    from app.domain.charges import Charges
    from app.models.models import Lease
    from app.services.bill_service import create_bill

    response = client.post("/api/v1/leases", headers=admin, json={
        "room_id": base_data["room1"], "tenant_id": base_data["tenant_id"],
        "start_date": TODAY.replace(day=1).isoformat(),
        "end_date": (TODAY + timedelta(days=300)).isoformat(),
        "rent_price": "1000", "deposit": "0",
    })
    assert response.status_code == 200, response.text
    with SessionLocal() as db:
        lease = db.get(Lease, response.json()["data"]["id"])
        charges = Charges.single("rent", 1000)
        charges.set("water", 35)
        bill = create_bill(db, lease, "rent", CUR_MONTH_STR, charges, TODAY)
        bill_id, amount_due = bill.id, float(bill.amount_due)
        db.commit()
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO meter_reading (room_id, lease_id, meter_type, reading, unit_price, amount, reading_date, billing_month) "
            "VALUES (:rid, :lid, 'water', 100, 3.5, 35, :day, :period)"
        ), {"rid": base_data["room1"], "lid": response.json()["data"]["id"], "day": TODAY, "period": CUR_MONTH_STR})
    if status in ("partial", "paid"):
        paid = client.post(f"/api/v1/bills/{bill_id}/pay", headers=admin, json={
            "amount": 1 if status == "partial" else amount_due, "pay_method": "cash",
        })
        assert paid.status_code == 200, paid.text
    elif status == "voided":
        voided = client.post(f"/api/v1/bills/{bill_id}/void", headers=admin)
        assert voided.status_code == 200, voided.text

    broken = _broken(client, admin)
    assert ("meter_without_bill" in broken) is missing


def test_invariant_details_are_paginated_and_dashboard_samples_bounded(client, admin, base_data):
    from conftest import TODAY, CUR_MONTH_STR
    from app.core.database import SessionLocal
    from app.domain.charges import Charges
    from app.models.models import Lease
    from app.services.bill_service import create_bill

    lease_id, _ = _lease_with_bill(client, admin, base_data)
    with SessionLocal() as db:
        lease = db.get(Lease, lease_id)
        bills = [create_bill(db, lease, "other", CUR_MONTH_STR, Charges.single("other", 10), TODAY) for _ in range(6)]
        bill_ids = [bill.id for bill in bills]
        db.commit()
    with engine.begin() as conn:
        for bill_id in bill_ids:
            conn.execute(text("UPDATE bill SET amount_due=11 WHERE id=:id"), {"id": bill_id})

    dashboard = client.get("/api/v1/dashboard/stats", headers=admin).json()["data"]["integrity"]
    issue = next(c for c in dashboard["issues"] if c["key"] == "bill_due")
    assert issue["violations"] == 6
    assert len(issue["samples"]) == 3
    assert issue["has_more"] is True
    pages = []
    for page in (1, 2, 3):
        response = client.get("/api/v1/system/invariants", headers=admin, params={
            "check_key": "bill_due", "page": page, "page_size": 2,
        })
        assert response.status_code == 200, response.text
        data = response.json()["data"]
        assert data["page"] == page and data["page_size"] == 2
        assert len(data["checks"]) == 1
        check = data["checks"][0]
        assert check["violations"] == 6
        assert check["advice"] and check["title"]
        assert len(check["samples"]) == 2
        assert check["has_more"] is (page < 3)
        pages.extend(check["samples"])
    assert len(set(pages)) == 6


@pytest.mark.parametrize("params", [{"check_key": "unknown"}, {"page": 0}, {"page_size": 101}])
def test_invariant_detail_query_validation(client, admin, params):
    assert client.get("/api/v1/system/invariants", headers=admin, params=params).status_code == 422


def test_invariant_details_still_require_admin(client, admin):
    from conftest import STAFF_PASSWORD
    created = client.post("/api/v1/users", headers=admin, json={
        "username": "invariant_staff", "real_name": "测试房管员", "password": STAFF_PASSWORD, "role": "staff",
    })
    assert created.status_code == 200, created.text
    login = client.post("/api/v1/auth/login", json={"username": "invariant_staff", "password": STAFF_PASSWORD})
    headers = {"Authorization": f"Bearer {login.json()['data']['access_token']}"}
    changed = client.put("/api/v1/auth/password", headers=headers, json={
        "old_password": STAFF_PASSWORD, "new_password": "Invariant#Staff2026",
    })
    assert changed.status_code == 200, changed.text
    headers = {"Authorization": f"Bearer {changed.json()['data']['access_token']}"}
    response = client.get("/api/v1/system/invariants", headers=headers, params={"check_key": "room_status"})
    assert response.status_code == 403
    assert response.json()["error"] == "admin_required"
