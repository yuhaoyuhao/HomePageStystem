"""T1-10：随机操作序列（差分测试）——单份月付合同、一个账期上，随机混合
「录/改电费读数、录/改/删水费、出账、手工改额（减免/调增）、收款、作废」，每一步都和一个**独立的小模型**对账。

占用数据：自建房间 `T1-xxxx`，每个序列一份合同（`env.next_year()` 分配的未来年份、1 月账期）；不碰 SC 场景。

模型（只由文档规则推出，不 import 被测代码）：
- 应收 = 租金 1000 + 电费(用量 × 1.50，HALF_UP，基准 1000 起算) + 水费(记录金额) + 调整（discount 负 / surcharge 正，互斥）；
- 出账：没有（未作废的）账单才建，金额按当前读数与水费；已有则不动；
- 读数/水费录入、修改、删除：承载账单已结清 → 锁定（拒绝）；新应收低于已收 → 拒绝；否则同步到账单（调整保留）；
- 删除水费：承载账单已有收款（部分或结清）→ 拒绝；
- 手工改额（D2）：目标金额（按分）与现值相同 → 视为没改、照收；已结清 → 拒绝；低于已收 → 拒绝（bill_amount_below_received）；
  否则调整行 = 目标 − 其余行之和，已收 ≥ 新应收即结清；
- 收款：不超过剩余应缴；结清 → paid；作废：只有已收为 0 的账单；作废后重新出账会按当前读数/水费重建（调整不保留）。
任何一步系统与模型不一致都会报出这一步的完整上下文（种子 + 操作序列）。

第二轮变化：只有月付（D1）、没有固定费用（D8）——去掉网费 20 与 30 个非月付水电杂费单序列，月付序列从 30 个加到 60 个；
改额从「已收 > 0 一律拒绝」改成 D2 规则，调高的模型行从正 discount 改成 surcharge（U-05）。
"""
import random
from collections import Counter
from datetime import date
from decimal import Decimal
from fractions import Fraction

import pytest

from t1_helpers import (
    D, assert_invariants_green, env, lines_of, money, per, round_half_up, settle_pending_bills,
)

pytestmark = pytest.mark.usefixtures("settle_pending_bills")

SEEDS = list(range(100, 160))
STATS: Counter = Counter()   # (操作, 是否被接受) 出现次数：序列跑完后核对「接受与拒绝两个分支都真的走到过」
STEPS = 36
BASE = D("1000")
PRICE = Fraction(3, 2)


class Model:
    def __init__(self):
        self.reading = None            # 1 月读数（None = 还没录）
        self.water = None              # 水费记录金额（None = 没有记录）
        self.bill = None               # None | {"status","received","adj"}（作废的记为 status=voided）

    # ---- 派生 ----
    def electric(self, v=None):
        v = self.reading if v is None else v
        if v is None:
            return D("0")
        return round_half_up(Fraction(D(v) - BASE) * PRICE)

    def base_total(self, reading=None, water="keep"):
        w = self.water if water == "keep" else water
        e = self.electric(reading) if reading is not None else self.electric()
        return D("1000") + e + (w if (w is not None and w > 0) else D("0"))

    def live(self):
        return self.bill is not None and self.bill["status"] != "voided"

    def total(self, reading=None, water="keep"):
        return self.base_total(reading, water) + (self.bill["adj"] if self.live() else D("0"))

    def apply_status(self):
        b = self.bill
        t = self.total()
        if b["received"] > 0:
            b["status"] = "paid" if b["received"] >= t else "partial"


def _lines(m: Model):
    d = {"rent": D("1000")}
    e = m.electric()
    if e > 0:
        d["electric"] = e
    if m.water is not None and m.water > 0:
        d["water"] = m.water
    if m.bill["adj"] < 0:
        d["discount"] = m.bill["adj"]
    elif m.bill["adj"] > 0:
        d["surcharge"] = m.bill["adj"]
    return {k: money(v) for k, v in d.items()}


def run_sequence(env, seed):
    rnd = random.Random(seed)
    y = env.next_year()
    room = env.room(rent="1000", electric_price="1.50")
    lease = env.lease(date(y, 1, 1), date(y, 12, 31), "1000", room=room)
    carrier = "rent"
    env.reading(room["id"], "1000", f"{y - 1}-12-31", period=f"{y - 1}-12")   # 空置期基准读数（不计费）
    m = Model()
    period = per(y, 1)
    log = []

    def ctx():
        return f"seed={seed} 序列={log}"

    def reading_row():
        rows = [r for r in env.readings(room["id"]) if r["billing_month"] == period]
        return rows[0] if rows else None

    for step in range(STEPS):
        ops = ["generate", "reading", "reading", "water", "water", "del_water", "adjust", "pay", "pay", "void", "reading_low",
               "reading_shrink"]
        op = rnd.choice(ops)
        if op == "generate":
            log.append("generate")
            r = env.generate(period)
            assert r.status == 200, ctx() + repr(r)
            if not m.live():
                m.bill = {"status": "unpaid", "received": D("0"), "adj": D("0")}
        elif op in ("reading", "reading_low", "reading_shrink"):
            if op == "reading_low":
                v = D("1000") - D(rnd.choice(["0.01", "1", "50"]))
            elif op == "reading_shrink":   # 读数改回基准（电费 0）：部分收款的单上最容易把应收压到已收以下
                v = D("1000") + D(rnd.choice(["0", "0.25", "1"]))
            else:
                v = D("1000") + D(rnd.randint(0, 400)) / 4
                if m.reading is not None and rnd.random() < 0.5:
                    v = max(v, D(m.reading))
            log.append(f"reading={v}")
            rd = reading_row()
            r = (env.put(f"/meter-readings/{rd['id']}", json={"reading": str(v)}) if rd
                 else env.reading(room["id"], str(v), f"{y}-01-28", period=period))
            # 模型：拒绝条件
            accept = True
            if v < BASE:
                accept = False
            elif m.live() and m.bill["status"] == "paid":
                accept = False
            elif m.live() and m.total(reading=v) < m.bill["received"]:
                accept = False
            assert (r.status == 200) == accept, f"{ctx()} 读数 {v}: 系统 {r.status}/{r.error}，模型期望{'接受' if accept else '拒绝'}"
            STATS[("reading", accept, "paid" if (m.live() and m.bill["status"] == "paid") else ("low" if v < BASE else (m.bill["status"] if m.live() else "nobill")))] += 1
            if accept:
                m.reading = v
                if m.live():
                    m.apply_status()
        elif op == "water":
            if rnd.random() < 0.5:
                a, c = rnd.randint(1, 5), rnd.randint(0, 3)
                kw, amt = {"adults": a, "children": c}, D(a * 15 + c * 5)
            else:
                x = rnd.choice(["0", "0.01", "7.5", "33.33", "100"])
                kw, amt = {"amount": x}, D(x)
            log.append(f"water={kw}")
            r = env.water(lease["id"], period, **kw)
            assert r.status == 200, ctx() + repr(r)
            saved = bool(r.data["saved"])
            accept = True
            if m.live() and m.bill["status"] == "paid" and (m.water is not None or amt > 0 or "adults" in kw):
                accept = False
            elif m.live() and m.total(water=amt) < m.bill["received"]:
                accept = False
            assert saved == accept, f"{ctx()} 水费 {kw}: 系统 saved={saved} errors={r.data['errors']}，模型期望{'接受' if accept else '拒绝'}"
            STATS[("water", accept, m.bill["status"] if m.live() else "nobill")] += 1
            if accept:
                m.water = amt
                if m.live():
                    m.apply_status()
        elif op == "del_water":
            rec = env.water_rec(lease["id"], period)
            if rec is None:
                assert m.water is None, ctx()
                continue
            log.append("del_water")
            r = env.delete(f"/water-charges/{rec['id']}")
            accept = True
            if m.live() and m.bill["received"] > 0:
                accept = False
            elif m.live() and m.total(water=None) < m.bill["received"]:
                accept = False
            assert (r.status == 200) == accept, f"{ctx()} 删水费: 系统 {r.status}/{r.error}，模型期望{'接受' if accept else '拒绝'}"
            STATS[("del_water", accept, m.bill["status"] if m.live() else "nobill")] += 1
            if accept:
                m.water = None
                if m.live():
                    m.apply_status()
        elif op == "adjust":
            if not m.live():
                continue
            cur = m.total()
            rec = m.bill["received"]
            choices = [D("0.01"), D("50"), D("999.99"), D("1500"), cur, cur + 10, cur - D("0.01")]
            if rec > 0:
                choices += [rec, rec, rec - D("0.01"), rec + D("0.01")]
            target = rnd.choice(choices)
            if target <= 0:
                continue
            bill = env.bill_of(lease["id"], carrier, period)
            log.append(f"adjust={target}")
            r = env.update_bill(bill["id"], amount_due=str(target))
            if target == cur:
                accept, branch = True, "same"
            elif m.bill["status"] == "paid":
                accept, branch = False, "paid"
            elif target < rec:
                accept, branch = False, "below_received"
            else:
                accept, branch = True, m.bill["status"]
            assert (r.status == 200) == accept, f"{ctx()} 改额 {target}（现值 {cur}、已收 {rec}）: 系统 {r.status}/{r.error}，模型期望{'接受' if accept else '拒绝'}"
            if not accept:
                want = "bill_only_unpaid_editable" if branch == "paid" else "bill_amount_below_received"
                assert r.error == want, f"{ctx()} 改额拒绝的错误码 {r.error} ≠ {want}"
            STATS[("adjust", accept, branch)] += 1
            if accept and target != cur:
                m.bill["adj"] = target - m.base_total()
                m.apply_status()
        elif op == "pay":
            if not m.live():
                continue
            bill = env.bill_of(lease["id"], carrier, period)
            remaining = m.total() - m.bill["received"]
            if remaining <= 0:
                continue
            amt = rnd.choice([D("0.01"), (remaining / 2).quantize(D("0.01")), remaining, remaining + D("0.01")])
            if amt <= 0:
                continue
            log.append(f"pay={amt}")
            r = env.pay(bill["id"], str(amt))
            accept = amt <= remaining
            assert (r.status == 200) == accept, f"{ctx()} 收款 {amt}（剩余 {remaining}）: 系统 {r.status}/{r.error}"
            STATS[("pay", accept, "-")] += 1
            if accept:
                m.bill["received"] += amt
                m.apply_status()
        elif op == "void":
            if not m.live():
                continue
            bill = env.bill_of(lease["id"], carrier, period)
            log.append("void")
            r = env.post(f"/bills/{bill['id']}/void")
            accept = m.bill["received"] == 0
            assert (r.status == 200) == accept, f"{ctx()} 作废: 系统 {r.status}/{r.error}，模型期望{'接受' if accept else '拒绝'}"
            STATS[("void", accept, m.bill["status"])] += 1
            if accept:
                m.bill["status"] = "voided"

        # ---- 每步之后：系统状态 == 模型状态 ----
        live_bills = [x for x in env.bills(lease["id"]) if x["type"] == carrier]
        if m.live():
            assert len(live_bills) == 1, f"{ctx()} 未作废账单 {len(live_bills)} 张"
            b = live_bills[0]
            assert money(b["amount_due"]) == money(m.total()), f"{ctx()} 应收 {b['amount_due']} ≠ 模型 {m.total()} lines={lines_of(b)}"
            assert lines_of(b) == _lines(m), f"{ctx()} 行项目 {lines_of(b)} ≠ 模型 {_lines(m)}"
            assert money(b["amount_received"]) == money(m.bill["received"]), ctx()
            assert b["status"] == m.bill["status"], f"{ctx()} 状态 {b['status']} ≠ 模型 {m.bill['status']}"
        else:
            assert live_bills == [], f"{ctx()} 模型认为没有有效账单，系统有 {[(x['status'], x['amount_due']) for x in live_bills]}"
        rd = reading_row()
        if m.reading is None:
            assert rd is None, ctx()
        else:
            assert rd is not None and money(rd["reading"]) == money(m.reading) and money(rd["amount"]) == money(m.electric()), (
                f"{ctx()} 读数记录 {rd} ≠ 模型 {m.reading}/{m.electric()}")
        wr = env.water_rec(lease["id"], period)
        if m.water is None:
            assert wr is None, ctx()
        else:
            assert wr is not None and money(wr["amount"]) == money(m.water), f"{ctx()} 水费记录 {wr} ≠ 模型 {m.water}"
    # 收尾：保证有读数/水费就有承载账单，再查自检
    env.generate(period)
    return log


@pytest.mark.parametrize("seed", SEEDS)
def test_random_operation_sequence_matches_model(env, seed):
    log = run_sequence(env, seed)
    assert len(log) > 5
    assert_invariants_green(env, f"随机序列 seed={seed}")


def test_sequences_exercised_both_accept_and_reject_branches():
    """所有序列跑完后：各操作的「接受」「拒绝」分支、结清锁定、部分收款低于已收等关键状态都至少走到过一次。"""
    seen = {(op, acc) for (op, acc, _x) in STATS}
    for op in ("reading", "water", "del_water", "adjust", "pay", "void"):
        assert (op, True) in seen and (op, False) in seen, f"{op} 的分支没覆盖全：{sorted(STATS)}"
    assert ("reading", False, "paid") in STATS and ("water", False, "paid") in STATS, sorted(STATS)
    # 部分收款的承载单上，改小读数/水费使应收低于已收 → 拒绝（不吞多缴）：至少走到一次
    assert ("water", False, "partial") in STATS or ("reading", False, "partial") in STATS, sorted(STATS)
    # D2 的四个分支：部分收款后改额被接受、改到低于已收被拒、已结清改额被拒、原值保存照收
    for key in (("adjust", True, "partial"), ("adjust", False, "below_received"), ("adjust", False, "paid"), ("adjust", True, "same")):
        assert key in STATS, (key, sorted(STATS))
