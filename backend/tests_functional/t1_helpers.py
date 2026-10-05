"""T1（租金 / 账期 / 折算 / 水电 / 出账）功能测试的共用小工具。

这个文件**不 import 被测的 domain / services**：折算、应缴日的期望值全部由这里
用 `fractions.Fraction` 精确有理数独立手算（再 HALF_UP 到分），不依赖 Decimal 的上下文精度，
也不从接口输出反推。口径来源：CONTEXT.md「按日折算」、README「账单生成」、
domain/periods.py 的文档字符串（只读规则文字，没有抄代码）、ADR-0002。

2026-10 修复轮之后的规则（第二轮更新）：
- **只有月付**（D1）、**没有固定费用**（D8）：签约默认不传 payment_cycle / fixed_fees；
  需要验证 422 的用例显式传 `cycle=` / `fees=`。出账模型只剩月付综合账单。
- 合同日期 / 账期只允许 2000-01-01 ~ 2099-12-31（U-12/U-13/U-24）：自建合同的年份窗口
  从 2040 年起分配，到 2096 年后**循环复用**（出账是全局动作，但每个用例只断言自己的合同，
  复用同一年份只会让同年份的旧合同顺带被出账，不影响断言）；2097~2099 留给金额上限用例。

占用的数据：
- 场景 SC-01~SC-15、SC-54、SC-57（本代理专属，可改；本轮只读核对）；SC-16~24 只读；
- 自建数据一律用房间号前缀 `T1-`、院落名前缀 `T1-`。
"""
from __future__ import annotations

import calendar
import itertools
import random
import types
from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction

import pytest

API = "/api/v1"
CENT = Decimal("0.01")


# ----------------------------------------------------------------------------------------
# 独立手算：金额（Fraction 精确运算，再 HALF_UP 到分）
# ----------------------------------------------------------------------------------------
def D(v) -> Decimal:
    return Decimal(str(v))


def money(v) -> Decimal:
    """接口返回的 float / str / Decimal → 两位小数的 Decimal（只用于比较）。"""
    return Decimal(str(v)).quantize(CENT)


def round_half_up(x: Fraction) -> Decimal:
    """Fraction（元）→ Decimal（分），四舍五入、0.5 分向远离 0 的方向进。"""
    cents = x * 100
    if cents >= 0:
        n = (cents + Fraction(1, 2)).__floor__()
    else:
        n = -((-cents + Fraction(1, 2)).__floor__())
    return (Decimal(n) / Decimal(100)).quantize(CENT)


def prorate_ref(monthly, occupied: int, days_in_month: int) -> Decimal:
    """月额 × 已住天数 ÷ 当月天数，HALF_UP 到分；住满整月就是月额本身（也量化到分）。"""
    frac = Fraction(D(monthly))
    if occupied >= days_in_month:
        return round_half_up(frac)
    if occupied <= 0:
        return Decimal("0.00")
    return round_half_up(frac * occupied / days_in_month)


# ----------------------------------------------------------------------------------------
# 日期小工具
# ----------------------------------------------------------------------------------------
def dim(y: int, m: int) -> int:
    return calendar.monthrange(y, m)[1]


def eom(y: int, m: int) -> date:
    return date(y, m, dim(y, m))


def add_months(y: int, m: int, n: int) -> tuple[int, int]:
    t = y * 12 + (m - 1) + n
    return t // 12, t % 12 + 1


def per(y: int, m: int) -> str:
    return f"{y:04d}-{m:02d}"


def month_list(start: date, end: date) -> list[tuple[int, int]]:
    out, (y, m) = [], (start.year, start.month)
    while (y, m) <= (end.year, end.month):
        out.append((y, m))
        y, m = add_months(y, m, 1)
    return out


def overlap_days(start: date, end: date, y: int, m: int) -> int:
    s, e = max(start, date(y, m, 1)), min(end, eom(y, m))
    return (e - s).days + 1 if e >= s else 0


def anniversary(start: date, months: int) -> date:
    """start 起满 months 个月的最后一天（如 1/31 起 1 个月 → 2/28 当天前一天...）：
    取「start + months 个月」的同日（不存在则取月末）再减 1 天。"""
    y, m = add_months(start.year, start.month, months)
    d = min(start.day, dim(y, m))
    return date(y, m, d) - timedelta(days=1)


# ----------------------------------------------------------------------------------------
# 出账期望模型（独立于被测代码）
# ----------------------------------------------------------------------------------------
def model_bills(start: date, end: date, rent, pay_day: int = 1) -> list[dict]:
    """给定（月付）合同参数，手算 `POST /bills/generate` 在**合同全部账期**都跑过之后应有的账单。

    规则（只读文档得出）：
    - 只有月付（D1）：每个与租期重叠的月份一张 rent 单 = 当月折算租金；
      折算 = 月额×重叠天数÷当月天数（HALF_UP），整月不折算，0 天/0 元不出单。没有固定费用（D8）。
    - 应缴日 = 账期月的 min(交租日, 当月天数) 日；起租月（起租日晚于 1 号）取 max(应缴日, 起租日)。
    """
    out: list[dict] = []
    for (y, m) in month_list(start, end):
        days = dim(y, m)
        occ = overlap_days(start, end, y, m)
        due = date(y, m, min(pay_day, days))
        if start > date(y, m, 1):
            due = max(due, start)
        rent_m = prorate_ref(rent, occ, days)
        if rent_m > 0:
            out.append({"type": "rent", "period": per(y, m), "amount": rent_m, "due": due, "lines": {"rent": rent_m}})
    return out


# ----------------------------------------------------------------------------------------
# 接口小封装
# ----------------------------------------------------------------------------------------
class Resp:
    """把 TestClient 响应（或被 TestClient 重新抛出的 500 异常）统一成同一形状。"""

    def __init__(self, status: int, body: dict | None, text: str = "", exc: Exception | None = None):
        self.status, self.body, self.text, self.exc = status, body or {}, text, exc

    @property
    def data(self):
        return self.body.get("data")

    @property
    def error(self):
        return self.body.get("error")

    @property
    def message(self):
        return self.body.get("message")

    def __repr__(self):  # pragma: no cover
        return f"<Resp {self.status} {self.error} {self.message or self.text[:200]} {self.exc!r}>"


class Env:
    """一个 session 共用的接口封装 + 夹具式的数据创建（院落/房间/合同）。"""

    _room_seq = itertools.count(1)
    _tenant_seq = itertools.count(1)
    # 每个 pytest 进程一个随机批次号：不重灌复跑（FUNC_SKIP_RESEED=1）时房间号也不与上一轮撞车
    # （Excel 导入按「院落名 + 房间号」匹配房间，同名院落里的同号旧房间会被先匹配到）
    _batch = "".join(random.choice("ABCDEFGHJKLMNPQRSTUVWXYZ") for _ in range(3))

    def __init__(self, client, admin, staff):
        self.c, self.h, self.hs = client, admin, staff
        self._courtyards: dict[str, int] = {}
        self._year = itertools.count(2040)
        # 录过读数/水费的账期：用例结束后统一出一遍账，免得「有金额的读数/水费没有承载账单」
        # 让自检第 6 项报红、污染后面用例的 invariants 断言（出账是幂等的）
        self.pending_periods: set[str] = set()

    # ---- 年份分配：2040~2096 循环（日期上限 2099-12-31；2097~2099 留给金额上限用例）----
    YEAR_FIRST, YEAR_LAST = 2040, 2096

    def next_year(self) -> int:
        n = next(self._year) - 2040
        return self.YEAR_FIRST + n % (self.YEAR_LAST - self.YEAR_FIRST + 1)

    # ---- 基础调用 ----
    def call(self, method: str, path: str, headers=None, **kw) -> Resp:
        if method == "POST" and path in ("/water-charges/batch", "/meter-readings/batch") and isinstance(kw.get("json"), dict):
            self.pending_periods.add(kw["json"].get("period", ""))
        try:
            r = self.c.request(method, API + path, headers=self.h if headers is None else headers, **kw)
        except Exception as e:  # TestClient 默认把 500 当异常重新抛出
            return Resp(500, {"error": f"EXC {type(e).__name__}"}, text=str(e), exc=e)
        try:
            body = r.json()
        except Exception:
            body = {}
        return Resp(r.status_code, body, r.text)

    def get(self, path, **kw):
        return self.call("GET", path, **kw)

    def post(self, path, json=None, **kw):
        return self.call("POST", path, json=json, **kw)

    def put(self, path, json=None, **kw):
        return self.call("PUT", path, json=json, **kw)

    def delete(self, path, **kw):
        return self.call("DELETE", path, **kw)

    def ok(self, method, path, **kw):
        r = self.call(method, path, **kw)
        assert r.status == 200, f"{method} {path} -> {r.status} {r.error} {r.message} {r.text[:300]}"
        return r.data

    # ---- 院落 / 房间 / 合同 ----
    def courtyard(self, key: str = "A", electric: str = "1.50", water: str = "5.00") -> int:
        """按 key 缓存的 T1 专用院落。"""
        if key not in self._courtyards:
            d = self.ok("POST", "/courtyards", json={
                "name": f"T1-院落-{key}", "address": "T1 测试", "electric_price": electric, "water_price": water})
            self._courtyards[key] = d["id"]
        return self._courtyards[key]

    def room(self, rent="1000", courtyard_key="A", electric_price=None, water_price=None, no=None) -> dict:
        body = {"courtyard_id": self.courtyard(courtyard_key), "room_no": no or f"T1-{self._batch}{next(self._room_seq):04d}",
                "rent_price": str(rent)}
        if electric_price is not None:
            body["electric_price"] = str(electric_price)
        if water_price is not None:
            body["water_price"] = str(water_price)
        return self.ok("POST", "/rooms", json=body)

    def lease_req(self, room_id, start, end, rent, *, cycle=None, pay_day=1, fees=None,
                  deposit="0", electric_deposit="0", adults=1, children=0, tenant_id=None, **extra) -> Resp:
        """签约请求。默认**不传** payment_cycle 与 fixed_fees（D1/D8：只有月付、没有固定费用）；
        需要验证拒绝时显式传 `cycle="quarterly"` / `fees=(("网费", "50"),)`（`fees=()` 传空列表）。"""
        body = {
            "room_id": room_id, "start_date": str(start), "end_date": str(end), "rent_price": str(rent),
            "deposit": str(deposit), "electric_deposit": str(electric_deposit),
            "payment_day": pay_day, "adults": adults, "children": children, **extra,
        }
        if cycle is not None:
            body["payment_cycle"] = cycle
        if fees is not None:
            body["fixed_fees"] = [{"name": n, "amount": str(a)} for n, a in fees]
        if tenant_id:
            body["tenant_id"] = tenant_id
        else:
            body["new_tenant"] = {"name": f"T1租客{next(self._tenant_seq)}", "phone": ""}
        return self.post("/leases", json=body)

    def lease(self, start, end, rent, *, room=None, **kw) -> dict:
        """新开一间房并签约，返回合同详情（含 room_id、id）。"""
        room = room or self.room(rent=rent)
        r = self.lease_req(room["id"], start, end, rent, **kw)
        assert r.status == 200, f"签约失败 {r!r}"
        return r.data

    # ---- 账单 ----
    def generate(self, period: str) -> Resp:
        return self.post("/bills/generate", json={"period": period})

    def generate_ok(self, period: str) -> dict:
        r = self.generate(period)
        assert r.status == 200, repr(r)
        return r.data

    def bills(self, lease_id: int, include_voided=False, **params) -> list[dict]:
        d = self.ok("GET", "/bills", params={"lease_id": lease_id, "page_size": 100, **params})
        items = d["items"]
        return items if include_voided else [b for b in items if b["status"] != "voided"]

    def bill_of(self, lease_id: int, type_: str, period: str) -> dict | None:
        found = [b for b in self.bills(lease_id) if b["type"] == type_ and b["period"] == period]
        assert len(found) <= 1, f"lease {lease_id} {type_} {period} 出现 {len(found)} 张"
        return found[0] if found else None

    def bill(self, bill_id: int) -> dict:
        return self.ok("GET", f"/bills/{bill_id}")

    def pay(self, bill_id: int, amount, method="cash", **kw) -> Resp:
        return self.post(f"/bills/{bill_id}/pay", json={"amount": str(amount), "pay_method": method, **kw})

    # ---- 抄表 / 水费 ----
    def reading(self, room_id, value, date_, period=None, meter="electric", lease_id=None) -> Resp:
        self.pending_periods.add(period or str(date_)[:7])
        body = {"room_id": room_id, "meter_type": meter, "reading": str(value), "reading_date": str(date_)}
        if period:
            body["billing_month"] = period
        if lease_id:
            body["lease_id"] = lease_id
        return self.post("/meter-readings", json=body)

    def readings(self, room_id, meter="electric") -> list[dict]:
        d = self.ok("GET", "/meter-readings", params={"room_id": room_id, "meter_type": meter, "page_size": 100})
        return sorted(d["items"], key=lambda r: (r["billing_month"], r["reading_date"], r["id"]))

    def water(self, lease_id, period, **kw) -> Resp:
        self.pending_periods.add(period)
        return self.post("/water-charges/batch", json={"period": period, "items": [{"lease_id": lease_id, **kw}]})

    def water_rec(self, lease_id, period=None) -> dict | None:
        params = {"lease_id": lease_id}
        if period:
            params["period"] = period
        rows = self.ok("GET", "/water-charges", params=params)
        return rows[0] if rows else None

    def set_config(self, **items) -> Resp:
        return self.put("/config", json={"items": {k: str(v) for k, v in items.items()}})

    def invariants(self) -> dict:
        return self.ok("GET", "/system/invariants")

    # ---- 改额 / 续约 / 报表 ----
    def update_bill(self, bill_id: int, headers=None, **body) -> Resp:
        return self.put(f"/bills/{bill_id}", json={k: (str(v) if k == "amount_due" else v) for k, v in body.items()},
                        headers=headers)

    def manual_bill(self, lease_id: int, type_: str, amount, due: str, **kw) -> dict:
        return self.ok("POST", "/bills", json={"lease_id": lease_id, "type": type_, "amount_due": str(amount),
                                              "due_date": due, **kw})

    def renew(self, lease_id: int, end, **kw) -> Resp:
        return self.post(f"/leases/{lease_id}/renew", json={"end_date": str(end), **kw})

    def income_row(self, month: str) -> dict:
        rows = self.ok("GET", "/reports/income", params={"months": 1})["rows"]
        found = [r for r in rows if r["month"] == month]
        assert found, f"收入报表没有 {month} 行：{[r['month'] for r in rows]}"
        return found[0]


@pytest.fixture(scope="session")
def env(client, admin, staff):
    return Env(client, admin, staff)


@pytest.fixture
def settle_pending_bills(env):
    """用例结束后把录过读数/水费的账期各出一遍账（幂等）。需要的文件里 autouse 引用。"""
    yield
    for p in sorted(env.pending_periods):
        env.generate(p)
    env.pending_periods.clear()


def assert_invariants_green(env: Env, where: str = ""):
    data = env.invariants()
    bad = [c for c in data["checks"] if not c["ok"]]
    assert data["ok"], f"{where} 自检不全绿：{[(c['key'], c['violations'], c['samples']) for c in bad]}"


def lines_of(bill: dict) -> dict[str, Decimal]:
    """账单的费用行项目 {code: 金额}（含负数 discount）。"""
    return {ln["code"]: money(ln["amount"]) for ln in bill["charge_lines"]}


def ns(**kw):
    return types.SimpleNamespace(**kw)
