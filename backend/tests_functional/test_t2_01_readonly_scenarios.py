"""T2-01：只读核对「金额场景数据清单」——期望值**直接从清单文档解析**（docs/testing/金额场景数据清单.md，手算期望，
由种子脚本的期望声明 --emit-doc 生成），与系统接口逐项比对。不从被测接口反推任何期望。

本文件**不改任何业务数据**（唯一的写是临时把宽限天数改成 3，立刻还原）。
必须排在其他 test_t2_* 之前跑：全局汇总（押金台账、工作台 KPI、账龄、收入报表）只在没被改动的种子数据上成立。

2026-10 第二轮：清单按新规则重做（62 个场景；SC-10~15、38、39、46、53、56 换了内容，新增 SC-61/62），
上一轮手抄的期望表全部作废，改为解析文档：每个场景的
  - 「期望：账单」表：合同/类型(押金分房屋与电费)/账期/应缴日/应收/已收/状态/展示状态 + 备注里的 行项目 / meta / 流水；
  - 「期望：电表/水表读数」「期望：水费记录」表与「水费记录：不存在」；
  - 「期望：退租结算响应」：deposit/unpaid_total/overpaid/refund/… 与 offset_bills / manual_offset_bills（来自操作日志）；
  - 「期望：合同详情」「期望：账单数量」「收款流水 paid_at」；
以及第 0 节的全局汇总（押金台账、工作台 KPI、账龄、宽限 3 天、收入报表按月）。

占用场景：全部只读（SC-01~SC-62，本分工可改的是 SC-16~53、55、56、58~62，但这里一律不改）。
"""
import re
from datetime import date
from decimal import Decimal as D
from pathlib import Path

import pytest

from conftest import TODAY
from t2_util import Api, api, checkout_logs, conservation_basic, d2, deposit_line, flows, sapi  # noqa: F401

DOC = Path(__file__).resolve().parents[2] / "docs" / "testing" / "金额场景数据清单.md"


# ================================================================== 文档解析
def _num(x: str):
    x = x.strip()
    if x in ("—", "-", ""):
        return None
    return D(x.replace(",", ""))


def _table_after(body: str, heading: str) -> list[list[str]]:
    """heading 之后第一张 markdown 表格的数据行（去掉表头与分隔行）。"""
    i = body.find(heading)
    if i < 0:
        return []
    rows: list[list[str]] = []
    for line in body[i + len(heading):].split("\n")[1:]:
        if line.startswith("|"):
            rows.append([c.strip() for c in line.strip().strip("|").split("|")])
        elif rows or (line.strip() and not line.startswith("|")):
            if rows or line.strip():
                break
    return rows[2:]


def _parse_note(note: str) -> dict:
    out = {"lines": None, "meta": {}, "flows": None}
    for seg in note.split("；"):
        seg = seg.strip()
        if seg.startswith("行项目 "):
            lines = {}
            for m in re.finditer(r"([a-z_]+) (-?[\d.]+)", seg[4:]):
                lines[m.group(1)] = D(m.group(2))
            out["lines"] = lines
        elif seg.startswith("meta "):
            for m in re.finditer(r"(\w+)=(退还单 id|-?[\d.]+)", seg):
                out["meta"][m.group(1)] = m.group(2)
        elif seg.startswith("流水 "):
            out["flows"] = [(D(m.group(1)), m.group(2), bool(m.group(3)))
                            for m in re.finditer(r"(-?[\d.]+) ([a-z_]+)(\(多缴挪抵\))?", seg[3:])]
    return out


def parse_doc() -> dict:
    text = DOC.read_text(encoding="utf-8")
    out = {}
    for part in re.split(r"^### ", text, flags=re.M)[1:]:
        head, _, body = part.partition("\n")
        m = re.match(r"(SC-\d\d) ", head)
        if not m:
            continue
        body = body.split("\n## ")[0]
        sc = m.group(1)
        info = {"bills": [], "readings": [], "water": [], "water_absent": [], "checkout": None, "offsets": None,
                "manual_offsets": None, "details": {}, "counts": [], "paid_at": []}
        for c in _table_after(body, "**期望：账单**"):
            k, typ, period, due_date, _calc, due, recv, status, note = c
            typ = typ.replace("(作废)", "").replace("（作废）", "").strip()
            line = None
            if "/" in typ:
                typ, line = typ.split("/")
            st = status.split("（")[0].strip()
            eff = re.search(r"展示：(\w+)", status)
            info["bills"].append(dict(k=k, type=typ.strip(), line=line, period=None if period == "-" else period,
                                      due_date=None if due_date == "-" else due_date, due=D(due), recv=D(recv), status=st,
                                      eff=eff.group(1) if eff else None, **_parse_note(note)))
        for c in _table_after(body, "**期望：电表/水表读数**"):
            info["readings"].append(dict(period=c[0], owner=c[1], reading=_num(c[2]), prev=_num(c[3]), usage=_num(c[4]),
                                         price=_num(c[5]), amount=_num(c[6])))
        for c in _table_after(body, "**期望：水费记录**"):
            info["water"].append(dict(period=c[0], k=c[1], adults=_num(c[2]), children=_num(c[3]), adult_price=_num(c[4]),
                                      child_price=_num(c[5]), amount=_num(c[6])))
        for m2 in re.finditer(r"^- 合同 (\w) 的 (\d{4}-\d\d) 水费记录：\*\*不存在\*\*", body, re.M):
            info["water_absent"].append((m2.group(1), m2.group(2)))
        m2 = re.search(r"^\*\*期望：退租结算响应（合同 (\w)[^\n]*?\*\*：([^\n]*)", body, re.M)
        if m2:
            info["checkout"] = (m2.group(1), {k: v for k, v in re.findall(r"`(\w+)`=([-\d.]+)", m2.group(2))})
        m2 = re.search(r"^- `offset_bills`[^：\n]*：([^\n]*)", body, re.M)
        if m2:
            info["offsets"] = [] if m2.group(1).strip() == "空" else [
                (t, D(a)) for t, a in re.findall(r"([a-z_]+) (-?[\d.]+)", m2.group(1))]
        m2 = re.search(r"^- `manual_offset_bills`[^：\n]*：([^\n]*)", body, re.M)
        if m2:
            info["manual_offsets"] = [] if m2.group(1).strip().startswith("空") else [
                (t, D(a)) for t, a in re.findall(r"([a-z_]+) (-?[\d.]+)", m2.group(1))]
        dpos = body.find("**期望：合同详情")
        if dpos >= 0:
            for m2 in re.finditer(r"^- 合同 (\w)：(.*)$", body[dpos:], re.M):
                kv = dict(re.findall(r"`(\w+)`=([\w.\-]+)", m2.group(2)))
                info["details"].setdefault(m2.group(1), {}).update(kv)
        for m2 in re.finditer(r"^- 合同 (\w) 的 `(\w+)` 账单(?:（账期 (\d{4}-\d\d)）)?：\*\*(\d+) 张\*\*。?([^\n]*)", body, re.M):
            info["counts"].append((m2.group(1), m2.group(2), m2.group(3), int(m2.group(4)), "含作废" in m2.group(5)))
        for m2 in re.finditer(r"^- 合同 (\w) 的 (\w+) (\d{4}-\d\d) 收款流水 `paid_at`：`([^`]+)`", body, re.M):
            info["paid_at"].append(m2.groups())
        out[sc] = info
    return out


SCEN = parse_doc()
ALL = sorted(SCEN)


def test_doc_parsed_completely():
    """解析自检：62 个场景都在、每个场景都有账单期望；新规则场景的结算响应 / 抵扣清单都解析到了。"""
    assert len(SCEN) == 62 and ALL[0] == "SC-01" and ALL[-1] == "SC-62"
    assert all(SCEN[s]["bills"] for s in ALL), [s for s in ALL if not SCEN[s]["bills"]]
    assert sum(len(SCEN[s]["bills"]) for s in ALL) > 300
    assert SCEN["SC-12"]["offsets"] == [("compensation", D("300.00")), ("compensation", D("200.00"))]
    assert SCEN["SC-12"]["manual_offsets"] == [("compensation", D("300.00"))]
    assert SCEN["SC-13"]["manual_offsets"] == [("other", D("120.00")), ("electric", D("50.00")), ("water", D("45.00"))]
    assert SCEN["SC-39"]["water_absent"] == [("A", "2026-09")]
    assert SCEN["SC-62"]["paid_at"][0][3] == "2026-09-01 00:30:00"
    assert len([s for s in ALL if SCEN[s]["checkout"]]) >= 25


# ================================================================== 系统侧取数
def _letters(sc, room):
    """合同 key：按起租日排序 A/B/C…（SC-46 同日换租按租客：A 与 C）。"""
    leases = sorted(sc.leases(room), key=lambda x: (x["start_date"], x["id"]))
    keys = ["A", "C"] if room == "SC-46" else ["A", "B", "C", "D"]
    return {keys[i]: l for i, l in enumerate(leases)}


def _bill_matches(e: dict, b: dict, lid_of_refund: dict) -> list[str]:
    """期望行 e 与系统账单 b 是否一致；返回差异（空 = 一致）。"""
    diff = []
    if b["type"] != e["type"]:
        return ["type"]
    if e["line"] and deposit_line(b) != e["line"]:
        return ["line"]
    if e["type"] != "deposit" and b["period"] != e["period"]:
        return ["period"]
    if (d2(b["amount_due"]), d2(b["amount_received"]), b["status"]) != (e["due"], e["recv"], e["status"]):
        return ["amounts"]
    if e["due_date"] and b["due_date"] != e["due_date"]:
        diff.append(f"应缴日 {b['due_date']}≠{e['due_date']}")
    if e["eff"] and b["effective_status"] != e["eff"]:
        diff.append(f"展示状态 {b['effective_status']}≠{e['eff']}")
    if e["lines"] is not None:
        got = {l["code"]: d2(l["amount"]) for l in b["charge_lines"]}
        if got != e["lines"]:
            diff.append(f"行项目 {got}≠{e['lines']}")
    for k, v in e["meta"].items():
        got = (b["detail"] or {}).get(k)
        if v == "退还单 id":
            if got is None or int(got) != lid_of_refund.get(b["lease_id"]):
                diff.append(f"meta {k}={got} 不指向退还单 {lid_of_refund.get(b['lease_id'])}")
        elif got is None or d2(got) != D(v):
            diff.append(f"meta {k}={got}≠{v}")
    return diff


@pytest.mark.parametrize("room", ALL)
def test_bills_match_scenario_doc(api, sc, room):
    """每张账单（含作废）：类型/押金种类/账期/应收/已收/状态 一一对应（多重集合），给了的 应缴日/展示状态/行项目/meta/流水 逐项一致。"""
    exp = SCEN[room]["bills"]
    letters = _letters(sc, room)
    actual = []
    for k, l in letters.items():
        for b in api.bills(l["id"]):
            actual.append((k, b))
    refund_id = {}
    for k, b in actual:
        if b["type"] == "deposit_refund" and b["status"] != "voided":
            refund_id[b["lease_id"]] = b["id"]
    problems = []
    unused = list(actual)
    # 先匹配约束多的行（有流水/行项目/应缴日），避免同形账单被错配
    order = sorted(range(len(exp)), key=lambda i: -(bool(exp[i]["flows"]) + bool(exp[i]["lines"]) + bool(exp[i]["due_date"])))
    for i in order:
        e = exp[i]
        hit = None
        best_diff = None
        for j, (k, b) in enumerate(unused):
            if k != e["k"]:
                continue
            diff = _bill_matches(e, b, refund_id)
            if diff and diff[0] in ("type", "line", "period", "amounts"):
                continue
            if e["flows"] is not None:
                fl = flows(api, b["id"])
                got = sorted((d2(f["amount"]), f["pay_method"]) for f in fl)
                want = sorted((a.quantize(D("0.01")), m) for a, m, _ in e["flows"])
                if got != want:
                    diff = diff + [f"流水 {got}≠{want}"]
                for a, m, ovp in e["flows"]:
                    if ovp and a > 0 and not any(d2(f["amount"]) == a and "多缴" in (f["remark"] or "") for f in fl):
                        diff.append(f"多缴挪抵流水 {a} 备注不含「多缴」")
            if not diff:
                hit = j
                break
            best_diff = best_diff or (b["bill_no"], diff)
        if hit is None:
            problems.append(f"{room} 期望账单没有对上：{e['k']} {e['type']}/{e['line']} {e['period']} 应收{e['due']} 已收{e['recv']} "
                            f"{e['status']}；最接近 {best_diff}")
        else:
            unused.pop(hit)
    for k, b in unused:
        problems.append(f"{room} 多出文档没有的账单：{k} {b['bill_no']} {b['type']} {b['period']} {b['amount_due']}/{b['amount_received']} {b['status']}")
    assert not problems, "\n".join(problems)


@pytest.mark.parametrize("room", [s for s in ALL if SCEN[s]["readings"] or SCEN[s]["water"] or SCEN[s]["water_absent"]])
def test_readings_and_water_fees_match_doc(api, sc, room):
    info = SCEN[room]
    letters = _letters(sc, room)
    room_id = next(iter(letters.values()))["room_id"]
    readings = api.data(api.get("/meter-readings", room_id=room_id, page_size=200))["items"]
    problems = []
    for e in info["readings"]:
        owner = None if e["owner"] == "空置期" else letters[e["owner"]]["id"]
        found = [r for r in readings if r["billing_month"] == e["period"] and r["lease_id"] == owner and d2(r["reading"]) == e["reading"]]
        if len(found) != 1:
            problems.append(f"读数 {e} 找到 {len(found)} 条：{[(r['billing_month'], r['lease_id'], r['reading']) for r in readings]}")
            continue
        r = found[0]
        for k, rk in (("prev", "previous_reading"), ("usage", "usage_amount"), ("price", "unit_price"), ("amount", "amount")):
            got = None if r[rk] is None else d2(r[rk])
            if got != e[k]:
                problems.append(f"读数 {e['period']} {e['owner']} {k}: 实际 {got} ≠ 期望 {e[k]}")
    for e in info["water"]:
        rows = [w for w in api.data(api.get("/water-charges", lease_id=letters[e["k"]]["id"])) if w["billing_month"] == e["period"]]
        if len(rows) != 1:
            problems.append(f"水费 {e} 找到 {len(rows)} 条")
            continue
        w = rows[0]
        for k in ("adults", "children", "adult_price", "child_price", "amount"):
            got = None if w[k] is None else d2(w[k])
            want = None if e[k] is None else d2(e[k])
            if k == "children" and want is None and got == 0 and e["adults"] is not None:
                continue
            if got != want:
                problems.append(f"水费 {e['period']} {k}: 实际 {w[k]} ≠ 期望 {e[k]}")
    for k, p in info["water_absent"]:
        rows = [w for w in api.data(api.get("/water-charges", lease_id=letters[k]["id"])) if w["billing_month"] == p]
        if rows:
            problems.append(f"合同 {k} 的 {p} 水费记录应已删除（D6），实际 {rows}")
    assert not problems, "\n".join(problems)


@pytest.fixture(scope="module")
def logs(api):
    return checkout_logs(api)


@pytest.mark.parametrize("room", [s for s in ALL if SCEN[s]["checkout"]])
def test_checkout_responses_match_doc(api, sc, logs, room):
    """操作日志里的退租结算响应与文档逐字段一致；offset_bills / manual_offset_bills（按抵扣顺序）一致（D3）。"""
    k, exp = SCEN[room]["checkout"]
    lease = _letters(sc, room)[k]
    got = logs.get(lease["lease_no"])
    assert got is not None, f"{room} 合同 {k} 日志里没有退租结算"
    problems = []
    for n, v in exp.items():
        if n == "occupied_days":
            if got[n] != int(v):
                problems.append(f"{n}: 期望 {v} 实际 {got[n]}")
        elif d2(got[n]) != d2(v):
            problems.append(f"{n}: 期望 {v} 实际 {got[n]}")
    if got["refund_bill_pending"] != (d2(exp["refund"]) > 0):
        problems.append(f"refund_bill_pending {got['refund_bill_pending']}")
    if got.get("dry_run") is not False:
        problems.append(f"正式退租的 dry_run 应为 false：{got.get('dry_run')}")
    if SCEN[room]["offsets"] is not None:
        g = [(r["type"], d2(r["amount"])) for r in got["offset_bills"]]
        if g != SCEN[room]["offsets"]:
            problems.append(f"offset_bills {g} ≠ {SCEN[room]['offsets']}")
    if SCEN[room]["manual_offsets"] is not None:
        g = [(r["type"], d2(r["amount"])) for r in got["manual_offset_bills"]]
        if g != SCEN[room]["manual_offsets"]:
            problems.append(f"manual_offset_bills {g} ≠ {SCEN[room]['manual_offsets']}")
        if SCEN[room]["manual_offsets"] and "以下手工账单已从押金中扣除" not in got["note"]:
            problems.append(f"有手工单被扣却没有醒目提示：{got['note']!r}")
    # 抵扣清单里的单号必须真实存在、属于本合同；manual 都是手工类型
    bill_nos = {b["bill_no"]: b for b in api.bills(lease["id"])}
    for r in got.get("offset_bills", []):
        b = bill_nos.get(r["bill_no"])
        if b is None or b["id"] != r["bill_id"]:
            problems.append(f"offset_bills 行 {r} 对不上本合同账单")
    for r in got.get("manual_offset_bills", []):
        if r["type"] in ("rent", "utility"):
            problems.append(f"manual_offset_bills 里出现出账周期单 {r}")
    assert not problems, f"{room}：\n" + "\n".join(problems)


@pytest.mark.parametrize("room", [s for s in ALL if SCEN[s]["details"]])
def test_lease_detail_matches_doc(api, sc, room):
    letters = _letters(sc, room)
    problems = []
    for k, kv in SCEN[room]["details"].items():
        detail = api.lease(letters[k]["id"])
        for f, want in kv.items():
            got = detail[f]
            if want == "None":
                ok = got is None
            elif re.fullmatch(r"-?\d+(\.\d+)?", want):
                ok = got is not None and d2(got) == d2(want)
            else:
                ok = str(got) == want
            if not ok:
                problems.append(f"{room}[{k}].{f}: 期望 {want} 实际 {got}")
    assert not problems, "\n".join(problems)


@pytest.mark.parametrize("room", [s for s in ALL if SCEN[s]["counts"]])
def test_bill_counts_match_doc(api, sc, room):
    letters = _letters(sc, room)
    problems = []
    for k, typ, period, n, incl_voided in SCEN[room]["counts"]:
        bs = [b for b in api.bills(letters[k]["id"]) if b["type"] == typ and (period is None or b["period"] == period)
              and (incl_voided or b["status"] != "voided")]
        if len(bs) != n:
            problems.append(f"{room} 合同 {k} {typ} {period or ''}：期望 {n} 张，实际 {len(bs)} 张")
    assert not problems, "\n".join(problems)


@pytest.mark.parametrize("room", [s for s in ALL if SCEN[s]["paid_at"]])
def test_payment_paid_at_matches_doc(api, sc, room):
    """E2：收款时间按业务时区换算、微秒截断（SC-62）。"""
    letters = _letters(sc, room)
    for k, typ, period, want in SCEN[room]["paid_at"]:
        b = [x for x in api.bills(letters[k]["id"]) if x["type"] == typ and x["period"] == period and x["status"] != "voided"][0]
        got = [f["paid_at"] for f in flows(api, b["id"])]
        assert want in got, f"{room} {typ} {period} 流水 paid_at {got}，期望含 {want}"


# ================================================================== 场景上的补充断言（规则层面，数字仍来自文档）
def test_negative_refund_has_no_refund_bill_and_prompt_note(api, sc, logs):
    """应退为负：不开退款单，note 提示租客另付（CHECKOUT-005）。数字 = 文档里的 −refund。"""
    for room in ("SC-36", "SC-58", "SC-59"):
        k, exp = SCEN[room]["checkout"]
        lease = _letters(sc, room)[k]
        short = (-D(exp["refund"])).quantize(D("0.01"))
        assert short > 0
        assert not [b for b in api.bills(lease["id"]) if b["type"] == "deposit_refund"], f"{room} 不该有退款单"
        note = logs[lease["lease_no"]]["note"]
        assert f"另付 {short}" in note, f"{room} 提示里应含「另付 {short}」，实际：{note!r}"


def test_d4_deduction_bills_point_back_to_refund_bill_and_undo_flows_net_zero(api, sc):
    """SC-14 / SC-15（D4）：追加扣款单 = 赔偿类、detail.refund_bill_id 指回本合同退还单；撤销的扣款单作废、名下流水净额 0。"""
    for room, live_n, voided_n in (("SC-14", 1, 0), ("SC-15", 1, 2)):
        lease = _letters(sc, room)["A"]
        bs = api.bills(lease["id"])
        ref = [b for b in bs if b["type"] == "deposit_refund"][0]
        ded = [b for b in bs if b["type"] == "compensation"]
        assert all(int((b["detail"] or {}).get("refund_bill_id") or 0) == ref["id"] for b in ded), [b["detail"] for b in ded]
        assert len([b for b in ded if b["status"] == "paid"]) == live_n and len([b for b in ded if b["status"] == "voided"]) == voided_n
        for b in ded:
            fl = flows(api, b["id"])
            net = sum((d2(f["amount"]) for f in fl), D("0"))
            assert net == d2(b["amount_received"]), (room, b["bill_no"], fl)
            assert all(f["pay_method"] == "deposit" for f in fl)
        assert "追加扣款" in (ded[0]["remark"] or "")


def test_invoice_status_display(api, sc):
    """展示状态：逾期是读时算的（unpaid/partial 且应缴日已过），不是存储值。"""
    for room in ("SC-26", "SC-36", "SC-54", "SC-31", "SC-32", "SC-53", "SC-62"):
        for l in sc.leases(room):
            for b in api.bills(l["id"]):
                if b["status"] in ("unpaid", "partial") and not b["is_refund"]:
                    due = date.fromisoformat(b["due_date"])
                    want = "overdue" if due < TODAY else b["status"]
                    assert b["effective_status"] == want, f"{room} {b['bill_no']} due={due} status={b['status']} eff={b['effective_status']}"


# ------------------------------------------------------------------ 全局汇总（第 0 节；只在未被改动的种子上成立）
def test_deposit_ledger_matches_doc(api):
    s = api.ledger()
    want = {"collected": "200045734.53", "refunded": "100016448.71", "refunded_overpaid": "2744.64", "applied": "11239.50",
            "holding": "100018046.32", "pending_refund": "411.78", "pending_overpaid": "50000229.88", "unpaid_deposit": "2800.00"}
    got = {k: d2(s[k]) for k in want}
    assert got == {k: D(v) for k, v in want.items()}, got
    assert d2(s["holding"]) == d2(s["collected"]) - d2(s["refunded"]) - d2(s["applied"])


def test_dashboard_kpi_and_aging_match_doc(api):
    dash = api.dash("2026-09")
    k = dash["kpi"]
    assert (d2(k["month_due"]), d2(k["month_received"])) == (D("150044943.01"), D("150026389.17"))
    assert (k["overdue_count"], d2(k["overdue_amount"])) == (42, D("23033.51"))
    assert (d2(k["deposit_refund_pending"]), d2(k["deposit_overpaid_pending"])) == (D("411.78"), D("50000229.88"))
    got = [(b["count"], d2(b["amount"])) for b in dash["aging"]]
    assert got == [(30, D("18533.84")), (6, D("2457.67")), (5, D("1851.00")), (1, D("191.00"))]
    assert sum(c for c, _ in got) == k["overdue_count"]
    assert sum(a for _, a in got) == d2(k["overdue_amount"])
    assert api.data(api.get("/bills", status="overdue", page_size=1))["total"] == k["overdue_count"]
    assert {x: dash["room_status"].get(x) for x in ("rented", "vacant", "booked")} == {"rented": 34, "vacant": 27, "booked": 1}


def test_overdue_with_grace_3_recomputed_then_restored(api):
    """宽限 3 天：逾期 42→40 张、23033.51→21932.51；账龄分桶按文档。改完必须还原为 0。"""
    try:
        r = api.config(overdue_grace_days=3)
        assert r.status_code == 200, r.text
        dash = api.dash("2026-09")
        k = dash["kpi"]
        assert (k["overdue_count"], d2(k["overdue_amount"])) == (40, D("21932.51"))
        got = [(b["count"], d2(b["amount"])) for b in dash["aging"]]
        assert got == [(29, D("17563.84")), (6, D("2487.67")), (5, D("1881.00")), (0, D("0.00"))]
        rows = api.data(api.get("/bills", status="overdue", keyword="SC-54", page_size=50))["items"]
        assert rows == [], "宽限 3 天：SC-54 的 9/28 单（逾期 1 天）不应再算逾期"
    finally:
        r = api.config(overdue_grace_days=0)
        assert r.status_code == 200, r.text
    assert api.dash("2026-09")["kpi"]["overdue_count"] == 42


INCOME = {  # 第 0.3 节：月份 → (due, period_received, received)
    "2025-12": ("1000.00", "1000.00", "1000.00"), "2026-01": ("2000.00", "2000.00", "2000.00"),
    "2026-02": ("1857.14", "1857.14", "1857.14"), "2026-03": ("5645.16", "5645.16", "5645.16"),
    "2026-04": ("5000.00", "5000.00", "5000.00"), "2026-05": ("5850.00", "5850.00", "5000.00"),
    "2026-06": ("14496.00", "14305.00", "14050.00"), "2026-07": ("36081.13", "35470.13", "28105.00"),
    "2026-08": ("47879.79", "46752.12", "40793.69"), "2026-09": ("150044943.01", "150026389.17", "150040817.73"),
}


def test_income_report_by_month_matches_doc(api):
    """收入报表：按账期的 due / period_received（E1：least(已收, 应收)，多缴不重复计）与按到账月的 received（已冲回多缴）。"""
    rows = {r["month"]: r for r in api.data(api.get("/reports/income", months=12))["rows"]}
    bad = []
    for m, (due, pr, rc) in INCOME.items():
        r = rows[m]
        got = (d2(r["due"]), d2(r["period_received"]), d2(r["received"]))
        if got != (D(due), D(pr), D(rc)):
            bad.append(f"{m}: 实际 {got} ≠ 期望 {(due, pr, rc)}")
        if d2(r["rent_received"]) + d2(r["utility_received"]) + d2(r["other_received"]) != d2(r["received"]):
            bad.append(f"{m}: 三桶之和 ≠ received {r}")
    assert not bad, "\n".join(bad)


def test_sc32_aging_bucket_boundaries_by_bill(api, sc):
    """SC-32：逾期 1/30/31/60/61/90/91 天；应缴日=今天、明天不逾期。逐张核对展示状态（宽限 0）。"""
    lease = sc.lease("SC-32")
    expect = {  # 金额 → (应缴日, 是否逾期, 逾期天数)
        "101.00": ("2026-09-28", True, 1), "130.00": ("2026-08-30", True, 30), "131.00": ("2026-08-29", True, 31),
        "160.00": ("2026-07-31", True, 60), "161.00": ("2026-07-30", True, 61), "190.00": ("2026-07-01", True, 90),
        "191.00": ("2026-06-30", True, 91), "100.00": ("2026-09-29", False, 0), "150.00": ("2026-09-30", False, -1),
    }
    seen = 0
    for b in api.bills(lease["id"]):
        if b["type"] != "other":
            continue
        due, over, days = expect[str(d2(b["amount_due"]))]
        assert b["due_date"] == due
        assert (TODAY - date.fromisoformat(due)).days == days
        assert b["effective_status"] == ("overdue" if over else "unpaid"), f"{b['amount_due']}: {b['effective_status']}"
        seen += 1
    assert seen == 9


def test_sc29_backfill_dry_run_lists_only_sc29_and_does_not_write(api, sc):
    lease = sc.lease("SC-29")
    before = len(api.bills(lease["id"]))
    d = api.data(api.post("/system/electric-deposit-backfill", dry_run="true"))
    assert d["dry_run"] is True and d["amount"] == "300.00"
    assert [x["room_no"] for x in d["leases"]] == ["SC-29"], d
    assert d["count"] == 1
    assert len(api.bills(lease["id"])) == before, "dry_run 不得开单"


def test_staff_cannot_refund_void_or_edit_deposit_amounts(sapi, api, sc):
    """权限（ADR-0007）：房管员不能登记退款、不能作废、不能改押金/退款单金额（全部被拒，不产生写入）。
    SC-48 的退款单是部分已退（1000/1125）：D2 后部分已收的单可以改额，所以这里必须被「仅管理员」挡下（403）。"""
    lease = sc.lease("SC-48")
    refund_bill = [b for b in api.bills(lease["id"]) if b["type"] == "deposit_refund"][0]
    before = api.bill(refund_bill["id"])
    for operation in (
        lambda: sapi.refund(refund_bill["id"], "100.00"),
        lambda: sapi.post(f"/bills/{refund_bill['id']}/void"),
        lambda: sapi.put(f"/bills/{refund_bill['id']}", {"amount_due": "1100.00"}),
    ):
        r = operation()
        assert r.status_code == 403 and r.json()["error"] == "admin_required", r.text
        after = api.bill(refund_bill["id"])
        for key in ("amount_due", "amount_received", "status", "payments"):
            assert after[key] == before[key], (key, before[key], after[key])
    lease27 = sc.lease("SC-27")
    dep = [b for b in api.bills(lease27["id"]) if b["type"] == "deposit"][0]
    assert dep["status"] == "unpaid"
    dep_before = api.bill(dep["id"])
    r = sapi.put(f"/bills/{dep['id']}", {"amount_due": "1.00"})
    assert r.status_code == 403
    dep_after = api.bill(dep["id"])
    assert dep_after["amount_due"] == dep_before["amount_due"]
    assert dep_after["amount_received"] == dep_before["amount_received"]
    assert dep_after["status"] == dep_before["status"]
    assert dep_after["payments"] == dep_before["payments"]


def test_staff_can_pay_but_rejected_cases_leave_no_trace(sapi, api, sc):
    """房管员可以收款，但超额收款被拒、状态/流水不变（SC-31 的 9 月单只收了 0.01）。"""
    lease = sc.lease("SC-31")
    sep = [b for b in api.bills(lease["id"]) if b["period"] == "2026-09" and b["type"] == "rent"][0]
    r = sapi.pay(sep["id"], "1000.00")
    assert r.status_code == 400, r.text
    after = api.bill(sep["id"])
    assert d2(after["amount_received"]) == D("0.01") and len(after["payments"]) == 1


def test_readonly_file_left_invariants_green(api):
    inv = api.invariants()
    assert inv["ok"], [c for c in inv["checks"] if not c["ok"]]


def test_all_leases_basic_conservation(api, sc):
    """全部场景的合同：Σin − Σout == Σ账单已收 − Σ退款已退，且每张账单已收 == 自己的流水之和（含 D4 的负数冲回流水）。"""
    ids = []
    for room in ALL:
        ids += [l["id"] for l in sc.leases(room)]
    conservation_basic(api, ids)
