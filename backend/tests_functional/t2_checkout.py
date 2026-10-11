"""退租结算的「独立手算」（2026-10 修复轮后的新规则）：给定一个合同形态，用 Decimal 公式算出应有的
欠缴 / 多缴 / 应退 / 抵扣清单 / 抵扣后余额，再跑系统，逐项比对。**不 import app.domain / app.services**，
公式来自 CONTEXT.md「押金抵扣 / 退租重算 / 退租预览」、ADR-0005 补充节与清单文档 SC-12/13/38：

    退租月公平值 fair = 月租 × 已住天数 ÷ 当月天数（住满不折算；手工减免按 减免×fair÷原租金 带入，封顶不为负）
    退租月租金单：未收 → 作废并重开一张 fair 的结算单（应缴日 = 退租日）；
                  已收/部分收 → 行项目改写成 fair，**不 floor**：应收 = fair，已收不变，多缴 = max(已收 − fair, 0)
                  记在该单 detail.overpaid_out
    欠缴 U = 退租账期及之前的周期单余额 + 退租前手工开的单（赔偿/其他/手工水电费…，不论账期）余额（D3）
    应退 = 实收押金(房屋+电费) − U − 赔偿(结算参数) + 多缴
    抵扣顺序：欠缴单按 (账期, 应缴日, 建单先后) 从老到新，结算参数开的赔偿单最后；每张单先用押金、再用多缴
    offset_bills = 上面每张被抵扣的单及抵扣额（按抵扣顺序）；manual_offset_bills = 其中退租前手工开的单
    退款单 detail.overpaid = min(max(应退 − max(押金 − U − 赔偿, 0), 0), 多缴)
    资金守恒：租客净支出 P − 退款(已退+待退) + 仍欠 S == 应有费用 F（各月应收 + 退租月 fair + 手工单 + 赔偿）

只有月付（D1），没有固定费用（D8）：上一轮的季/半年/年付周期单与网费口径已删除。
"""
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal as D

from t2_util import (
    Api, bills_of, d2, dim, first_of, month_add, new_lease, occupied_days, one_bill, prorate, q, real_cash, ym,
)


@dataclass
class Manual:
    """退租前手工开的一张单：type ∈ other/compensation/electric/water/gas/network。"""
    type: str
    amount: D
    period: date          # 账期（月初）
    due_day: int          # 应缴日（该月几号）
    paid: str = "none"    # none / half / full


@dataclass
class Spec:
    name: str
    start: date
    checkout: date
    rent: D
    deposit: D = D("0")
    e_dep: D = D("0")
    deposit_paid: D | None = None   # None = 收齐
    e_paid: D | None = None
    prev_paid: str = "full"         # 退租月之前各月：full / none / half
    cur_paid: str = "none"          # 退租当月：full / none / half
    comp: D = D("0")
    end: date | None = None         # 合同结束日；到期未退时结束月及之后每月整月出账
    disc_pct: D | None = None       # 退租月租金单手工改成 原应收×disc_pct 再退租（已部分收款也可，D2：须 ≥ 已收）
    manual: list = field(default_factory=list)   # [Manual]


def _paid(frac: str, amount: D) -> D:
    return {"full": amount, "none": D("0.00"), "half": q(amount / 2)}[frac]


@dataclass
class Item:
    """欠缴清单里的一张单（手算模型）。"""
    key: str                 # "rent:2026-09" / "manual:0" / "comp"
    type: str
    period: str
    due: date
    seq: int                 # 建单先后
    remaining: D
    manual: bool
    new: bool = False


@dataclass
class Expect:
    months: list = field(default_factory=list)   # [(period, B, paid)]
    fair: D = D("0")
    prorated: D = D("0")
    occ: int = 0
    H: D = D("0")
    E: D = D("0")
    U: D = D("0")
    O: D = D("0")
    comp: D = D("0")
    refund: D = D("0")
    refund_overpaid: D = D("0")
    remaining: dict = field(default_factory=dict)   # key → 抵扣后仍欠
    offsets: list = field(default_factory=list)     # [(key, type, period, amount, manual, new)] 按抵扣顺序
    from_deposit: D = D("0")
    from_overpaid: D = D("0")
    S: D = D("0")
    F: D = D("0")
    cur_due: D = D("0")
    cur_recreated: bool = False


def rent_due_date(m: date, start: date) -> date:
    """出账租金单的应缴日：交租日 1 号，起租月取 max(1 号, 起租日)。"""
    return max(m, start)


def expected(s: Spec) -> Expect:
    e = Expect()
    cm = first_of(s.checkout)
    m = first_of(s.start)
    seq = 0
    items: list[Item] = []
    while m <= cm:
        # 合同到期但人未退租时，结束月住到月底；若起租和结束在同一月，
        # 仍从起租日算到月底，不能把整月租金直接套上去。
        # 这是测试侧独立事实模型，不能调用生产 periods / bill_service 实现。
        overstaying = s.end is not None and s.checkout > s.end
        end_month = first_of(s.end) if s.end is not None else None
        if overstaying and m > end_month:
            B = q(s.rent)
        elif overstaying and m == end_month and first_of(s.start) < m:
            B = q(s.rent)
        elif overstaying and m == end_month:
            month_end = date(m.year, m.month, dim(m.year, m.month))
            occ, days = occupied_days(m, s.start, month_end)
            B = prorate(s.rent, occ, days)
        else:
            occ, days = occupied_days(m, s.start, s.end or date(2099, 12, 31))
            B = prorate(s.rent, occ, days)
        paid = _paid(s.prev_paid if m < cm else s.cur_paid, B)
        e.months.append((ym(m), B, paid))
        seq += 1
        if m < cm:
            items.append(Item(f"rent:{ym(m)}", "rent", ym(m), rent_due_date(m, s.start), seq, B - paid, False))
            e.F += B
        m = month_add(m, 1)
    # 退租月
    occ_c, days_c = occupied_days(cm, s.start, s.checkout)
    e.occ = occ_c
    e.prorated = prorate(s.rent, occ_c, days_c)
    e.fair = e.prorated
    B_cm, paid_cm = [(x[1], x[2]) for x in e.months if x[0] == ym(cm)][0]
    if s.disc_pct is not None:
        disc = q(B_cm * s.disc_pct) - B_cm
        carried = q(max(disc * e.prorated / B_cm, -e.prorated))
        e.fair = e.fair + carried
    # 手工单（建单在出账与收租之后）
    for i, mb in enumerate(s.manual):
        seq += 1
        paid = _paid(mb.paid, q(mb.amount))
        items.append(Item(f"manual:{i}", mb.type, ym(mb.period), mb.period.replace(day=mb.due_day), seq,
                          q(mb.amount) - paid, True))
        e.F += q(mb.amount)
    # 退租月那张单：未收 → 作废重开（新单建在退租时，最后）；已收 → 原单改写成 fair
    if paid_cm == 0:
        e.cur_recreated = True
        seq += 1
        items.append(Item(f"rent:{ym(cm)}", "rent", ym(cm), s.checkout, seq, e.fair, False, new=True))
        e.cur_due = e.fair
    else:
        cm_seq = [i for i, x in enumerate(e.months) if x[0] == ym(cm)][0] + 1
        items.append(Item(f"rent:{ym(cm)}", "rent", ym(cm), rent_due_date(cm, s.start), cm_seq,
                          max(e.fair - paid_cm, D("0")), False))
        e.O = max(paid_cm - e.fair, D("0"))
        e.cur_due = e.fair
    e.F += e.fair
    e.H = (s.deposit if s.deposit_paid is None else s.deposit_paid) + (s.e_dep if s.e_paid is None else s.e_paid)
    e.E = s.e_dep if s.e_paid is None else s.e_paid
    arrears = sorted([it for it in items if it.remaining > 0], key=lambda it: (it.period, it.due, it.seq))
    e.U = sum((it.remaining for it in arrears), D("0"))
    e.comp = q(s.comp)
    e.F += e.comp
    e.refund = e.H - e.U - e.comp + e.O
    deposit_part = max(e.H - e.U - e.comp, D("0"))
    e.refund_overpaid = min(max(e.refund - deposit_part, D("0")), e.O) if e.refund > 0 else D("0")
    if e.comp > 0:
        arrears.append(Item("comp", "compensation", ym(cm), s.checkout, 10 ** 6, e.comp, False, new=True))
    poolD, poolO = e.H, e.O
    for it in arrears:
        r = it.remaining
        takeD = min(r, poolD)
        r -= takeD
        poolD -= takeD
        takeO = min(r, poolO)
        r -= takeO
        poolO -= takeO
        e.from_deposit += takeD
        e.from_overpaid += takeO
        if takeD + takeO > 0:
            e.offsets.append((it.key, it.type, it.period, takeD + takeO, it.manual, it.new))
        e.remaining[it.key] = r
    for it in items:
        e.remaining.setdefault(it.key, max(it.remaining, D("0")))
    e.S = sum(e.remaining.values(), D("0"))
    return e


def run_case(api: Api, s: Spec, prefix="T2C", preview=True):
    """按 spec 造合同、出账、收款、开手工单、（先预览）再退租，返回 (lease, 退租响应, 预览响应, 手工单 id 列表)。"""
    cm = first_of(s.checkout)
    lease = new_lease(
        api, rent=str(s.rent), start=s.start, end=s.end or date(2027, 12, 31), deposit=str(s.deposit),
        electric_deposit=str(s.e_dep), prefix=prefix,
    )
    lid = lease["id"]
    for line, due, paid in (("deposit", s.deposit, s.deposit_paid), ("electric_deposit", s.e_dep, s.e_paid)):
        if due > 0:
            amount = due if paid is None else paid
            if amount > 0:
                api.pay_ok(one_bill(api, lid, "deposit", line=line)["id"], str(amount))
    m = first_of(s.start)
    ex = expected(s)
    paid_by = {p: paid for p, _, paid in ex.months}
    while m <= cm:
        api.generate(ym(m))
        paid = paid_by[ym(m)]
        if paid > 0:
            api.pay_ok(one_bill(api, lid, "rent", ym(m))["id"], str(paid))
        if s.disc_pct is not None and m == cm:
            # 手工减免；已部分收款也能改额（D2），新应收须 ≥ 已收
            b = one_bill(api, lid, "rent", ym(m))
            r = api.put(f"/bills/{b['id']}", {"amount_due": str(q(d2(b["amount_due"]) * s.disc_pct))})
            assert r.status_code == 200, r.text
        m = month_add(m, 1)
    manual_ids = []
    for mb in s.manual:
        b = api.manual_bill(lid, str(q(mb.amount)), mb.period.replace(day=mb.due_day), type_=mb.type, period=ym(mb.period))
        manual_ids.append(b["id"])
        paid = _paid(mb.paid, q(mb.amount))
        if paid > 0:
            api.pay_ok(b["id"], str(paid))
    body = {"checkout_date": str(s.checkout)}
    if s.comp > 0:
        body["compensation"] = str(s.comp)
    pre = None
    if preview:
        before = snapshot(api, lid)
        pre = api.data(api.post(f"/leases/{lid}/checkout", body, dry_run="true"))
        after = snapshot(api, lid)
        assert before == after, f"预览产生了副作用：\n前={before}\n后={after}"
    res = api.data(api.post(f"/leases/{lid}/checkout", body))
    return lease, res, pre, manual_ids


def snapshot(api: Api, lid: int):
    """预览前后对比用：合同状态 + 每张账单（含作废）的状态/金额/行项目/流水笔数 + 押金台账。"""
    lease = api.lease(lid)
    bills = []
    for b in api.bills(lid):
        full = api.bill(b["id"])
        bills.append((b["id"], b["bill_no"], b["type"], b["period"], b["status"], d2(b["amount_due"]),
                      d2(b["amount_received"]), tuple(sorted((l["code"], str(d2(l["amount"]))) for l in b["charge_lines"])),
                      len(full["payments"]), b["remark"]))
    return (lease["status"], lease.get("checkout_date"), tuple(sorted(bills)), tuple(sorted(api.ledger().items())))


def compare_preview(pre: dict, res: dict) -> list[str]:
    """预览 == 正式退租（除 dry_run 标记、预览里新单 bill_id 为空）。"""
    bad = []
    if pre.get("dry_run") is not True or res.get("dry_run") is not False:
        bad.append(f"dry_run 标记：预览 {pre.get('dry_run')} 正式 {res.get('dry_run')}")
    for k in ("deposit", "electric_deposit", "unpaid_total", "compensation", "overpaid", "refund", "occupied_days",
              "prorated_rent", "refund_bill_pending", "bills_created", "checkout_date", "lease_no"):
        if pre.get(k) != res.get(k):
            bad.append(f"预览 {k}={pre.get(k)} ≠ 正式 {res.get(k)}")
    for k in ("offset_bills", "manual_offset_bills"):
        p = [dict(r) for r in pre.get(k, [])]
        f = [dict(r) for r in res.get(k, [])]
        for a, b in zip(p, f):
            if a.get("new"):
                if a.get("bill_id") is not None:
                    bad.append(f"预览 {k} 新开单 bill_id 应为空：{a}")
                a["bill_id"] = b.get("bill_id")
        if p != f:
            bad.append(f"预览 {k} ≠ 正式：\n  预览={pre.get(k)}\n  正式={res.get(k)}")
    if pre.get("note", "").replace("将从押金中扣除", "已从押金中扣除") != res.get("note", ""):
        bad.append(f"note 不一致：预览={pre.get('note')!r} 正式={res.get('note')!r}")
    return bad


def verify(api: Api, s: Spec, lease: dict, res: dict, pre: dict | None = None, manual_ids=None) -> list[str]:
    """返回不一致清单（空 = 全部与手算一致）。"""
    ex = expected(s)
    bad = []

    def chk(name, got, want):
        if d2(got) != d2(want):
            bad.append(f"{name}: 实际 {got} ≠ 期望 {want}")

    chk("deposit(合计实收押金)", res["deposit"], ex.H)
    chk("electric_deposit", res["electric_deposit"], ex.E)
    chk("unpaid_total", res["unpaid_total"], ex.U)
    chk("overpaid", res["overpaid"], ex.O)
    chk("compensation", res["compensation"], ex.comp)
    chk("refund", res["refund"], ex.refund)
    chk("prorated_rent", res["prorated_rent"], ex.prorated)
    if res["occupied_days"] != ex.occ:
        bad.append(f"occupied_days: 实际 {res['occupied_days']} ≠ 期望 {ex.occ}")
    if res["refund_bill_pending"] != (ex.refund > 0):
        bad.append(f"refund_bill_pending: 实际 {res['refund_bill_pending']} ≠ 期望 {ex.refund > 0}")
    if pre is not None:
        bad += compare_preview(pre, res)

    lid = lease["id"]
    allb = api.bills(lid)
    live = [b for b in allb if b["status"] != "voided"]
    by_id = {b["id"]: b for b in allb}
    refunds = [b for b in live if b["type"] == "deposit_refund"]
    if ex.refund > 0:
        if len(refunds) != 1:
            bad.append(f"退款单张数 {len(refunds)} ≠ 1")
        else:
            chk("退款单金额", refunds[0]["amount_due"], ex.refund)
            chk("退款单 detail.overpaid", (refunds[0]["detail"] or {}).get("overpaid", 0), ex.refund_overpaid)
    elif refunds:
        bad.append(f"应退 {ex.refund} ≤ 0 却开了退款单 {[b['amount_due'] for b in refunds]}")

    # 抵扣清单（offset_bills 按抵扣顺序；manual_offset_bills 是其中退租前手工开的）
    manual_ids = manual_ids or []
    rents = {b["period"]: b for b in live if b["type"] == "rent"}
    comps_new = [b for b in live if b["type"] == "compensation" and b["id"] not in manual_ids]

    def bill_of(key):
        if key.startswith("rent:"):
            return rents.get(key[5:])
        if key.startswith("manual:"):
            return by_id.get(manual_ids[int(key[7:])])
        return comps_new[0] if len(comps_new) == 1 else None

    want_off = []
    for key, type_, period, amt, manual, new in ex.offsets:
        b = bill_of(key)
        want_off.append((b["id"] if b else None, type_, period, d2(amt), new))
    got_off = [(r["bill_id"], r["type"], r["period"], d2(r["amount"]), r.get("new")) for r in res.get("offset_bills", [])]
    if got_off != want_off:
        bad.append(f"offset_bills: 实际 {got_off} ≠ 期望 {want_off}")
    want_manual = [(bid, t, p, a) for (bid, t, p, a, new), o in zip(want_off, ex.offsets) if o[4]]
    got_manual = [(r["bill_id"], r["type"], r["period"], d2(r["amount"])) for r in res.get("manual_offset_bills", [])]
    if got_manual != want_manual:
        bad.append(f"manual_offset_bills: 实际 {got_manual} ≠ 期望 {want_manual}")
    if want_manual and "从押金中扣除" not in (res.get("note") or ""):
        bad.append(f"有手工单被扣却没有提示：note={res.get('note')!r}")

    # 抵扣后各单仍欠
    for key, want in ex.remaining.items():
        b = bill_of(key)
        if b is None:
            if want != 0 or key == "comp":
                bad.append(f"{key} 找不到账单")
            continue
        # 多缴来源单「已收 > 应收」是正常形态（不 floor），余额按 0 计
        chk(f"{key} 抵扣后余额", max(d2(b["amount_due"]) - d2(b["amount_received"]), D("0")), want)
    # 退租月那张单：应收 = 公平值（不 floor），多缴记在 detail.overpaid_out
    cur = rents.get(ym(first_of(s.checkout)))
    if cur is None:
        bad.append("退租月没有租金单")
    else:
        chk("退租月租金单应收（不 floor）", cur["amount_due"], ex.cur_due)
        chk("退租月租金单 detail.overpaid_out", (cur["detail"] or {}).get("overpaid_out", 0), ex.O)
        voided_cur = [b for b in allb if b["type"] == "rent" and b["period"] == ym(first_of(s.checkout)) and b["status"] == "voided"]
        if ex.cur_recreated != bool(voided_cur):
            bad.append(f"退租月原单是否作废重开：期望 {ex.cur_recreated}，实际作废 {len(voided_cur)} 张")
        if ex.cur_recreated and cur["due_date"] != str(s.checkout):
            bad.append(f"结算单应缴日 {cur['due_date']} ≠ 退租日 {s.checkout}")
    # 手工单不作废、应收不变
    for i, mid in enumerate(manual_ids):
        b = by_id[mid]
        if b["status"] == "voided" or d2(b["amount_due"]) != q(s.manual[i].amount):
            bad.append(f"手工单 {s.manual[i]} 被改动：status={b['status']} 应收={b['amount_due']}")
    # 房屋/电费押金单收尾
    for line, due, paid in (("deposit", s.deposit, s.deposit_paid), ("electric_deposit", s.e_dep, s.e_paid)):
        if due <= 0:
            continue
        actual = paid if paid is not None else due
        mine = [b for b in allb if b["type"] == "deposit" and line in (b["detail"] or {})]
        if not mine:
            bad.append(f"{line} 押金单不见了")
            continue
        b = mine[0]
        if actual == 0:
            if b["status"] != "voided":
                bad.append(f"{line} 一分未收，应作废，实际 {b['status']}")
        else:
            chk(f"{line} 押金单应收(按实收结清)", b["amount_due"], actual)
            if b["status"] != "paid":
                bad.append(f"{line} 押金单状态 {b['status']} ≠ paid")

    # 守恒：租客净支出 + 仍欠 == 应有费用
    P, R = real_cash(api, [lid])
    pending = sum((d2(b["amount_due"]) - d2(b["amount_received"]) for b in refunds), D("0"))
    refunded = sum((d2(b["amount_received"]) for b in refunds), D("0"))
    lhs = P - refunded - pending + ex.S
    if lhs != ex.F:
        bad.append(f"资金守恒: P({P}) − 退款(已退{refunded}+待退{pending}) + 仍欠({ex.S}) = {lhs} ≠ 应有费用 F({ex.F})")
    actual_S = sum(
        (d2(b["amount_due"]) - d2(b["amount_received"]) for b in live
         if not b["is_refund"] and b["type"] != "deposit" and b["status"] in ("unpaid", "partial")), D("0"))
    if actual_S != ex.S:
        bad.append(f"抵扣后合同仍欠合计 {actual_S} ≠ 手算 {ex.S}")
    return bad
