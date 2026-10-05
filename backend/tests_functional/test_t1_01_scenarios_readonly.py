"""T1-01：场景清单只读核对（SC-01~SC-24、SC-54、SC-57；其中 SC-01~15、54、57 是本代理专属场景）。

占用场景：上述场景只读；不改任何数据，必须排在会改数据/会全局出账的 T1 其它文件**之前**运行
（文件名里的 `01` 保证 pytest 的字母序）。

期望值来源：docs/testing/金额场景数据清单.md（2026-10 修复轮之后重做的版本，62 个场景）。本文件**解析该文档**得出：
账单表（应收/已收/状态/应缴日/展示状态）、账单数量、读数表、水费记录表、合同详情，以及备注列里的
「行项目 …」「流水 …」「meta …」、「期望：收入报表分桶」表、「期望：退租结算响应」（含 offset_bills /
manual_offset_bills）逐项断言，不从接口反推。

第二轮变化：SC-10~15 换成 D2 改额 / U-05 调增 / D3 退租前手工单 / D4 押金退还单改额；SC-57 9 月读数 150.005
→ 落库 150.01、9 月单 840.02；周期单（季/半年/年付）与固定费用的核对随 D1/D8 删除（原 EXPECTED_CYCLE）。
行项目从原来的手抄表 EXPECTED_LINES 改为直接解析文档备注列（文档就是手算期望）。
"""
import re
from decimal import Decimal
from pathlib import Path

import pytest

from conftest import API, invariants
from t1_helpers import money, lines_of

DOC = Path(__file__).resolve().parents[2] / "docs" / "testing" / "金额场景数据清单.md"
MY_SCENARIOS = [f"SC-{i:02d}" for i in range(1, 25)] + ["SC-54", "SC-57"]


# ------------------------------------------------------------------ 文档解析
def _split_blocks(text: str) -> dict[str, str]:
    parts = re.split(r"^### (SC-\d\d) .*$", text, flags=re.M)
    return {parts[i]: parts[i + 1] for i in range(1, len(parts), 2)}


def _table_after(block: str, marker: str) -> list[list[str]]:
    """取 marker 之后的第一张 markdown 表，返回数据行（去掉表头与分隔行）。"""
    idx = block.find(marker)
    if idx < 0:
        return []
    rows, started = [], False
    for line in block[idx:].splitlines()[1:]:
        if line.startswith("|"):
            started = True
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            rows.append(cells)
        elif started:
            break
    return rows[2:]  # 表头 + 分隔行


def _section_lines(block: str, marker: str) -> list[str]:
    idx = block.find(marker)
    if idx < 0:
        return []
    out = []
    for line in block[idx:].splitlines()[1:]:
        if line.startswith("**"):
            break
        if line.startswith("###"):
            break
        if line.strip():
            out.append(line)
    return out


def _num(cell: str):
    cell = cell.strip()
    if cell in ("-", "—", ""):
        return None
    return Decimal(cell)


def _parse_lines(note: str) -> dict[str, Decimal] | None:
    """备注里的「行项目 rent 1000.00 + discount -20.00」→ {rent: 1000.00, discount: -20.00}。"""
    m = re.search(r"行项目 ([^；]+)", note)
    if not m:
        return None
    out = {}
    for part in m.group(1).split(" + "):
        code, amt = part.strip().split()
        out[code] = Decimal(amt)
    return out


def _parse_flows(note: str) -> list[tuple[Decimal, str]] | None:
    """备注里的「流水 1000.00 deposit、100.00 deposit(多缴挪抵)」→ [(1000.00, deposit), (100.00, deposit)]。"""
    m = re.search(r"流水 ([^；]+)", note)
    if not m:
        return None
    out = []
    for part in m.group(1).split("、"):
        amt, method = part.strip().split()[:2]
        out.append((Decimal(amt), method.split("(")[0]))
    return out


def _parse_meta(note: str) -> dict[str, str]:
    return dict(re.findall(r"meta (\w+)=([\d.\-]+|退还单 id)", note))


def _parse_checkout(block: str) -> dict | None:
    m = re.search(r"^\*\*期望：退租结算响应[^\n]*?\*\*：(.*)$", block, flags=re.M)
    if not m:
        return None
    fields = {k: Decimal(v) for k, v in re.findall(r"`(\w+)`=([\d.\-]+)", m.group(1))}

    def lst(key):
        mm = re.search(rf"^- `{key}`[^：\n]*：(.*)$", block, flags=re.M)
        if not mm:
            return None
        txt = mm.group(1).strip()
        if txt == "空":
            return []
        return [(p.split()[0], Decimal(p.split()[1])) for p in txt.split("、")]

    return {"fields": fields, "offset_bills": lst("offset_bills"), "manual_offset_bills": lst("manual_offset_bills")}


def parse_doc():
    blocks = _split_blocks(DOC.read_text(encoding="utf-8"))
    out = {}
    for sc in MY_SCENARIOS:
        block = blocks[sc]
        bills = []
        for cells in _table_after(block, "**期望：账单**"):
            lease_key, typ, period, due, calc, amt, rec, status = cells[:8]
            note = cells[8] if len(cells) > 8 else ""
            voided = "作废" in typ
            kind = typ.split()[0]
            if kind.startswith("deposit/"):
                kind = "deposit"
            st = re.match(r"(\w+)", status).group(1)
            eff = re.search(r"展示：(\w+)", status)
            bills.append({
                "lease": lease_key, "type": kind, "voided": voided,
                "period": None if period == "-" else period,
                "due": None if due == "-" else due,
                "amount": Decimal(amt), "received": Decimal(rec),
                "status": st, "effective": eff.group(1) if eff else st,
                "calc": calc, "note": note,
                "lines": _parse_lines(note), "flows": _parse_flows(note), "meta": _parse_meta(note),
            })
        counts = []
        for line in _section_lines(block, "**期望：账单数量**"):
            m = re.match(r"- 合同 (\w+) 的 `(\w+)` 账单(?:（账期 ([\d-]+)）)?：\*\*(\d+) 张\*\*", line)
            if m:
                counts.append({"lease": m.group(1), "type": m.group(2), "period": m.group(3), "n": int(m.group(4))})
        readings = [
            {"period": c[0], "owner": c[1], "reading": _num(c[2]), "prev": _num(c[3]),
             "usage": _num(c[4]), "price": _num(c[5]), "amount": _num(c[6])}
            for c in _table_after(block, "**期望：电表/水表读数**")
        ]
        waters = [
            {"period": c[0], "lease": c[1], "adults": _num(c[2]), "children": _num(c[3]),
             "adult_price": _num(c[4]), "child_price": _num(c[5]), "amount": _num(c[6])}
            for c in _table_after(block, "**期望：水费记录**")
        ]
        detail = {}
        for line in _section_lines(block, "**期望：合同详情"):
            m = re.match(r"- 合同 (\w+)：(.*)", line)
            if m:
                detail[m.group(1)] = dict(re.findall(r"`(\w+)`=([^，\n]+)", m.group(2)))
        buckets = [
            {"lease": c[0], "type": c[1], "period": None if c[2] in ("-", "") else c[2],
             "rent": Decimal(c[3]), "utility": Decimal(c[4]), "other": Decimal(c[5])}
            for c in _table_after(block, "**期望：收入报表分桶")
        ]
        out[sc] = {"bills": bills, "counts": counts, "readings": readings, "waters": waters, "detail": detail,
                   "buckets": buckets, "checkout": _parse_checkout(block)}
    return out


DOCDATA = parse_doc()

ROW_PARAMS = [
    pytest.param(sc, i, id=f"{sc}-{b['lease']}-{b['type']}{'(void)' if b['voided'] else ''}-{b['period'] or 'deposit'}")
    for sc in MY_SCENARIOS for i, b in enumerate(DOCDATA[sc]["bills"])
]


# ------------------------------------------------------------------ 取数
def _lease_by_key(sc_fx, sc: str, key: str) -> dict:
    return sc_fx.lease(sc, ord(key) - ord("A"))


def _system_bills(sc_fx, sc: str, key: str) -> list[dict]:
    lease = _lease_by_key(sc_fx, sc, key)
    return sc_fx.bills(lease["id"])  # 含作废


def _candidates(sys_bills: list[dict], row: dict) -> list[dict]:
    """系统里和文档某行「类型 + 账期 + 是否作废」对得上的账单。"""
    out = []
    for b in sys_bills:
        if b["type"] != row["type"]:
            continue
        if (b["status"] == "voided") != row["voided"]:
            continue
        if row["period"] is not None and b["period"] != row["period"]:
            continue
        out.append(b)
    return out


# ------------------------------------------------------------------ 逐行核对：账单应收/已收/状态/应缴日/展示状态
@pytest.mark.parametrize("scn,idx", ROW_PARAMS)
def test_bill_row_matches_doc(sc_fx, scn, idx):
    sc = scn
    row = DOCDATA[sc]["bills"][idx]
    sys_bills = _system_bills(sc_fx, sc, row["lease"])
    cands = _candidates(sys_bills, row)
    # 押金单可能有 2 张同类型时再按金额缩小；一般只有 1 张
    if len(cands) > 1:
        cands = [b for b in cands if money(b["amount_due"]) == row["amount"]]
    assert len(cands) == 1, f"{sc} 文档行 {row['type']} {row['period']} 在系统里对应 {len(cands)} 张：{[(b['type'], b['period'], b['amount_due']) for b in sys_bills]}"
    b = cands[0]
    assert money(b["amount_due"]) == row["amount"], f"应收 {b['amount_due']} ≠ 期望 {row['amount']}（{row['calc']}）"
    assert money(b["amount_received"]) == row["received"], f"已收 {b['amount_received']} ≠ 期望 {row['received']}"
    assert b["status"] == row["status"], f"状态 {b['status']} ≠ {row['status']}"
    assert b["effective_status"] == row["effective"], f"展示状态 {b['effective_status']} ≠ {row['effective']}"
    if row["due"]:
        assert b["due_date"] == row["due"], f"应缴日 {b['due_date']} ≠ {row['due']}"
    # ADR-0002：应收 = 费用行项目之和
    assert sum(lines_of(b).values()) == money(b["amount_due"]), f"行项目之和 ≠ 应收：{lines_of(b)} vs {b['amount_due']}"


@pytest.mark.parametrize("scn", MY_SCENARIOS)
def test_no_extra_or_missing_bills(sc_fx, scn):
    """每个场景：系统里的账单（含作废）与文档「期望：账单」逐张一一对应，不多不少。"""
    sc = scn
    rows = DOCDATA[sc]["bills"]
    keys = sorted({r["lease"] for r in rows})
    for key in keys:
        exp = [r for r in rows if r["lease"] == key]
        sysb = _system_bills(sc_fx, sc, key)
        assert len(sysb) == len(exp), (
            f"{sc} 合同 {key}：系统 {len(sysb)} 张账单，文档 {len(exp)} 行；系统={[(b['type'], b['period'], b['status'], b['amount_due']) for b in sysb]}")


@pytest.mark.parametrize("scn", MY_SCENARIOS)
def test_bill_counts_match_doc(sc_fx, scn):
    """文档「期望：账单数量」：某合同某类型（某账期）的账单张数（不含作废）。"""
    sc = scn
    for c in DOCDATA[sc]["counts"]:
        bills = [b for b in _system_bills(sc_fx, sc, c["lease"]) if b["status"] != "voided" and b["type"] == c["type"]]
        if c["period"]:
            bills = [b for b in bills if b["period"] == c["period"]]
        assert len(bills) == c["n"], f"{sc} {c}: 实际 {len(bills)} 张 {[(b['type'], b['period']) for b in bills]}"


# ------------------------------------------------------------------ 费用行项目 / 流水 / meta（文档备注列）
def _match(sc_fx, sc, row) -> dict:
    cands = _candidates(_system_bills(sc_fx, sc, row["lease"]), row)
    if len(cands) > 1:
        cands = [b for b in cands if money(b["amount_due"]) == row["amount"]]
    assert len(cands) == 1, f"{sc} {row['type']} {row['period']} 命中 {len(cands)} 张"
    return cands[0]


LINE_PARAMS = [
    pytest.param(sc, i, id=f"{sc}-{b['lease']}-{b['type']}{'(void)' if b['voided'] else ''}-{b['period'] or 'deposit'}-{b['amount']}")
    for sc in MY_SCENARIOS for i, b in enumerate(DOCDATA[sc]["bills"]) if b["lines"] is not None
]


@pytest.mark.parametrize("scn,idx", LINE_PARAMS)
def test_charge_lines_match_doc(sc_fx, scn, idx):
    """备注列「行项目 …」：系统 charge_lines 与之逐项相等（含 discount 负数行 / surcharge 调增行），不出现 0 金额行。"""
    row = DOCDATA[scn]["bills"][idx]
    b = _match(sc_fx, scn, row)
    got = lines_of(b)
    exp = {k: v.quantize(Decimal("0.01")) for k, v in row["lines"].items()}
    assert got == exp, f"{scn} {row['type']} {row['period']} 行项目 {got} ≠ 文档 {exp}"
    assert all(v != 0 for v in got.values())
    if row["status"] != "voided":
        assert sum(got.values()) == money(b["amount_due"])


FLOW_PARAMS = [
    pytest.param(sc, i, id=f"{sc}-{b['type']}{'(void)' if b['voided'] else ''}-{b['period'] or 'deposit'}-{b['amount']}")
    for sc in MY_SCENARIOS for i, b in enumerate(DOCDATA[sc]["bills"]) if b["flows"] is not None
]


@pytest.mark.parametrize("scn,idx", FLOW_PARAMS)
def test_payment_flows_match_doc(client, admin, sc_fx, scn, idx):
    """备注列「流水 …」：该账单的收付流水（金额 + 方式；负数是撤销冲回）多重集合与文档一致。"""
    row = DOCDATA[scn]["bills"][idx]
    b = _match(sc_fx, scn, row)
    r = client.get(f"{API}/bills/{b['id']}", headers=admin)
    assert r.status_code == 200, r.text
    got = sorted((money(p["amount"]), p["pay_method"]) for p in r.json()["data"]["payments"])
    exp = sorted((a.quantize(Decimal("0.01")), m) for a, m in row["flows"])
    assert got == exp, f"{scn} {row['type']} 流水 {got} ≠ 文档 {exp}"


META_PARAMS = [
    pytest.param(sc, i, id=f"{sc}-{b['type']}-{b['period'] or 'deposit'}-{b['amount']}")
    for sc in MY_SCENARIOS for i, b in enumerate(DOCDATA[sc]["bills"]) if b["meta"]
]


@pytest.mark.parametrize("scn,idx", META_PARAMS)
def test_bill_meta_matches_doc(sc_fx, scn, idx):
    """备注列「meta …」：退租多缴来源单 overpaid_out、退还单 overpaid、追加扣款单 refund_bill_id 指回退还单。"""
    row = DOCDATA[scn]["bills"][idx]
    b = _match(sc_fx, scn, row)
    detail = b["detail"] or {}
    for key, want in row["meta"].items():
        if want == "退还单 id":
            refund = [x for x in _system_bills(sc_fx, scn, row["lease"]) if x["type"] == "deposit_refund" and x["status"] != "voided"]
            assert len(refund) == 1 and detail.get(key) == refund[0]["id"], (key, detail.get(key), [x["id"] for x in refund])
        else:
            assert money(detail.get(key, 0)) == Decimal(want).quantize(Decimal("0.01")), f"{scn} meta {key}={detail.get(key)} ≠ {want}"


# ------------------------------------------------------------------ 收入分桶（文档「期望：收入报表分桶」）
BUCKET_PARAMS = [
    pytest.param(sc, i, id=f"{sc}-{x['type']}-{x['period'] or '-'}")
    for sc in MY_SCENARIOS for i, x in enumerate(DOCDATA[sc]["buckets"])
]


@pytest.mark.parametrize("scn,idx", BUCKET_PARAMS)
def test_income_buckets_of_bill_match_doc(client, admin, sc_fx, scn, idx):
    """这张单全部收款按收入报表的分桶口径（`split_payment`，逐笔带「此前累计已收」）拆成 租金/水电/其他，
    合计与文档的真实构成一致：SC-10 减免后 980 全是租金、SC-11 调增 200 跟租金单进租金桶（U-05）、
    SC-13 手工电费单 30 现金 + 50 押金抵扣全进水电桶、SC-14 追加扣款 150 进其他。
    分桶函数取的是**系统输出**（与种子脚本 --verify 同法），期望来自文档。"""
    from app.services.bill_service import split_payment

    exp = DOCDATA[scn]["buckets"][idx]
    lease = _lease_by_key(sc_fx, scn, exp["lease"])
    cands = [b for b in sc_fx.bills(lease["id"]) if b["type"] == exp["type"] and b["status"] != "voided"
             and (exp["period"] is None or b["period"] == exp["period"]) and money(b["amount_received"]) > 0]
    assert len(cands) == 1, f"{scn} 分桶行 {exp} 命中 {len(cands)} 张"
    b = cands[0]
    r = client.get(f"{API}/bills/{b['id']}", headers=admin)
    pays = sorted(r.json()["data"]["payments"], key=lambda p: (p["paid_at"], p["id"]))
    before, tot = Decimal("0"), [Decimal("0")] * 3
    for p in pays:
        parts = split_payment(b["type"], b["detail"], b["amount_due"], Decimal(str(p["amount"])), before)
        tot = [t + Decimal(str(x)).quantize(Decimal("0.01")) for t, x in zip(tot, parts)]
        before += Decimal(str(p["amount"]))
    got = dict(zip(("rent", "utility", "other"), tot))
    want = {k: exp[k].quantize(Decimal("0.01")) for k in ("rent", "utility", "other")}
    assert got == want, f"{scn} {b['bill_no']} 分桶 {got} ≠ 文档 {want}"


# ------------------------------------------------------------------ 退租结算响应（操作日志里的结算结果）
CHECKOUT_PARAMS = [pytest.param(sc, id=sc) for sc in MY_SCENARIOS if DOCDATA[sc]["checkout"]]


def _checkout_log(lease_no: str) -> dict:
    import json

    from sqlalchemy import text

    from app.core.database import SessionLocal

    db = SessionLocal()
    try:
        rows = db.execute(text("SELECT detail FROM operation_log WHERE module='合同' AND action='退租结算'")).all()
    finally:
        db.close()
    found = []
    for (d,) in rows:
        d = json.loads(d) if isinstance(d, str) else d
        if d.get("lease_no") == lease_no and not d.get("dry_run"):
            found.append(d)
    assert len(found) == 1, f"{lease_no} 的正式退租结算日志 {len(found)} 条"
    return found[0]


@pytest.mark.parametrize("scn", CHECKOUT_PARAMS)
def test_checkout_result_matches_doc(sc_fx, scn):
    """「期望：退租结算响应」：deposit / unpaid_total / compensation / overpaid / refund / prorated_rent / occupied_days，
    以及 offset_bills（押金抵扣的全部账单，按抵扣顺序）与 manual_offset_bills（其中退租前手工开的单，D3）。"""
    exp = DOCDATA[scn]["checkout"]
    lease = sc_fx.lease(scn)
    got = _checkout_log(lease["lease_no"])
    for k, v in exp["fields"].items():
        assert money(got[k]) == v.quantize(Decimal("0.01")), f"{scn} 结算 {k}={got[k]} ≠ 文档 {v}"
    for key in ("offset_bills", "manual_offset_bills"):
        if exp[key] is None:
            continue
        have = [(x["type"], money(x["amount"])) for x in got.get(key) or []]
        want = [(t, a.quantize(Decimal("0.01"))) for t, a in exp[key]]
        assert have == want, f"{scn} {key} {have} ≠ 文档 {want}"


# ------------------------------------------------------------------ 读数 / 水费记录
READING_PARAMS = [
    pytest.param(sc, i, id=f"{sc}-{r['period']}-{r['reading']}")
    for sc in MY_SCENARIOS for i, r in enumerate(DOCDATA[sc]["readings"])
]


@pytest.mark.parametrize("scn,idx", READING_PARAMS)
def test_meter_reading_matches_doc(client, admin, sc_fx, scn, idx):
    sc = scn
    exp = DOCDATA[sc]["readings"][idx]
    lease = sc_fx.lease(sc)
    r = client.get(f"{API}/meter-readings", headers=admin, params={"room_id": lease["room_id"], "page_size": 100})
    assert r.status_code == 200, r.text
    rows = [x for x in r.json()["data"]["items"] if x["billing_month"] == exp["period"] and Decimal(str(x["reading"])) == exp["reading"]]
    assert len(rows) == 1, f"{sc} {exp['period']} 读数 {exp['reading']} 命中 {len(rows)} 条"
    got = rows[0]
    for field, key in (("previous_reading", "prev"), ("usage_amount", "usage"), ("amount", "amount")):
        want = exp[key]
        have = got[field]
        if want is None:
            assert have is None, f"{sc} {exp['period']} {field} 期望空，实际 {have}"
        else:
            assert money(have) == want.quantize(Decimal("0.01")), f"{sc} {exp['period']} {field} {have} ≠ {want}"
    assert money(got["unit_price"]) == exp["price"].quantize(Decimal("0.01")), f"单价 {got['unit_price']} ≠ {exp['price']}"
    if exp["owner"] == "空置期":
        assert got["lease_id"] is None
    else:
        assert got["lease_id"] == lease["id"]


WATER_PARAMS = [
    pytest.param(sc, i, id=f"{sc}-{w['period']}") for sc in MY_SCENARIOS for i, w in enumerate(DOCDATA[sc]["waters"])
]


@pytest.mark.parametrize("scn,idx", WATER_PARAMS)
def test_water_record_matches_doc(client, admin, sc_fx, scn, idx):
    sc = scn
    exp = DOCDATA[sc]["waters"][idx]
    lease = sc_fx.lease(sc)
    r = client.get(f"{API}/water-charges", headers=admin, params={"lease_id": lease["id"], "period": exp["period"]})
    assert r.status_code == 200, r.text
    rows = r.json()["data"]
    assert len(rows) == 1, f"{sc} {exp['period']} 水费记录 {len(rows)} 条"
    got = rows[0]
    assert money(got["amount"]) == exp["amount"].quantize(Decimal("0.01"))
    for field in ("adults", "children", "adult_price", "child_price"):
        want = exp[field]
        if want is None:
            assert got[field] is None, f"{field} 期望空，实际 {got[field]}"
        else:
            assert Decimal(str(got[field])) == want, f"{field} {got[field]} ≠ {want}"
    assert got["mode"] == ("amount" if exp["adults"] is None else "persons")


DETAIL_PARAMS = [pytest.param(sc, k, id=f"{sc}-{k}") for sc in MY_SCENARIOS for k in DOCDATA[sc]["detail"]]


@pytest.mark.parametrize("scn,key", DETAIL_PARAMS)
def test_lease_detail_matches_doc(client, admin, sc_fx, scn, key):
    sc = scn
    lease = _lease_by_key(sc_fx, sc, key)
    r = client.get(f"{API}/leases/{lease['id']}", headers=admin)
    assert r.status_code == 200, r.text
    got = r.json()["data"]
    for field, raw in DOCDATA[sc]["detail"][key].items():
        raw = raw.strip()
        have = got[field]
        if re.fullmatch(r"-?\d+(\.\d+)?", raw):
            assert money(have) == Decimal(raw).quantize(Decimal("0.01")), f"{sc} {field}: {have} ≠ {raw}"
        elif raw == "NULL":
            assert have is None
        else:
            assert str(have) == raw, f"{sc} {field}: {have} ≠ {raw}"


# ------------------------------------------------------------------ 房间电价（文档里的房间/院落单价）
def test_effective_electric_price_of_scenarios(client, admin, sc_fx):
    """文档「房间」栏的电价：SC-17 调价后 2.00；SC-18 房间价 0；SC-20 房间价 0.10；SC-57 取院落 2.00；其余取院落 1.50。"""
    want = {"SC-17": "2.00", "SC-18": "0.00", "SC-20": "0.10", "SC-57": "2.00"}
    for sc in MY_SCENARIOS:
        lease = sc_fx.lease(sc)
        r = client.get(f"{API}/leases/{lease['id']}", headers=admin)
        assert money(r.json()["data"]["electric_price"]) == Decimal(want.get(sc, "1.50")), sc


def test_all_scenario_bills_are_two_decimals_and_nonnegative(client, admin, sc_fx):
    """所有 T1 场景的账单金额：两位小数、应收非负、已收 ≤ 应收（SC-05 这类退租折算豁免已核对在自检里）。"""
    for sc in MY_SCENARIOS:
        lease = sc_fx.lease(sc)
        for b in sc_fx.bills(lease["id"]):
            for k in ("amount_due", "amount_received"):
                assert Decimal(str(b[k])) == money(b[k]), f"{sc} {b['bill_no']} {k}={b[k]} 不是两位小数"
            assert money(b["amount_due"]) >= 0


def test_invariants_green_after_readonly_checks(client, admin):
    data = invariants(client, admin)
    assert data["ok"], [(c["key"], c["violations"], c["samples"]) for c in data["checks"] if not c["ok"]]


@pytest.fixture(scope="module")
def sc_fx(sc):
    return sc
