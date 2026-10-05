"""T2（收款/退款/押金/逾期/退租/续约/取消）功能测试的共用小工具。

只给 test_t2_*.py 用；不改 conftest.py。期望值一律由测试自己用 Decimal 手算，
这里的 `prorate` / `fair_rent` 是**独立实现**，不 import app.domain。
"""
import calendar
import itertools
import threading
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

import pytest

from conftest import API, TODAY

D = Decimal
CENT = D("0.01")


def d2(x) -> Decimal:
    """接口返回的 float / 字符串 → 两位小数 Decimal（不会出现 1253.0600000001）。"""
    return D(str(x)).quantize(CENT, rounding=ROUND_HALF_UP)


def q(x) -> Decimal:
    """独立舍入：ROUND_HALF_UP 到分。"""
    return D(x).quantize(CENT, rounding=ROUND_HALF_UP)


def dim(year: int, month: int) -> int:
    return calendar.monthrange(year, month)[1]


def prorate(monthly, occupied: int, days: int) -> Decimal:
    """月额 × 已住天数 ÷ 当月天数，整月（住满）不折算。独立实现。"""
    if occupied >= days:
        return q(D(str(monthly)))
    return q(D(str(monthly)) * occupied / days)


def occupied_days(period_first: date, start: date, end: date) -> tuple[int, int]:
    """账期内 [start, end] 与整月的交集天数，及当月天数。"""
    days = dim(period_first.year, period_first.month)
    last = period_first.replace(day=days)
    lo = max(period_first, start)
    hi = min(last, end)
    return max((hi - lo).days + 1, 0), days


def ym(d: date) -> str:
    return d.strftime("%Y-%m")


def first_of(d: date) -> date:
    return d.replace(day=1)


def month_add(d: date, n: int) -> date:
    y, m = d.year, d.month - 1 + n
    return date(y + m // 12, m % 12 + 1, 1)


class Boom:
    """服务端未捕获异常（TestClient 重新抛出）的替身：status_code=500，便于用例断言「不得 500」。"""

    status_code = 500

    def __init__(self, exc):
        self.exc = exc
        self.text = f"{type(exc).__name__}: {exc}"
        self.request = type("Req", (), {"method": "?", "url": "?"})()

    def json(self):
        return {"code": 500, "message": self.text, "error": "internal_error", "data": None}


class Api:
    """带管理员头的小封装；staff 用 `Api(client, staff)`。"""

    def __init__(self, client, headers):
        self.c, self.h = client, headers

    def req(self, method, path, **kw):
        try:
            return self.c.request(method, f"{API}{path}", headers=self.h, **kw)
        except Exception as e:  # noqa: BLE001  TestClient 会把服务端未捕获异常重新抛出 = 500
            return Boom(e)

    def get(self, path, **params):
        return self.req("GET", path, params=params)

    def post(self, path, body=None, **params):
        return self.req("POST", path, json=body if body is not None else {}, params=params)

    def put(self, path, body):
        return self.req("PUT", path, json=body)

    def data(self, r):
        assert r.status_code == 200, f"{r.request.method} {r.request.url} -> {r.status_code} {r.text}"
        return r.json()["data"]

    # ---- 业务动作 ----
    def bills(self, lease_id: int) -> list[dict]:
        return self.data(self.get("/bills", lease_id=lease_id, page_size=200))["items"]

    def bill(self, bill_id: int) -> dict:
        return self.data(self.get(f"/bills/{bill_id}"))

    def lease(self, lease_id: int) -> dict:
        d = self.data(self.get(f"/leases/{lease_id}"))
        return d

    def pay(self, bill_id, amount, method="cash", **kw):
        return self.post(f"/bills/{bill_id}/pay", {"amount": str(amount), "pay_method": method, **kw})

    def refund(self, bill_id, amount=None, method="cash", **kw):
        body = {"pay_method": method, **kw}
        if amount is not None:
            body["amount"] = str(amount)
        return self.post(f"/bills/{bill_id}/refund", body)

    def pay_ok(self, bill_id, amount, method="cash", **kw) -> dict:
        return self.data(self.pay(bill_id, amount, method, **kw))

    def generate(self, period: str) -> dict:
        return self.data(self.post("/bills/generate", {"period": period}))

    def checkout(self, lease_id, checkout_date=None, **body):
        if checkout_date is not None:
            body["checkout_date"] = str(checkout_date)
        for k in ("compensation",):
            if k in body:
                body[k] = str(body[k])
        return self.post(f"/leases/{lease_id}/checkout", body)

    def checkout_ok(self, lease_id, checkout_date=None, **body) -> dict:
        return self.data(self.checkout(lease_id, checkout_date, **body))

    def manual_bill(self, lease_id, amount, due, type_="other", period=None, remark=None) -> dict:
        body = {"lease_id": lease_id, "type": type_, "amount_due": str(amount), "due_date": str(due)}
        if period:
            body["period"] = period
        if remark:
            body["remark"] = remark
        return self.data(self.post("/bills", body))

    def config(self, **items):
        return self.put("/config", {"items": {k: str(v) for k, v in items.items()}})

    def invariants(self) -> dict:
        return self.data(self.get("/system/invariants"))

    def ledger(self) -> dict:
        return self.data(self.get("/reports/deposit"))["summary"]

    def dash(self, period=None) -> dict:
        return self.data(self.get("/dashboard/stats", **({"period": period} if period else {})))


import uuid

_RUN = uuid.uuid4().hex[:5]  # 每次 pytest 进程一个标记：库里留着上次的 T2 房间时，房间号不撞
def ukey(s: str) -> str:
    """幂等键加运行标记：键在库里全局唯一，库里留着上次的流水时不撞。"""
    return f"{s}-{_RUN}"


_COUNTER = itertools.count(1)
_LOCK = threading.Lock()


def _next() -> int:
    with _LOCK:
        return next(_COUNTER)


def get_courtyard(api: Api, name="T2院", electric_price="1.50") -> int:
    for c in api.data(api.get("/courtyards")):
        if c["name"] == name:
            return c["id"]
    return api.data(api.post("/courtyards", {"name": name, "address": "T2 测试地址", "electric_price": electric_price}))["id"]


def new_room(api: Api, rent="1000", prefix="T2", courtyard_id=None) -> dict:
    n = _next()
    cid = courtyard_id or get_courtyard(api)
    return api.data(api.post("/rooms", {"courtyard_id": cid, "room_no": f"{prefix}-{_RUN}-{n:04d}", "rent_price": str(rent)}))


def new_tenant(api: Api, label="T2") -> dict:
    n = _next()
    return api.data(api.post("/tenants", {"name": f"{label}租客{_RUN}{n:04d}", "phone": f"137{n:08d}"[:11], "gender": 1}))


def new_lease(api: Api, *, rent="1000", start: date, end: date, deposit="0", electric_deposit="0",
              cycle="monthly", payment_day=1, fixed_fees=None, room=None, tenant=None, adults=1, children=0,
              prefix="T2", expect=200):
    """新建房间+租客+合同，返回合同详情 dict（含 id、room_id）。默认电费押金 0（不开单），要默认 300 传 None。"""
    room = room or new_room(api, rent=rent, prefix=prefix)
    tenant = tenant or new_tenant(api, prefix)
    body = {
        "room_id": room["id"], "tenant_id": tenant["id"], "start_date": str(start), "end_date": str(end),
        "rent_price": str(rent), "deposit": str(deposit), "payment_cycle": cycle, "payment_day": payment_day,
        "fixed_fees": fixed_fees or [], "adults": adults, "children": children,
    }
    if electric_deposit is not None:
        body["electric_deposit"] = str(electric_deposit)
    r = api.post("/leases", body)
    if expect != 200:
        assert r.status_code == expect, r.text
        return r
    lease = api.data(r)
    lease["_room"], lease["_tenant"] = room, tenant
    return lease


def bills_of(api: Api, lease_id: int, type_=None, period=None, line=None, include_voided=False) -> list[dict]:
    out = []
    for b in api.bills(lease_id):
        if type_ and b["type"] != type_:
            continue
        if period and b["period"] != period:
            continue
        if not include_voided and b["status"] == "voided":
            continue
        if line:
            keys = set((b.get("detail") or {}).keys())
            if line not in keys:
                continue
        out.append(b)
    return out


def one_bill(api, lease_id, type_, period=None, line=None, include_voided=False) -> dict:
    found = bills_of(api, lease_id, type_, period, line, include_voided)
    assert len(found) == 1, f"lease {lease_id} type={type_} period={period} line={line}: 找到 {len(found)} 张 {[(b['id'], b['status'], b['amount_due']) for b in found]}"
    return found[0]


def deposit_line(b: dict) -> str:
    keys = set((b.get("detail") or {}).keys())
    return "electric_deposit" if "electric_deposit" in keys else "deposit"


def flows(api: Api, bill_id: int) -> list[dict]:
    return api.bill(bill_id)["payments"]


def assert_invariants_green(api: Api, ctx=""):
    inv = api.invariants()
    bad = [(c["key"], c["violations"], c["samples"]) for c in inv["checks"] if not c["ok"]]
    assert not bad, f"{ctx} 自检违规：{bad}"


def conservation_basic(api: Api, lease_ids) -> None:
    """每个合同：Σ流水(in) − Σ流水(out) == Σ非退款账单已收 − Σ退款单已退；
    每张账单：已收 == Σin − Σout（作废单为 0）。"""
    for lid in lease_ids:
        in_sum = out_sum = D("0")
        bill_in = bill_out = D("0")
        for b in api.bills(lid):
            fl = flows(api, b["id"])
            i = sum((d2(f["amount"]) for f in fl if f["direction"] == "in"), D("0"))
            o = sum((d2(f["amount"]) for f in fl if f["direction"] == "out"), D("0"))
            in_sum += i
            out_sum += o
            if b["is_refund"]:
                bill_out += d2(b["amount_received"])
                assert i == 0, f"退款单 {b['bill_no']} 出现 in 流水"
                assert o == d2(b["amount_received"]), f"退款单 {b['bill_no']} 已退 {b['amount_received']} ≠ out 流水 {o}"
            else:
                bill_in += d2(b["amount_received"])
                assert o == 0, f"收款单 {b['bill_no']} 出现 out 流水"
                assert i == d2(b["amount_received"]), f"账单 {b['bill_no']} 已收 {b['amount_received']} ≠ in 流水 {i}"
            if b["status"] == "voided":
                assert d2(b["amount_received"]) == 0
        assert in_sum - out_sum == bill_in - bill_out, f"lease {lid}: Σin−Σout={in_sum - out_sum} ≠ Σ账单已收−Σ退款已退={bill_in - bill_out}"


def real_cash(api: Api, lease_ids) -> tuple[Decimal, Decimal]:
    """(真实现金收入 P, 退款支出 R)：排除 pay_method=deposit 的内部抵扣流水。"""
    p = r = D("0")
    for lid in lease_ids:
        for b in api.bills(lid):
            for f in flows(api, b["id"]):
                amt = d2(f["amount"])
                if f["direction"] == "in" and f["pay_method"] != "deposit":
                    p += amt
                elif f["direction"] == "out":
                    r += amt
    return p, r


def shortfall_and_pending(api: Api, lease_ids, up_to_period: str) -> tuple[Decimal, Decimal]:
    """(退租账期及之前仍未结清的欠缴余额, 退款单待退余额)。"""
    short = pend = D("0")
    for lid in lease_ids:
        for b in api.bills(lid):
            if b["status"] == "voided":
                continue
            rem = d2(b["amount_due"]) - d2(b["amount_received"])
            if b["is_refund"]:
                pend += max(rem, D("0"))
            elif b["type"] != "deposit" and b["status"] in ("unpaid", "partial") and (b["period"] is None or b["period"] <= up_to_period):
                short += max(rem, D("0"))
    return short, pend


def checkout_logs(api: Api) -> dict:
    """lease_no → 退租结算响应（来自操作日志）。"""
    out = {}
    page = 1
    while True:
        d = api.data(api.get("/logs", module="合同", page_size=200, page=page))
        for it in d["items"]:
            if it["action"] == "退租结算":
                out.setdefault(it["detail"]["lease_no"], it["detail"])
        if page * 200 >= d["total"]:
            return out
        page += 1


class RaceResult:
    def __init__(self):
        self.results = []
        self.errors = []


def race(n, fn):
    """n 个线程同时（栅栏对齐）调用 fn(i)，返回 [fn 的返回值 或 异常]。"""
    barrier = threading.Barrier(n)
    out = [None] * n

    def worker(i):
        try:
            barrier.wait(timeout=10)
            out[i] = fn(i)
        except Exception as e:  # noqa: BLE001
            out[i] = e

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=120)
    return out


@pytest.fixture(scope="session")
def api(client, admin):
    return Api(client, admin)


@pytest.fixture(scope="session")
def sapi(client, staff):
    return Api(client, staff)


@pytest.fixture(scope="session")
def sc_api(sc):
    """场景查询器（只读辅助）：sc.lease('SC-xx')."""
    return sc
