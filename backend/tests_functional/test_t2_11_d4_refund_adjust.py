"""T2-11：D4 管理员改押金退还单金额——改低 → 「退租后追加扣款」单并押金（先）/ 多缴（后）抵扣、计收入；
改高 → 后进先出撤销追加扣款、不超过结算应退额；已部分退款后改低不得低于已退。

规则出处：CONTEXT.md「退租后追加扣款」、ADR-0005 补充（D4）、ADR-0007 补充（D4）、清单 SC-14 / SC-15。
独立模型（不 import app.*）：
  退还单：结算应退 C（deposit_refund 行，改高上限）、当前应退 R、多缴 over（detail.overpaid）、已退 F；
  改低到 T（F ≤ T < R，T > 0）：x = R − T；押金部分 = R − over；从押金 a = min(x, 押金部分)，从多缴 b = x − a；
      over −= b；R = T；开扣款单 x（赔偿类，账期当月 2026-09，应缴日今天 9/29，detail.refund_bill_id = 退还单），
      流水：押金抵扣 a（计收入「其他」、台账 applied +a、在手 −a）+ 多缴扣下 b（ovp-deduct，决定 C 起同样计改单当天「其他」，
      退租账期的多缴冲回不变）；T 可以是 0（全部扣下，决定 B）；押金退还单不能作废；
  改高到 T（R < T ≤ C）：从最新的扣款单开始逐张撤销（作废 + 负数流水冲回；R += x，over += b），直到 R ≥ T；R > T 时按差额再开一张；
  T > C → 400 refund_raise_exceeds_settlement；T < F → 400 bill_amount_below_received；退还单已结清（F = R）→ 再改额 400，
  例外是改高且挂着未作废的扣款单（撤销扣款、退还单回到部分已退，G3）；
  守恒：租客实付现金 P − 应退 R == 公平租金 + Σ 未作废扣款单金额。
每一步之后：退还单 / 扣款单 / 流水 / 台账 / 收入报表（到账月与账期口径）/ 自检 全部与模型比对。
占用：自建房间 T2D-*。
"""
import random
from datetime import date
from decimal import Decimal as D

import pytest

from t2_util import (  # noqa: F401
    Api, api, sapi, assert_invariants_green, bills_of, d2, flows, new_lease, one_bill, q, real_cash, ukey,
)

P = "T2D"
CENT = D("0.01")


def inc(api, month="2026-09"):
    rows = api.data(api.get("/reports/income", months=12))["rows"]
    row = [r for r in rows if r["month"] == month][0]
    return {k: d2(v) for k, v in row.items() if k != "month"}


class Model:
    def __init__(self, C, over, fair):
        self.C, self.R, self.over, self.F = C, C, over, D("0")
        self.over0 = over
        self.fair = fair
        self.stack: list[tuple[D, D, D]] = []   # 未作废扣款 (金额, 押金部分, 多缴部分)，新的在后
        self.undone = 0

    def lower(self, T):
        x = self.R - T
        a = min(x, self.R - self.over)
        b = x - a
        self.over -= b
        self.R = T
        self.stack.append((x, a, b))

    def raise_to(self, T):
        while self.R < T and self.stack:
            x, a, b = self.stack.pop()
            self.R += x
            self.over += b
            self.undone += 1
        if self.R > T:
            self.lower(T)

    def expect(self, T):
        """改到 T 时应得的 (状态码, 错误码)。"""
        if T < 0:
            return 422, None
        # 已结清（F = R）后只剩一条路：改高、且挂着追加扣款可撤销（G3，T2u 待确认 3）
        if self.F >= self.R and T != self.R and not (T > self.R and self.stack):
            return 400, "bill_only_unpaid_editable"
        if T == self.R:
            return 200, None
        if T > self.C:
            return 400, "refund_raise_exceeds_settlement"
        if T < self.F:
            return 400, "bill_amount_below_received"
        return 200, None

    @property
    def applied(self):
        return sum((a for _, a, _ in self.stack), D("0"))

    @property
    def deducted(self):
        return sum((x for x, _, _ in self.stack), D("0"))


def setup_case(api, deposit="1000", sep_paid=True):
    """9/1 起租、月租 1000、押金 deposit 已收；9 月租金 已收整月 / 未收；9/10 退租：
    折算 1000×10÷30 = 333.33；已收整月 → 多缴 666.67，应退 C = 押金 + 666.67；未收 → 应退 C = 押金 − 333.33，多缴 0。"""
    L = new_lease(api, rent="1000", start=date(2026, 9, 1), end=date(2027, 8, 31), deposit=deposit, electric_deposit="0", prefix=P)
    api.pay_ok(one_bill(api, L["id"], "deposit")["id"], deposit)
    api.generate("2026-09")
    if sep_paid:
        api.pay_ok(one_bill(api, L["id"], "rent", "2026-09")["id"], "1000.00")
    res = api.checkout_ok(L["id"], date(2026, 9, 10))
    over = D("666.67") if sep_paid else D("0")
    C = D(deposit) + over - (D("0") if sep_paid else D("333.33"))
    assert d2(res["refund"]) == C and d2(res["overpaid"]) == over, res
    ref = one_bill(api, L["id"], "deposit_refund")
    base = (api.ledger(), inc(api))  # 基线取在退租之后：下面的增量全部来自改退还单 / 退款
    return L, ref, Model(C, over, D("333.33")), base


def verify(api, L, ref, m: Model, base, ctx=""):
    led0, inc0 = base
    bad = []
    rb = api.bill(ref["id"])
    lines = {l["code"]: d2(l["amount"]) for l in rb["charge_lines"]}
    if (d2(rb["amount_due"]), d2((rb["detail"] or {}).get("overpaid") or 0), d2(rb["amount_received"])) != (m.R, m.over, m.F):
        bad.append(f"退还单 应退/多缴/已退 = {rb['amount_due']}/{(rb['detail'] or {}).get('overpaid')}/{rb['amount_received']}"
                   f" ≠ 模型 {m.R}/{m.over}/{m.F}")
    if lines.get("deposit_refund") != m.C or sum(lines.values(), D("0")) != m.R:
        bad.append(f"退还单行项目 {lines}：deposit_refund 应恒为结算应退 {m.C}、合计 = {m.R}")
    want_status = "paid" if m.F >= m.R else ("partial" if m.F > 0 else "unpaid")
    if rb["status"] != want_status:
        bad.append(f"退还单状态 {rb['status']} ≠ {want_status}")
    deds = [b for b in api.bills(L["id"]) if b["type"] == "compensation"]
    live = sorted([b for b in deds if b["status"] != "voided"], key=lambda b: b["id"])
    voided = [b for b in deds if b["status"] == "voided"]
    if [d2(b["amount_due"]) for b in live] != [x for x, _, _ in m.stack]:
        bad.append(f"未作废扣款单 {[b['amount_due'] for b in live]} ≠ 模型 {[x for x, _, _ in m.stack]}")
    if len(voided) != m.undone:
        bad.append(f"作废扣款单 {len(voided)} 张 ≠ 撤销次数 {m.undone}")
    for b, (x, a, bb) in zip(live, m.stack):
        fl = flows(api, b["id"])
        got = sorted((d2(f["amount"]), "多缴" in (f["remark"] or "")) for f in fl)
        want = sorted([(a, False)] * (a > 0) + [(bb, True)] * (bb > 0))
        if got != want or b["status"] != "paid" or any(f["pay_method"] != "deposit" for f in fl):
            bad.append(f"扣款单 {b['bill_no']} 流水 {got} ≠ {want}（status {b['status']}）")
        if (b["period"], b["due_date"], int((b["detail"] or {}).get("refund_bill_id") or 0)) != ("2026-09", "2026-09-29", ref["id"]):
            bad.append(f"扣款单 {b['bill_no']} 账期/应缴日/指向 {b['period']} {b['due_date']} {b['detail']}")
        if "退租后追加扣款" not in (b["remark"] or ""):
            bad.append(f"扣款单备注 {b['remark']!r}")
    for b in voided:
        fl = flows(api, b["id"])
        if sum((d2(f["amount"]) for f in fl), D("0")) != 0 or d2(b["amount_received"]) != 0:
            bad.append(f"撤销的扣款单 {b['bill_no']} 流水净额不为 0：{[(f['amount'], f['remark']) for f in fl]}")
    led = api.ledger()

    def dl(k):
        return d2(led[k]) - d2(led0[k])

    if dl("applied") != m.applied:
        bad.append(f"台账 applied 增量 {dl('applied')} ≠ 押金抵扣的扣款 {m.applied}")
    # 已退为 0 时押金/多缴拆分是精确的；部分退款按「已退÷应退」比例拆、全库求和后舍入，容差 1 分（ADR-0005 补充「已知近似」）
    tol = D("0") if m.F == 0 else CENT
    pend_over = min(m.over * (m.R - m.F) / m.R, m.R - m.F) if m.R > 0 else D("0")
    ref_over = min(m.over * m.F / m.R, m.over, m.F) if m.R > 0 else D("0")
    for k, want in (("pending_refund", (m.R - m.F - pend_over) - (m.C - m.over0)), ("pending_overpaid", pend_over - m.over0),
                    ("refunded", m.F - ref_over), ("refunded_overpaid", ref_over), ("holding", -(m.F - ref_over) - m.applied),
                    ("collected", D("0"))):
        if abs(dl(k) - q(want)) > tol:
            bad.append(f"台账 {k} 增量 {dl(k)} ≠ {q(want)}")
    # 收入（2026-09：结算与扣款都在 9 月）。到账月：扣款整笔（押金部分 + 动到的多缴）计「其他」；退租账期冲回不变（决定 C）
    i1 = inc(api)

    def di(k):
        return i1[k] - inc0[k]

    for k, want in (("received", m.applied + (m.over0 - m.over)), ("other_received", m.applied + (m.over0 - m.over)),
                    ("overpaid_returned", D("0")), ("due", m.deducted), ("period_received", m.deducted)):
        if di(k) != want:
            bad.append(f"收入报表 2026-09 {k} 增量 {di(k)} ≠ {want}")
    # 守恒：租客实付 − 应退 == 公平租金 + Σ 扣款
    p, r = real_cash(api, [L["id"]])
    if p - m.R != m.fair + m.deducted:
        bad.append(f"守恒：实付 {p} − 应退 {m.R} ≠ 公平租金 {m.fair} + 扣款 {m.deducted}")
    inv = api.invariants()
    reds = [(c["key"], c["samples"][:2]) for c in inv["checks"] if not c["ok"]]
    if reds:
        bad.append(f"自检 {reds}")
    assert not bad, f"{ctx}\n" + "\n".join(bad)


def put_amount(api, ref, T):
    return api.put(f"/bills/{ref['id']}", {"amount_due": str(T)})


# ====================================================================== 手算算例（SC-14 / SC-15 同形态）
def test_lower_after_partial_refund_sc14_shape(api):
    """SC-14 形态：9 月未收，押金 1000，9/10 退租：结算 333.33 押金抵扣，应退 C = 666.67。
    先退 100；改到 99.99（低于已退）→ 400 bill_amount_below_received；改到 500 → 扣款 166.67 全部来自押金（多缴 0）；
    再退剩余 400 → 已结清；结清后改低 → 400；改高到 600（挂着 166.67 的扣款）→ 撤销它（R 666.67）再按差额重开 66.67（押金），
    退还单回到部分已退（已退 500 / 应退 600）。"""
    L, ref, m, base = setup_case(api, sep_paid=False)
    verify(api, L, ref, m, base, "退租后")
    api.data(api.refund(ref["id"], "100.00"))
    m.F = D("100.00")
    r = put_amount(api, ref, "99.99")
    assert r.status_code == 400 and r.json()["error"] == "bill_amount_below_received" and "100.00" in r.json()["message"], r.text
    r = put_amount(api, ref, "500.00")
    assert r.status_code == 200, r.text
    ded = r.json()["data"]["deduction_bill"]
    assert ded is not None and d2(ded["amount"]) == D("166.67") and r.json()["data"]["undone_bills"] == []
    m.lower(D("500.00"))
    verify(api, L, ref, m, base, "改到 500")
    api.data(api.refund(ref["id"]))
    m.F = D("500.00")
    verify(api, L, ref, m, base, "退清")
    r = put_amount(api, ref, "499.99")
    assert r.status_code == 400 and r.json()["error"] == "bill_only_unpaid_editable", r.text
    r = put_amount(api, ref, "600.00")
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["undone_bills"] == [ded["bill_no"]] and d2(data["deduction_bill"]["amount"]) == D("66.67"), data
    assert data["status"] == "partial", data
    m.raise_to(D("600.00"))
    verify(api, L, ref, m, base, "结清后改高撤销扣款")


def test_lower_twice_into_overpaid_then_raise_lifo_sc15_shape(api):
    """SC-15 形态：9 月整月已收，9/10 退租：C = 1000 + 666.67 = 1666.67（多缴 666.67，押金部分 1000）。
    改到 566.67 → K1 1100（押金 1000 + 多缴 100，over 566.67）；改到 516.67 → K2 50（全是多缴，over 516.67）；
    改到 1666.68 → 400 refund_raise_exceeds_settlement；改到 1516.67 → 撤 K2（R 566.67）、撤 K1（R 1666.67）、重开 K3 150（押金）；
    over 回到 666.67；响应 undone_bills = [K2, K1]，deduction_bill = K3。"""
    L, ref, m, base = setup_case(api, sep_paid=True)
    r = put_amount(api, ref, "566.67")
    assert r.status_code == 200, r.text
    k1 = r.json()["data"]["deduction_bill"]
    m.lower(D("566.67"))
    assert m.stack[-1] == (D("1100.00"), D("1000.00"), D("100.00"))
    verify(api, L, ref, m, base, "K1")
    r = put_amount(api, ref, "516.67")
    k2 = r.json()["data"]["deduction_bill"]
    m.lower(D("516.67"))
    assert m.stack[-1] == (D("50.00"), D("0.00"), D("50.00"))
    verify(api, L, ref, m, base, "K2")
    r = put_amount(api, ref, "1666.68")
    assert r.status_code == 400 and r.json()["error"] == "refund_raise_exceeds_settlement" and "1666.67" in r.json()["message"], r.text
    verify(api, L, ref, m, base, "超上限被拒后不变")
    r = put_amount(api, ref, "1516.67")
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert data["undone_bills"] == [k2["bill_no"], k1["bill_no"]], data
    assert d2(data["deduction_bill"]["amount"]) == D("150.00")
    m.raise_to(D("1516.67"))
    assert m.stack == [(D("150.00"), D("150.00"), D("0.00"))] and m.over == D("666.67")
    verify(api, L, ref, m, base, "改高 LIFO")
    r = put_amount(api, ref, "1666.67")
    assert r.status_code == 200 and r.json()["data"]["deduction_bill"] is None, r.text
    m.raise_to(D("1666.67"))
    verify(api, L, ref, m, base, "改回结算应退")


def test_staff_cannot_adjust_refund_amount_but_can_edit_due_date(api, sapi):
    L, ref, m, base = setup_case(api, sep_paid=False)
    r = sapi.put(f"/bills/{ref['id']}", {"amount_due": "300.00"})
    assert r.status_code == 403 and r.json()["error"] == "admin_required", r.text
    r = sapi.put(f"/bills/{ref['id']}", {"amount_due": str(m.R), "due_date": "2026-10-01", "remark": "约了 10/1 退"})
    assert r.status_code == 200 and r.json()["data"]["deduction_bill"] is None, "金额与现值相同不算改额"
    verify(api, L, ref, m, base, "房管员改日期")


def test_lower_refund_does_not_change_successor_inheritance(api):
    """U-07 × D4：A（押金 1000、9 月整月已收）续约出待生效 B；A 9/10 退租 → 退还单 1666.67（押金部分 1000 开出即算消耗）→ B 继承 0。
    改低 / 改高退还单只是在「退还单押金部分」与「押金抵扣」之间挪动，已消耗总额不变 → B 始终继承 0。"""
    A = new_lease(api, rent="1000", start=date(2026, 3, 1), end=date(2026, 12, 31), deposit="1000", electric_deposit="0", prefix=P)
    api.pay_ok(one_bill(api, A["id"], "deposit")["id"], "1000.00")
    B = api.data(api.post(f"/leases/{A['id']}/renew", {"end_date": "2027-12-31"}))
    api.generate("2026-09")
    api.pay_ok(one_bill(api, A["id"], "rent", "2026-09")["id"], "1000.00")
    api.checkout_ok(A["id"], date(2026, 9, 10))
    ref = one_bill(api, A["id"], "deposit_refund")
    for T in ("1166.67", "500.00", "1666.67", "0.01"):
        assert put_amount(api, ref, T).status_code == 200
        assert d2(api.lease(B["id"])["deposit_total_paid"]) == D("0.00"), f"退还单改到 {T} 后 B 的继承押金应仍为 0"
    assert_invariants_green(api, "续约链 + 改退还单")


def test_lower_to_zero_keeps_whole_refund_then_raise_back(api):
    """决定 B（G3）：退还单可以改成 0 = 全部扣下（以前金额须 > 0，最多改到 0.01）。C = 1666.67（押金 1000 + 多缴 666.67）：
    改到 0 → 扣款 1666.67 = 押金 1000 + 多缴 666.67，退还单 应退 0 / 已结清，多缴 0；0.004 舍入为 0 同样 = 0（金额没变）；−1 → 422。
    结清的 0 元退还单挂着扣款，可以改高撤销：改回 1666.67 → 撤销扣款，回到退租时的样子。"""
    L, ref, m, base = setup_case(api, sep_paid=True)
    assert put_amount(api, ref, "-1").status_code == 422
    r = put_amount(api, ref, "0")
    assert r.status_code == 200, r.text
    assert d2(r.json()["data"]["deduction_bill"]["amount"]) == D("1666.67") and r.json()["data"]["status"] == "paid"
    m.lower(D("0"))
    verify(api, L, ref, m, base, "改到 0")
    r = put_amount(api, ref, "0.004")
    assert r.status_code == 200 and r.json()["data"]["deduction_bill"] is None, r.text
    r = put_amount(api, ref, "1666.67")
    assert r.status_code == 200, r.text
    m.raise_to(D("1666.67"))
    verify(api, L, ref, m, base, "改回结算应退")


# ====================================================================== 性质测试：随机改低 / 改高 / 部分退款序列
def _seq_cases():
    rnd = random.Random(20261004)
    out = []
    for i in range(30):
        out.append((i, rnd.choice([True, True, False]), rnd.choice(["1000", "1500", "800", "2000"]), rnd.randint(3, 7), rnd.randint(0, 10 ** 6)))
    return out


@pytest.mark.parametrize("i,sep_paid,deposit,steps,seed", _seq_cases(), ids=[f"seq{c[0]:02d}" for c in _seq_cases()])
def test_random_adjust_sequences_match_model(api, i, sep_paid, deposit, steps, seed):
    rnd = random.Random(seed)
    L, ref, m, base = setup_case(api, deposit=deposit, sep_paid=sep_paid)
    trail = []
    for s in range(steps):
        op = rnd.choice(["lower", "lower", "raise", "raise", "refund", "bad_high", "bad_low", "same"])
        if op == "refund":
            if m.F >= m.R:
                continue
            amt = q((m.R - m.F) * D(str(rnd.choice([0.2, 0.5]))))
            if amt <= 0:
                continue
            api.data(api.refund(ref["id"], str(amt)))
            m.F += amt
            trail.append(f"退 {amt}")
            verify(api, L, ref, m, base, f"seq{i} {trail}")
            continue
        if op == "lower":
            lo = max(m.F, CENT)
            if lo >= m.R:
                continue
            T = q(lo + (m.R - lo) * D(str(rnd.random())))
            T = min(max(T, lo), m.R - CENT)
        elif op == "raise":
            if m.R >= m.C:
                continue
            T = q(m.R + (m.C - m.R) * D(str(rnd.random())))
            T = max(min(T, m.C), m.R + CENT)
        elif op == "bad_high":
            T = m.C + CENT
        elif op == "bad_low":
            if m.F <= 0:
                continue
            T = m.F - CENT
        else:
            T = m.R
        want_code, want_err = m.expect(T)
        r = put_amount(api, ref, T)
        trail.append(f"{op} {m.R}→{T} = {r.status_code}")
        assert r.status_code == want_code, f"seq{i} {trail}: {r.text}"
        if want_err:
            assert r.json()["error"] == want_err, f"seq{i} {trail}: {r.text}"
        if r.status_code == 200 and T != m.R:
            if T < m.R:
                m.lower(T)
            else:
                m.raise_to(T)
        verify(api, L, ref, m, base, f"seq{i} {trail}")


# ====================================================================== 并发与其他来源的退还单
def test_concurrent_lower_and_refund_keep_received_not_above_due(api):
    """同一张退还单（C = 1666.67，多缴 666.67）上同时：管理员改低到 1000 × 3、全额退款 × 3。
    行锁串行化：要么先退清（之后改低全被拒），要么先改低（之后只能按新应收退）；任何顺序下 已退 ≤ 应退、
    追加扣款至多一张（改到同一个值，后到的是「金额没变」）、台账与自检一致。"""
    from t2_util import race
    L, ref, m, base = setup_case(api, sep_paid=True)

    def act(i):
        if i % 2 == 0:
            return api.put(f"/bills/{ref['id']}", {"amount_due": "1000.00"})
        return api.refund(ref["id"], idempotency_key=ukey(f"T2D-RACE-{ref['id']}-{i}"))

    res = race(6, act)
    assert all(r.status_code in (200, 400, 409) for r in res), [(r.status_code, r.text[:120]) for r in res]
    rb = api.bill(ref["id"])
    assert d2(rb["amount_received"]) <= d2(rb["amount_due"]), rb
    deds = [b for b in api.bills(L["id"]) if b["type"] == "compensation" and b["status"] != "voided"]
    assert len(deds) <= 1
    if deds:  # 改低在先：扣款 666.67 全部来自押金部分（1666.67 − 666.67 = 1000 ≥ 666.67）
        m.lower(D("1000.00"))
    m.F = d2(rb["amount_received"])
    verify(api, L, ref, m, base, f"并发：{[(r.status_code) for r in res]}")


def test_cancelled_pending_lease_refund_bill_can_be_lowered(api):
    """取消待生效合同开出的退还单（押金 1000 已收 600 + 9 月租金 1 天 40 已收 25 → 应退 625，其中多缴 25）也走 D4：
    改到 500 → 扣款 125，押金部分 600 够扣，全部押金抵扣；多缴仍 25。"""
    L = new_lease(api, rent="1200", start=date(2026, 9, 30), end=date(2027, 9, 29), deposit="1000", electric_deposit="0", prefix=P)
    api.pay_ok(one_bill(api, L["id"], "deposit")["id"], "600.00")
    api.generate("2026-09")
    api.pay_ok(one_bill(api, L["id"], "rent", "2026-09")["id"], "25.00")
    assert api.post(f"/leases/{L['id']}/cancel").status_code == 200
    ref = one_bill(api, L["id"], "deposit_refund")
    assert (d2(ref["amount_due"]), d2(ref["detail"]["overpaid"])) == (D("625.00"), D("25.00"))
    led0 = api.ledger()
    r = put_amount(api, ref, "500.00")
    assert r.status_code == 200 and d2(r.json()["data"]["deduction_bill"]["amount"]) == D("125.00"), r.text
    rb = api.bill(ref["id"])
    assert (d2(rb["amount_due"]), d2(rb["detail"]["overpaid"])) == (D("500.00"), D("25.00"))
    led1 = api.ledger()
    assert d2(led1["applied"]) - d2(led0["applied"]) == D("125.00")
    assert d2(led1["holding"]) - d2(led0["holding"]) == D("-125.00")
    assert_invariants_green(api, "取消合同的退还单改低")


def test_voiding_refund_bill_is_forbidden(api):
    """BUG-NEW-02（已修，决定 B）：押金退还单一律不能作废（未退、部分已退都算）→ 400 refund_bill_void_forbidden，
    提示改额（改到 0 即全部扣下）；台账与退还单都不变。9 月整月已收、押金 1000，9/10 退租：退还单 1666.67。"""
    L, ref, m, base = setup_case(api, sep_paid=True)
    for _ in range(2):
        r = api.post(f"/bills/{ref['id']}/void")
        assert r.status_code == 400 and r.json()["error"] == "refund_bill_void_forbidden", r.text
        assert "改到 0" in r.json()["message"], r.text
        assert api.bill(ref["id"])["status"] != "voided"
        api.data(api.refund(ref["id"], "100.00"))  # 第二轮：部分已退的同样不能作废
        m.F += D("100.00")
    verify(api, L, ref, m, base, "作废被拒")
