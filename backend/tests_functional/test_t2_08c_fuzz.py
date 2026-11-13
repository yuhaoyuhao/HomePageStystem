"""T2-08c：随机操作序列（状态机模糊测试）。

每个种子造几份合同，随机做 20 步：出账 / 收款（含非法金额）/ 作废 / 改额（含部分收款后改额，D2）/ 手工单 / 退租预览（不得有副作用）/
退租（含赔偿、终读、补办退租 D6）/ 退款 / 管理员改押金退还单（D4 改低 / 改高）/ 续约 / 取消；
每一步之后：没有 500、自检全绿、涉及的合同里每张账单 状态⇔金额 对得上、应收=行项目之和、已收=流水之和、台账 在手 = 收取 − 已退 − 抵扣。
2026-10 第二轮：只签月付、不带固定费（D1/D8）；去掉「退租日不得早于已录水电账期」的限制——补办退租现在会清理之后账期的
水费与读数归属（D6），自检必须保持全绿；新增 预览 / 改退还单 两种操作。
失败时断言信息里带种子与操作序列，可直接重放：pytest -k "fuzz and seed7"。
占用：自建房间 T2F-*。
"""
import random
from datetime import date, timedelta
from decimal import Decimal as D

import pytest

from conftest import TODAY
from t2_util import Api, api, assert_invariants_green, conservation_basic, d2, flows, new_lease, new_room, new_tenant, one_bill  # noqa: F401

P = "T2F"
PERIODS = ["2026-07", "2026-08", "2026-09"]
import os
SEEDS = list(range(int(os.environ.get("T2_FUZZ_N", "48"))))  # 默认 48 个种子；加大：T2_FUZZ_N=200


def check_lease(api: Api, lid: int, trail):
    lease = api.lease(lid)
    terminated = lease["status"] == "terminated"
    for b in api.bills(lid):
        due, recv = d2(b["amount_due"]), d2(b["amount_received"])
        fl = flows(api, b["id"])
        i = sum((d2(f["amount"]) for f in fl if f["direction"] == "in"), D("0"))
        o = sum((d2(f["amount"]) for f in fl if f["direction"] == "out"), D("0"))
        ctx = f"{trail[-3:]} bill {b['bill_no']} {b['type']} {b['period']} due={due} recv={recv} st={b['status']}"
        assert recv == (o if b["is_refund"] else i - o), f"已收≠流水 {ctx} in={i} out={o}"
        assert sum((d2(l['amount']) for l in b["charge_lines"]), D("0")) == due, f"应收≠行项目和 {ctx}"
        if b["status"] == "voided":
            assert recv == 0, ctx
            continue
        if b["status"] == "unpaid":
            assert recv == 0, ctx
        elif b["status"] == "partial":
            assert 0 < recv < due, ctx
        elif b["status"] == "paid":
            assert recv >= due, ctx
        if not terminated:
            assert recv <= due, f"未退租合同已收>应收 {ctx}"


def run_seed(api: Api, seed: int):
    rnd = random.Random(seed)
    trail: list[str] = []
    leases = []

    def mk_lease():
        cycle = "monthly"
        start = rnd.choice([date(2026, 6, 1), date(2026, 7, 10), date(2026, 8, 1), date(2026, 8, 20), date(2026, 9, 1), date(2026, 9, 12)])
        rent = rnd.choice(["1000", "1234.56", "999.99", "1500"])
        dep = rnd.choice(["0", "500", "1000", "2000"])
        ed = rnd.choice(["0", "300", "120.50"])
        L = new_lease(api, rent=rent, start=start, end=date(2027, 12, 31), deposit=dep, electric_deposit=ed, cycle=cycle, prefix=P)
        trail.append(f"签约 L{L['id']} {cycle} 起{start} 租{rent} 押{dep}+{ed}")
        leases.append(L["id"])
        for b in api.bills(L["id"]):
            if b["type"] == "deposit" and rnd.random() < 0.7:
                amt = d2(b["amount_due"]) if rnd.random() < 0.6 else (d2(b["amount_due"]) / 2).quantize(D("0.01"))
                if amt > 0:
                    api.pay(b["id"], str(amt))
                    trail.append(f"收押金 {b['bill_no']} {amt}")

    for _ in range(rnd.choice([1, 2])):
        mk_lease()

    ops = ["gen", "pay", "pay", "pay", "void", "edit", "manual", "checkout", "refund", "renew", "cancel", "badpay", "reading", "reading", "water",
           "preview", "adjust_refund", "adjust_refund"]
    room_state: dict[int, tuple] = {}  # room_id → (最近读数, 最近读数日期)
    recorded_from: dict[int, date] = {}  # lease_id → 已录水费/读数的最晚账期首日（退租日不得早于它：补办退租会让之后账期的水电记录没有承载单，是另一回事）
    for step in range(20):
        op = rnd.choice(ops)
        lid = rnd.choice(leases)
        touched = {lid}
        try:
            if op == "gen":
                p = rnd.choice(PERIODS)
                r = api.post("/bills/generate", {"period": p})
                trail.append(f"出账 {p} -> {r.status_code}")
                assert r.status_code == 200, f"出账异常 {r.status_code} {r.text[:200]}"
            elif op in ("pay", "badpay"):
                bs = [b for b in api.bills(lid) if b["status"] in ("unpaid", "partial", "voided", "paid")]
                if not bs:
                    continue
                b = rnd.choice(bs)
                rem = d2(b["amount_due"]) - d2(b["amount_received"])
                if op == "badpay":
                    amt = rnd.choice(["0", "-1", "0.004", "abc", str(rem + D("0.01")), "1e10"])
                else:
                    amt = str(max(q_(rem * D(str(rnd.choice([0.3, 0.5, 1, 1])))), D("0.01"))) if rem > 0 else "1.00"
                if b["type"] == "deposit_refund":
                    r = api.refund(b["id"], amt)
                else:
                    r = api.pay(b["id"], amt, rnd.choice(["cash", "wechat", "bank"]), idempotency_key=f"T2F-{seed}-{step}-{rnd.random()}")
                trail.append(f"{op} {b['bill_no']} {b['type']} {amt} -> {r.status_code}")
                assert r.status_code in (200, 400, 409, 422), f"{op} 异常状态 {r.status_code} {r.text[:200]}"
            elif op == "void":
                bs = [b for b in api.bills(lid) if b["status"] in ("unpaid", "partial")]
                if bs:
                    b = rnd.choice(bs)
                    r = api.post(f"/bills/{b['id']}/void")
                    trail.append(f"作废 {b['bill_no']} {b['type']} -> {r.status_code}")
                    assert r.status_code in (200, 400)
            elif op == "edit":
                bs = [b for b in api.bills(lid) if b["status"] in ("unpaid", "partial") and not b["is_refund"]]
                if bs:
                    b = rnd.choice(bs)
                    amt = str(q_(d2(b["amount_due"]) * D(str(rnd.choice([0.5, 0.9, 1.1, 2])))))
                    r = api.put(f"/bills/{b['id']}", {"amount_due": amt})
                    trail.append(f"改额 {b['bill_no']} {b['type']} {b['amount_due']}→{amt} -> {r.status_code}")
                    assert r.status_code in (200, 400, 403, 422), r.text[:200]
            elif op == "manual":
                t = rnd.choice(["other", "compensation", "gas", "network"])
                due = TODAY - timedelta(days=rnd.choice([0, 5, 40]))
                r = api.post("/bills", {"lease_id": lid, "type": t, "amount_due": str(rnd.choice(["10.00", "123.45", "500"])),
                                        "due_date": str(due), "period": due.strftime("%Y-%m")})
                trail.append(f"手工单 {t} -> {r.status_code}")
                assert r.status_code in (200, 400, 422), r.text[:200]
            elif op == "checkout":
                l = api.lease(lid)
                lo = date.fromisoformat(l["start_date"])  # D6：补办退租会清理之后账期的水费/读数，不再限制退租日
                days = (TODAY - lo).days
                if days < 0:
                    continue
                d = lo + timedelta(days=rnd.randint(0, days))
                body = {"checkout_date": str(d)}
                if rnd.random() < 0.3:
                    body["compensation"] = str(rnd.choice(["100", "777.77", "3000"]))
                if rnd.random() < 0.2:
                    body["water_adults"] = rnd.choice([1, 2])
                r = api.post(f"/leases/{lid}/checkout", body)
                trail.append(f"退租 {d} {body} -> {r.status_code}")
                assert r.status_code in (200, 400), f"退租异常 {r.status_code} {r.text[:300]}"
            elif op == "refund":
                bs = [b for b in api.bills(lid) if b["type"] == "deposit_refund" and b["status"] in ("unpaid", "partial")]
                if bs:
                    b = bs[0]
                    rem = d2(b["amount_due"]) - d2(b["amount_received"])
                    amt = str(q_(rem * D(str(rnd.choice([0.3, 0.5, 1])))))
                    r = api.refund(b["id"], amt if D(amt) > 0 else None)
                    trail.append(f"退款 {b['bill_no']} {amt} -> {r.status_code}")
                    assert r.status_code in (200, 400)
            elif op == "renew":
                r = api.post(f"/leases/{lid}/renew", {"end_date": "2029-12-31", **({"deposit": str(rnd.choice([500, 2000, 3000]))} if rnd.random() < 0.5 else {})})
                trail.append(f"续约 L{lid} -> {r.status_code}")
                assert r.status_code in (200, 400, 422), r.text[:300]
                if r.status_code == 200:
                    leases.append(r.json()["data"]["id"])
                    touched.add(r.json()["data"]["id"])
            elif op == "reading":
                l = api.lease(lid)
                if l["status"] == "terminated" or l["status"] == "pending":
                    continue
                last_v, last_d = room_state.get(l["room_id"], (D("1000"), date.fromisoformat(l["start_date"]) - timedelta(days=1)))
                nd = last_d + timedelta(days=rnd.randint(1, 20))
                if nd > TODAY:
                    continue
                nv = last_v + D(str(rnd.choice([0, 10, 33.5, 120])))
                r = api.post("/meter-readings", {"room_id": l["room_id"], "meter_type": "electric", "reading": str(nv),
                                                 "reading_date": str(nd), "billing_month": nd.strftime("%Y-%m")})
                trail.append(f"抄表 R{l['room_id']} {nd} {nv} -> {r.status_code}")
                assert r.status_code in (200, 400), f"抄表异常 {r.status_code} {r.text[:300]}"
                if r.status_code == 200:
                    room_state[l["room_id"]] = (nv, nd)
                    recorded_from[lid] = max(recorded_from.get(lid, date.min), nd.replace(day=1))
            elif op == "water":
                p = rnd.choice(PERIODS)
                body = {"period": p, "items": [{"lease_id": lid, **rnd.choice([{"adults": 2, "children": 1}, {"amount": "7.50"}, {"adults": 1}])}]}
                r = api.post("/water-charges/batch", body)
                trail.append(f"水费 {p} L{lid} -> {r.status_code}")
                if r.status_code == 200:
                    recorded_from[lid] = max(recorded_from.get(lid, date.min), date.fromisoformat(p + "-01"))
                assert r.status_code in (200, 400), f"水费异常 {r.status_code} {r.text[:300]}"
            elif op == "preview":
                l = api.lease(lid)
                d = max(date.fromisoformat(l["start_date"]), TODAY - timedelta(days=rnd.randint(0, 40)))
                body = {"checkout_date": str(d), **({"compensation": "88.88"} if rnd.random() < 0.3 else {})}
                before = [(b["id"], b["status"], b["amount_due"], b["amount_received"]) for b in api.bills(lid)]
                led0 = api.ledger()
                lease_before = {key: l[key] for key in ("status", "checkout_date", "start_date", "end_date")}
                room_before = api.data(api.get(f"/rooms/{l['room_id']}/detail"))["room"]["status"]
                r = api.post(f"/leases/{lid}/checkout", body, dry_run="true")
                trail.append(f"预览 {body} -> {r.status_code}")
                assert r.status_code in (200, 400), f"预览异常 {r.status_code} {r.text[:300]}"
                after = [(b["id"], b["status"], b["amount_due"], b["amount_received"]) for b in api.bills(lid)]
                assert before == after and led0 == api.ledger(), f"预览有副作用 {trail}"
                lease_after = api.lease(lid)
                room_after = api.data(api.get(f"/rooms/{l['room_id']}/detail"))["room"]["status"]
                assert {key: lease_after[key] for key in lease_before} == lease_before, f"预览改变合同 {trail}"
                assert room_after == room_before, f"预览改变房态 {trail}"
            elif op == "adjust_refund":
                bs = [b for b in api.bills(lid) if b["type"] == "deposit_refund" and b["status"] in ("unpaid", "partial")]
                if bs:
                    b = bs[0]
                    ceiling = d2((b["detail"] or {}).get("deposit_refund") or b["amount_due"])
                    recv = d2(b["amount_received"])
                    target = rnd.choice([
                        max(recv, q_(d2(b["amount_due"]) * D("0.6"))), recv, ceiling, ceiling + D("0.01"),
                        recv - D("0.01"), q_((recv + ceiling) / 2),
                    ])
                    r = api.put(f"/bills/{b['id']}", {"amount_due": str(target)})
                    trail.append(f"改退还单 {b['bill_no']} {b['amount_due']}→{target}（已退 {recv}，上限 {ceiling}）-> {r.status_code}")
                    assert r.status_code in (200, 400, 422), f"改退还单异常 {r.status_code} {r.text[:300]}"
                    # 改到 0 = 全部扣下，合法（决定 B，G3）
                    if target > ceiling or target < recv or target < 0:
                        assert r.status_code in (400, 422), f"越界改额没被拒：{trail[-1]} {r.text[:200]}"
            elif op == "cancel":
                r = api.post(f"/leases/{lid}/cancel")
                trail.append(f"取消 L{lid} -> {r.status_code}")
                assert r.status_code in (200, 400)
        except AssertionError:
            raise
        inv = api.invariants()
        # 录了水费/抄表但还没出账 = 自检第 6 项（meter_without_bill）按设计会报漏收（黑盒 UTILITY-028），出账后转绿；这里单独对待
        bad = [(c["key"], c["violations"], c["samples"][:2]) for c in inv["checks"] if not c["ok"] and c["key"] != "meter_without_bill"]
        assert not bad, f"seed {seed} 第 {step} 步（{trail[-1] if trail else ''}）后自检违规 {bad}\n轨迹：{trail}"
        led = api.ledger()
        assert d2(led["holding"]) == d2(led["collected"]) - d2(led["refunded"]) - d2(led["applied"]), f"台账关系 {led} {trail}"
        for t_id in touched:
            try:
                check_lease(api, t_id, trail)
            except AssertionError as e:
                raise AssertionError(f"seed {seed} 第 {step} 步后账单一致性失败：{e}\n轨迹：{trail}")
    # 收尾：把各账期出齐，之后全部 7 项自检必须全绿（没出账的水费/读数此时都该有承载账单了）
    for p in ["2026-06"] + PERIODS:
        api.generate(p)
    assert_invariants_green(api, f"seed {seed} 出账后；轨迹：{trail}")
    conservation_basic(api, leases)


def q_(x):
    return D(x).quantize(D("0.01"))


@pytest.mark.parametrize("seed", SEEDS, ids=[f"seed{s}" for s in SEEDS])
def test_fuzz_random_operation_sequences(api, seed):
    run_seed(api, seed)
