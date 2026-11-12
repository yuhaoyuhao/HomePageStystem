"""金额场景数据脚本：专为验证金额逻辑设计的、可复现的场景数据（替代随机演示数据）。

62 个场景（SC-01 …）各占一间独立房间、一位独立租客（月中换租 SC-46 两位），期望金额由业务规则手算得出，
写在本脚本的 expect 声明里（同时是 `--verify` 的断言和 `--emit-doc` 的文档来源），
**不是从系统输出反推**：期望值用本文件里独立的 Decimal 公式（月额×天数÷当月天数、ROUND_HALF_UP）算出，
金额计算不 import 被测的 domain.periods / charges（只取 AMOUNT_KEYS 键名与 bill_kind.deposit_line 给账单归类）。除每张账单、读数、水费、退租结算、押金台账外，
还有全局汇总（工作台 KPI、账龄、押金台账、收入报表、入住率、空置损失）的期望，
由各场景的期望加总得出，并要求「每个场景名下的每一张账单都有手算期望」（覆盖检查）。
完整清单与计算公式见 docs/testing/金额场景数据清单.md（本脚本 `--emit-doc` 生成其主体）。

用法（在 backend 目录；先把 DATABASE_URL 指向测试库，库名必须含 test/seed 这类字样自行把关）：

    export DATABASE_URL='mysql+pymysql://root:root@127.0.0.1:3307/rental_test_seed2?charset=utf8mb4'
    ../.venv/bin/python scripts/seed_scenarios.py --today 2026-09-29 \\
        --reset --confirm-database rental_test_seed2       # 清空业务表后重灌
    ../.venv/bin/python scripts/seed_scenarios.py --today 2026-09-29 --verify   # 对照手算期望核对（只读；
                                                    # 唯一的写：临时把宽限天数改成 3 核对逾期，立刻还原为 0）
    ../.venv/bin/python scripts/seed_scenarios.py --today 2026-09-29 --list     # 场景/合同 id 清单
    ../.venv/bin/python scripts/seed_scenarios.py --today 2026-09-29 --emit-doc scenarios.md [--with-ids]

退出码：0 成功；1 核对有不符；2 拒绝（安全检查未过 / 执行失败）。
核对里标了「已知疑似缺陷」（KNOWN_DEFECTS，文档末「疑似缺陷」）的项按规则写期望，系统不符时记为
xfail、不算失败；系统修好后它会显示为 XPASS，提醒把标记去掉。

业务规则口径（2026-10 修复轮之后）：只有月付、没有固定费用（签约/续约传非月付或固定费 422）；
退租结算不 floor（来源单应收 = 公平值、已收保持原值，多缴记在来源单 detail.overpaid_out）；
退租前手工开的单一起从押金抵扣；部分收款可改额（调高记 surcharge）；押金退还单改低开追加扣款；
补办退租清理后续账期水费/读数；到期未退补续约时超期单改挂到新合同。

安全：
- `--reset` 必须同时给 `--confirm-database <库名>`，且值等于当前连接的实际库名，否则拒绝；
  另外（规格之外的一道闸）库名不含 test/seed/demo/sandbox 之一时也拒绝清空，除非设 SEED_SCENARIOS_ALLOW_ANY_DB=1；
- 不带 `--reset` 时库里已有院落数据就拒绝（不静默叠加），所以连跑两次不带 --reset 的第二次必拒；
- 生产模式（ENV=prod）一律拒绝；
- 任何口令都不进日志：管理员口令取 `ADMIN_INIT_PASSWORD`（没设用 init_db 的内置默认并强制改密），
  房管员 xiaowang 口令取 `SEED_STAFF_PASSWORD`（没设用内置默认）。

造数据方式：整条时间线在**冻结时钟**下按日期顺序回放（domain/clock.FrozenClock），
与真实使用一样「每月 1 日出账、月底抄表、过几天收款、某天退租」。业务动作走真实路由
（进程内 TestClient + 管理员身份覆盖，不经过登录），也就是走 service 层
（lease_creation / generate_bills / payment_service / checkout_settlement / water_fee ……），
不直接 INSERT 任何账单金额。两处例外是**历史遗留形态**，现有接口造不出来：
历史水表读数（SC-23，水表读数接口已退役）与 electric_deposit=NULL 的老合同（SC-29，
走 lease_creation 的 `electric_deposit_unset` 参数）。另有一处非金额的直接写库：把房间的 created_at 回拨到时间线起点
（接口建房间时 created_at 是真实当前时间，会让入住率/空置报表依赖「脚本运行日」）。

场景日期都相对 `--today` 所在月计（M0 = today 所在月，M-1 = 上月 ……）；文档里的具体数字
按 `--today 2026-09-29` 推演，换别的日期出来的是同形态但天数不同的数据，`--verify` 会报不符。
today 必须是当月 28 日及以后（月中退租/收款日都得不晚于 today）；不传 --today 且系统日期
不满足时，自动取最近一个满足条件的日期并提示。
"""
from __future__ import annotations

import argparse
import calendar
import os
import sys
import types
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.deps import get_current_user  # noqa: E402
from app.core.init_db import init_db  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.domain import bill_kind  # noqa: E402
from app.domain import clock as clock_module  # noqa: E402
from app.domain.charges import AMOUNT_KEYS  # noqa: E402
from app.domain.clock import FrozenClock  # noqa: E402
from app.main import app  # noqa: E402
from app.models.models import (  # noqa: E402
    Bill,
    Courtyard,
    Lease,
    MeterReading,
    OperationLog,
    PaymentRecord,
    Room,
    SysUser,
    Tenant,
    WaterCharge,
)
from app.services import lease_creation  # noqa: E402
from app.services.income import split_payment  # noqa: E402  只在核对时调用被测的分桶函数，不用它算期望

EXPECT_TODAY = date(2026, 9, 29)  # 文档与期望数字按这一天推演
ZERO = Decimal("0")

# 同一日内的执行次序：先签约 → 先录的读数/水费 → 出账 → 其余（收款、月底抄表、调整、退租……）
P_SIGN, P_INPUT, P_GEN, P_AFTER = 10, 20, 30, 40

GROUPS = {
    "A": "A. 月付租金：整月、按日折算、舍入",
    "B": "B. 改额（D2）、退租前手工单从押金扣（D3）、押金退还单改额（D4）",
    "C": "C. 水电：读数、水费按人计、减免",
    "D": "D. 押金与电费押金、续约",
    "E": "E. 收款、逾期、手工单",
    "F": "F. 退租结算与取消",
    "G": "G. 金额边界",
}


class SeedError(RuntimeError):
    pass


# ======================================================================================
# 独立的手算口径（只用于生成期望值：月额 × 已住天数 ÷ 当月天数，四舍五入到分）
# 刻意不 import app.domain.periods / charges：期望必须独立于被测代码
# ======================================================================================
def q(x) -> Decimal:
    return Decimal(str(x)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def pr(monthly, days: int, dim: int) -> Decimal:
    """按日折算：住满整月不折算，否则 月额×天数÷当月天数 四舍五入。"""
    if days >= dim:
        return q(monthly)
    return q(Decimal(str(monthly)) * days / dim)


def D(dec) -> Decimal:
    return Decimal(str(dec))


# ======================================================================================
# 日期锚点
# ======================================================================================
class Cal:
    """相对 today 所在月的日期：M(0, 15) = 本月 15 日，M(-1, 31) = 上月 31 日（月末钳位）。"""

    today: date = EXPECT_TODAY

    @classmethod
    def m(cls, offset: int, day: int = 1) -> date:
        total = cls.today.year * 12 + (cls.today.month - 1) + offset
        y, mo = total // 12, total % 12 + 1
        return date(y, mo, min(day, calendar.monthrange(y, mo)[1]))

    @classmethod
    def period(cls, offset: int) -> str:
        d = cls.m(offset)
        return f"{d.year:04d}-{d.month:02d}"


def M(offset: int, day: int = 1) -> date:
    return Cal.m(offset, day)


def P(offset: int) -> str:
    return Cal.period(offset)


def year_end(start: date) -> date:
    """起租日起满一年的最后一天（次年同日的前一天）。"""
    y = start.year + 1
    return date(y, start.month, min(start.day, calendar.monthrange(y, start.month)[1])) - timedelta(days=1)


def shift_year(d: date, n: int = 1) -> date:
    y = d.year + n
    return date(y, d.month, min(d.day, calendar.monthrange(y, d.month)[1]))


def iso(d: date) -> str:
    return d.isoformat()


# ======================================================================================
# 声明式场景
# ======================================================================================
@dataclass
class Step:
    when: date
    phase: int
    seq: int
    sc: "Scenario | None"
    desc: str
    fn: Callable
    key: tuple | None = None  # 全局去重键（出账）


@dataclass
class Exp:
    """一条期望。kind: bill / lease / count / meter / water / checkout / room / backfill / config。"""

    kind: str
    args: dict
    formula: str = ""
    note: str = ""
    known: str | None = None  # 已知疑似缺陷编号（见 KNOWN_DEFECTS）：系统不符时记 xfail，不算失败


# 已知疑似缺陷：期望按规则写，系统输出与之不符的核对项记 xfail（详见文档末「疑似缺陷」）。
# D-03、D-04 已在修复轮 G1 修掉，核对项上的标记已去掉，这里只留描述备查
KNOWN_DEFECTS = {
    "D-03": "同日换租那天在空置报表里被两份合同各算一天占用（在住天数多 1、空置与空置损失少算）",
    "D-04": "多缴来源单（已收 > 公平应收）的到账月分桶：按「已收÷应收」放大各行再把多缴整笔冲在租金桶，水电桶被高估",
}
# 空置报表核对项上的已知缺陷（房间号 → 缺陷编号）。D-03（同日换租的 SC-46）已在修复轮 G1 修掉，标记去掉
KNOWN_VACANCY: dict[str, str] = {}
# 押金退还单 id 的占位：x_bill(meta={"refund_bill_id": REFUND_BILL}) 在核对时换成该合同的退还单 id
REFUND_BILL = "<refund_bill_id>"

_DEFAULT = object()
STEPS: list[Step] = []
MISSING_DUE: list[str] = []
PAY_EVENTS: list[tuple] = []  # (日期, 账单类型, 金额)：手工收款事件，给「按到账月」的收入汇总期望用
SCENARIOS: list["Scenario"] = []
_seq = [0]


def _add_step(when, phase, sc, desc, fn, key=None):
    _seq[0] += 1
    STEPS.append(Step(when, phase, _seq[0], sc, desc, fn, key))


def global_gen(on: date, period: str, phase: int = P_GEN) -> None:
    """全局出账：对当时所有合同生效，幂等；同一天同一账期只回放一次。"""

    def run(c: "Ctx", s):
        c.call("POST", "/bills/generate", json={"period": period})

    _add_step(on, phase, None, f"出账 {period}", run, key=("gen", on, period))


class Scenario:
    def __init__(self, no: str, title: str, group: str, one: str, room_end: str = "rented"):
        self.no, self.title, self.group, self.one = no, title, group, one
        self.room_end = room_end  # 回放结束后（today）房间应处的状态
        self.checkout_dates: dict[str, date] = {}
        # 占用区间（报表期望用）：合同 key → [起租日, 占用到哪天 | None=仍在住]；lease_end = 合同约定结束日
        self.intervals: dict[str, list] = {}
        self.lease_end: dict[str, date] = {}
        self.room_spec: dict = {}
        self.tenant_keys: list[str] = ["T"]
        self.room_id: int | None = None
        self.tenant_ids: dict[str, int] = {}
        self.leases: dict[str, int] = {}
        self.vars: dict = {}
        self.rules: list[str] = []
        self.blackbox: list[str] = []
        self.notes: list[str] = []
        self.expects: list[Exp] = []
        self.doc_steps: list[tuple[date, int, str]] = []
        SCENARIOS.append(self)

    # ---------- 基础 ----------
    @property
    def room_no(self) -> str:
        return self.no

    def tenant_name(self, key: str = "T") -> str:
        return f"{self.no}租客" if key == "T" else f"{self.no}租客{key}"

    def room(self, rent, courtyard: int = 1, electric_price=None, water_price=None) -> "Scenario":
        self.room_spec = dict(rent=D(rent), courtyard=courtyard, electric_price=electric_price, water_price=water_price)
        return self

    def tenants(self, *keys: str) -> "Scenario":
        self.tenant_keys = list(keys)
        return self

    def rule(self, *items: str) -> "Scenario":
        self.rules += list(items)
        return self

    def bb(self, *items: str) -> "Scenario":
        self.blackbox += list(items)
        return self

    def note(self, *items: str) -> "Scenario":
        self.notes += list(items)
        return self

    def step(self, when: date, phase: int, desc: str, fn: Callable, key=None) -> None:
        self.doc_steps.append((when, phase, desc))
        _add_step(when, phase, self, desc, fn, key)

    def lid(self, key: str) -> int:
        if key not in self.leases:
            raise SeedError(f"{self.no} 的合同 {key} 还没创建")
        return self.leases[key]

    # ---------- 动作 ----------
    def sign(self, key, on: date, start: date, end: date, rent, *, deposit=0, e_dep=_DEFAULT,
             adults=1, children=0, tenant="T", payday=1, remark=None, desc=None, phase=P_SIGN) -> None:
        """签约（只有月付、没有固定费用：D1 / D8）。phase=P_AFTER 用于「同一天先退租再签」的同日换租。"""
        rent_d, dep_d = D(rent), D(deposit)
        self.intervals[key] = [start, None]
        self.lease_end[key] = end
        e_txt = "电费押金取系统默认 300" if (e_dep is _DEFAULT or e_dep is None) else f"电费押金 {e_dep}"
        text_ = desc or (
            f"签约 {key}（租客 {self.tenant_name(tenant)}）：{iso(start)} ~ {iso(end)}，"
            f"月租 {rent_d}，月付，押金 {dep_d}，{e_txt}"
        )

        def run(c: "Ctx", s: Scenario):
            body = {
                "room_id": s.room_id, "tenant_id": s.tenant_ids[tenant],
                "start_date": iso(start), "end_date": iso(end), "rent_price": str(rent_d),
                "deposit": str(dep_d), "payment_cycle": "monthly", "payment_day": payday,
                "adults": adults, "children": children, "remark": remark or f"[{s.no}] {s.title}",
            }
            if e_dep is not _DEFAULT and e_dep is not None:
                body["electric_deposit"] = str(D(e_dep))
            s.leases[key] = c.call("POST", "/leases", json=body)["id"]

        self.step(on, phase, text_, run)

    def reject_sign(self, on: date, start: date, end: date, rent, *, expect: int, code: str | None = None, extra=None,
                    tenant="T", desc: str = "") -> None:
        """一次预期被拒的签约（不落库）：extra 覆盖/追加请求体字段（payment_cycle、fixed_fees 等）。"""

        def run(c: "Ctx", s: Scenario):
            body = {
                "room_id": s.room_id, "tenant_id": s.tenant_ids[tenant],
                "start_date": iso(start), "end_date": end if isinstance(end, str) else iso(end), "rent_price": str(D(rent)),
                "deposit": "0", "electric_deposit": "0", "payment_cycle": "monthly", "payment_day": 1,
                "adults": 1, "children": 0, "remark": f"[{s.no}] 预期被拒的签约",
            }
            body.update(extra or {})
            c.call("POST", "/leases", json=body, expect=expect, code=code)

        self.step(on, P_AFTER, desc + f"。预期被拒：HTTP {expect}" + (f" {code}" if code else ""), run)

    def reject_renew(self, on: date, lease: str, end: date, *, expect: int, code: str | None = None, extra=None,
                     desc: str = "") -> None:
        def run(c: "Ctx", s: Scenario):
            body = {"end_date": iso(end)}
            body.update(extra or {})
            c.call("POST", f"/leases/{s.lid(lease)}/renew", json=body, expect=expect, code=code)

        self.step(on, P_AFTER, desc + f"。预期被拒：HTTP {expect}" + (f" {code}" if code else ""), run)

    def sign_legacy(self, key, on: date, start: date, end: date, rent, *, deposit=0, desc=None) -> None:
        """老合同：electric_deposit = NULL（功能上线前签的、尚未约定电费押金）。

        页面接口造不出这种合同，走 lease_creation.create_lease 的 electric_deposit_unset。
        """
        rent_d, dep_d = D(rent), D(deposit)
        self.intervals[key] = [start, None]
        self.lease_end[key] = end

        def run(c: "Ctx", s: Scenario):
            with SessionLocal() as db:
                lease = lease_creation.create_lease(
                    db, room=db.get(Room, s.room_id), tenant=db.get(Tenant, s.tenant_ids["T"]),
                    start_date=start, end_date=end, rent_price=rent_d, deposit=dep_d,
                    electric_deposit_unset=True, remark=f"[{s.no}] {s.title}",
                )
                db.commit()
                s.leases[key] = lease.id

        self.step(on, P_SIGN, desc or (f"签约 {key}（老合同，电费押金 NULL = 上线前未约定）：{iso(start)} ~ {iso(end)}，"
                                      f"月租 {rent_d}，押金 {dep_d}（service 层 electric_deposit_unset）"), run)

    def gen(self, on: date, period: str, desc: str | None = None, phase: int = P_GEN) -> None:
        self.doc_steps.append((on, phase, desc or f"出账 {period}（全局出账，幂等）"))
        global_gen(on, period, phase)

    def pay(self, on: date, lease: str, amount, *, type="rent", period=None, line=None, due=None, method="cash",
            key=None, replay=False, desc=None, expect_error=None, phase=P_AFTER, full=False,
            paid_at: str | None = None, booked_on: date | None = None) -> None:
        """登记收款。full=True：实际收「该账单当前剩余应缴」，amount 只是 today=2026-09-29 下的期望值
        （折算金额依赖当月天数，换日期时不能写死）。

        paid_at：客户端指定收款时间（ISO 字符串，可带时区），booked_on 是按规则换算后流水应落的日期
        （到账月收入按它归月）；不传 paid_at 时流水时间 = 回放当天的冻结时钟。"""
        amount_d = D(amount)
        what = {"rent": "租金", "deposit": "押金", "utility": "水电杂费单", "compensation": "赔偿单", "other": "其他费用单",
                "water": "手工水费单", "electric": "手工电费单"}.get(type, type)
        if line == "electric_deposit":
            what = "电费押金"
        label = desc or (f"收款：{what}{(' ' + period) if period else ''} {q(amount_d)}（{ {'cash': '现金', 'wechat': '微信', 'alipay': '支付宝', 'bank': '银行转账'}[method] }）"
                         + (f"，幂等键 {key}" if key else "") + ("，随后用同一幂等键重放一次" if replay else "")
                         + (f"，paid_at={paid_at}" if paid_at else "")
                         + (f"。预期被拒：{expect_error}" if expect_error else ""))

        if not expect_error:
            PAY_EVENTS.append((booked_on or on, type, amount_d))

        def run(c: "Ctx", s: Scenario):
            bill = c.bill(s, lease, type=type, period=period, line=line, due_date=due)
            pay_amount = amount_d
            if full:
                with SessionLocal() as db:
                    b = db.get(Bill, bill)
                    pay_amount = q(Decimal(b.amount_due) - Decimal(b.amount_received))
            body = {"amount": str(pay_amount), "pay_method": method}
            if key:
                body["idempotency_key"] = key
            if paid_at:
                body["paid_at"] = paid_at
            if expect_error:
                c.call("POST", f"/bills/{bill}/pay", json=body, expect=400, code=expect_error)
                return
            data = c.call("POST", f"/bills/{bill}/pay", json=body)
            if replay:
                again = c.call("POST", f"/bills/{bill}/pay", json=body)
                if not again.get("duplicated"):
                    raise SeedError(f"{s.no} 幂等键重放没有命中（应返回 duplicated）")
            return data

        self.step(on, phase, label, run)

    def refund(self, on: date, lease: str, amount=None, *, key=None, replay=False, method="cash", desc=None) -> None:
        label = desc or ("登记退款（管理员）：" + (f"{D(amount)}" if amount is not None else "全额待退")
                         + (f"，幂等键 {key}，随后重放一次" if replay else ""))

        def run(c: "Ctx", s: Scenario):
            bill = c.bill(s, lease, type="deposit_refund")
            body = {"pay_method": method}
            if amount is not None:
                body["amount"] = str(D(amount))
            if key:
                body["idempotency_key"] = key
            c.call("POST", f"/bills/{bill}/refund", json=body)
            if replay:
                again = c.call("POST", f"/bills/{bill}/refund", json=body)
                if not again.get("duplicated"):
                    raise SeedError(f"{s.no} 退款幂等重放没有命中")

        self.step(on, P_AFTER, label, run)

    def reading(self, on: date, value, *, desc=None, phase=P_AFTER, meter="electric") -> None:
        label = desc or f"抄电表：{value}（读数日 {iso(on)}，账期 {on.year:04d}-{on.month:02d}）"

        def run(c: "Ctx", s: Scenario):
            c.call("POST", "/meter-readings", json={
                "room_id": s.room_id, "meter_type": meter, "reading": str(D(value)), "reading_date": iso(on),
            })

        self.step(on, phase, label, run)

    def reading_fix(self, on: date, period: str, value, *, desc=None, expect_error=None) -> None:
        label = desc or (f"改 {period} 电表读数为 {value}" + (f"。预期被拒：{expect_error}" if expect_error else ""))

        def run(c: "Ctx", s: Scenario):
            with SessionLocal() as db:
                rid = db.query(MeterReading.id).filter(
                    MeterReading.room_id == s.room_id, MeterReading.billing_month == period,
                    MeterReading.meter_type == "electric", MeterReading.lease_id.isnot(None),
                ).order_by(MeterReading.id.desc()).first()[0]
            if expect_error:
                c.call("PUT", f"/meter-readings/{rid}", json={"reading": str(D(value))}, expect=400, code=expect_error)
            else:
                c.call("PUT", f"/meter-readings/{rid}", json={"reading": str(D(value))})

        self.step(on, P_AFTER, label, run)

    def water(self, on: date, period: str, lease: str, *, adults=None, children=None, amount=None, desc=None,
              phase=P_INPUT) -> None:
        if amount is not None:
            how = f"直接填金额 {D(amount)}"
        else:
            how = f"大人 {adults}" + (f"、小孩 {children}" if children is not None else "")
        label = desc or f"录水费 {period}：{how}"

        def run(c: "Ctx", s: Scenario):
            item = {"lease_id": s.lid(lease)}
            if adults is not None:
                item["adults"] = adults
            if children is not None:
                item["children"] = children
            if amount is not None:
                item["amount"] = str(D(amount))
            data = c.call("POST", "/water-charges/batch", json={"period": period, "items": [item]})
            if data["errors"]:
                raise SeedError(f"{s.no} 录水费失败：{data['errors']}")

        self.step(on, phase, label, run)

    def water_fix(self, on: date, period: str, lease: str, *, adults, expect_error, desc=None) -> None:
        def run(c: "Ctx", s: Scenario):
            with SessionLocal() as db:
                wid = db.query(WaterCharge.id).filter(
                    WaterCharge.lease_id == s.lid(lease), WaterCharge.billing_month == period
                ).first()[0]
            c.call("PUT", f"/water-charges/{wid}", json={"adults": adults}, expect=400, code=expect_error)

        self.step(on, P_AFTER, desc or f"改 {period} 水费为大人 {adults} 人。预期被拒：{expect_error}", run)

    def checkout(self, on: date, lease: str, *, compensation=None, electric_reading=None, water_adults=None,
                 water_children=None, water_amount=None, remark=None, desc=None, run_on: date | None = None,
                 preview: bool = False) -> None:
        """退租结算。on = 退租日；run_on = 实际办理那天（补办退租：办理日晚于退租日，默认同一天）。
        preview=True：先用同一 body 调一次 `?dry_run=true` 预览，再正式退租，两次结果存进 vars 供核对。"""
        parts = []
        if electric_reading is not None:
            parts.append(f"电表终读 {electric_reading}")
        if water_adults is not None:
            parts.append(f"水费按人数 大人 {water_adults}" + (f"、小孩 {water_children}" if water_children is not None else ""))
        if water_amount is not None:
            parts.append(f"水费直接填金额 {D(water_amount)}")
        if compensation is not None:
            parts.append(f"赔偿 {D(compensation)}")
        label = desc or (f"退租结算（{iso(on)}）" + ("：" + "，".join(parts) if parts else "：不带终读、不带赔偿"))
        if run_on is not None and run_on != on and not desc:
            label = f"{iso(run_on)} 补办退租，退租日 {iso(on)}" + ("：" + "，".join(parts) if parts else "：不带终读、不带赔偿")
        if preview and not desc:
            label = "先 `?dry_run=true` 预览、再正式" + label
        self.checkout_dates[lease] = on
        self.intervals[lease][1] = on

        def run(c: "Ctx", s: Scenario):
            body: dict = {"checkout_date": iso(on)}
            if compensation is not None:
                body["compensation"] = str(D(compensation))
            if electric_reading is not None:
                body["electric_reading"] = str(D(electric_reading))
            if water_adults is not None:
                body["water_adults"] = water_adults
            if water_children is not None:
                body["water_children"] = water_children
            if water_amount is not None:
                body["water_amount"] = str(D(water_amount))
            if remark:
                body["remark"] = remark
            if preview:
                s.vars.setdefault("preview", {})[lease] = c.call(
                    "POST", f"/leases/{s.lid(lease)}/checkout", json=body, params={"dry_run": "true"})
            result = c.call("POST", f"/leases/{s.lid(lease)}/checkout", json=body)
            s.vars.setdefault("checkout", {})[lease] = result

        self.step(run_on or on, P_AFTER, label, run)

    def renew(self, on: date, lease: str, newkey: str, end: date, *, rent=None, deposit=None, e_dep=None, desc=None) -> None:
        a_end = self.lease_end[lease]
        if self.intervals[lease][1] is None:
            self.intervals[lease][1] = a_end  # 续约后原合同收口，占用到原结束日
        self.intervals[newkey] = [a_end + timedelta(days=1), None]
        self.lease_end[newkey] = end
        label = desc or (f"续约 {lease} → {newkey}：新合同到 {iso(end)}"
                         + (f"，月租 {D(rent)}" if rent is not None else "")
                         + (f"，押金 {D(deposit)}" if deposit is not None else "")
                         + (f"，电费押金 {D(e_dep)}" if e_dep is not None else ""))

        def run(c: "Ctx", s: Scenario):
            body = {"end_date": iso(end)}
            if rent is not None:
                body["rent_price"] = str(D(rent))
            if deposit is not None:
                body["deposit"] = str(D(deposit))
            if e_dep is not None:
                body["electric_deposit"] = str(D(e_dep))
            s.leases[newkey] = c.call("POST", f"/leases/{s.lid(lease)}/renew", json=body)["id"]

        self.step(on, P_AFTER, label, run)

    def cancel(self, on: date, lease: str, desc=None) -> None:
        self.intervals[lease][1] = self.intervals[lease][0] - timedelta(days=1)  # 从未入住
        self.step(on, P_AFTER, desc or f"取消待生效合同 {lease}",
                  lambda c, s: c.call("POST", f"/leases/{s.lid(lease)}/cancel"))

    def manual_bill(self, on: date, lease: str, type: str, amount, due: date, *, remark=None, desc=None) -> None:
        label = desc or f"手工开单：{ {'compensation': '赔偿', 'other': '其他', 'water': '水费', 'electric': '电费'}.get(type, type) } {D(amount)}，应缴日 {iso(due)}" + (f"（{remark}）" if remark else "")

        def run(c: "Ctx", s: Scenario):
            c.call("POST", "/bills", json={
                "lease_id": s.lid(lease), "type": type, "amount_due": str(D(amount)), "due_date": iso(due),
                "remark": remark,
            })

        self.step(on, P_AFTER, label, run)

    def adjust_bill(self, on: date, lease: str, new_amount, *, type="rent", period=None, due=None, desc=None,
                    expect_error=None) -> None:
        """PUT /bills/{id} 改应收（D2：部分收款后也能改，不得低于已收；调低记 discount、调高记 surcharge）。
        type="deposit_refund" 时是管理员改押金退还单（D4：改低开追加扣款，改高后进先出撤销）。"""
        label = desc or (f"手工调整{('账期 ' + period + ' ') if period else ''}账单金额为 {D(new_amount)}"
                         + (f"。预期被拒：{expect_error}" if expect_error else ""))

        def run(c: "Ctx", s: Scenario):
            bill = c.bill(s, lease, type=type, period=period, due_date=due)
            if expect_error:
                c.call("PUT", f"/bills/{bill}", json={"amount_due": str(D(new_amount))}, expect=400, code=expect_error)
            else:
                c.call("PUT", f"/bills/{bill}", json={"amount_due": str(D(new_amount))})

        self.step(on, P_AFTER, label, run)

    def void_bill(self, on: date, lease: str, *, type="other", period=None, due=None, desc=None, expect_error=None) -> None:
        label = desc or (f"作废账单（{type} 应缴日 {iso(due) if due else '-'}）" + (f"。预期被拒：{expect_error}" if expect_error else ""))

        def run(c: "Ctx", s: Scenario):
            bill = c.bill(s, lease, type=type, period=period, due_date=due)
            if expect_error:
                c.call("POST", f"/bills/{bill}/void", expect=400, code=expect_error)
            else:
                c.call("POST", f"/bills/{bill}/void")

        self.step(on, P_AFTER, label, run)

    def custom(self, on: date, phase: int, desc: str, fn: Callable) -> None:
        self.step(on, phase, desc, fn)

    # ---------- 期望 ----------
    def x_bill(self, lease: str, type: str, period, due, recv, status: str, *, f: str = "", line=None, due_date=None,
               voided=False, lines=None, eff=None, pays=None, meta=None, note: str = "", by_amount=False,
               known: str | None = None) -> None:
        """一张账单的期望。pays = [(金额, 方向, 方式, *标记)]：标记 "ovp" = 多缴挪抵流水（不是押金、不计新收入），
        标记里的 date = 这笔押金抵扣流水的日期（默认取退租日；退租后追加扣款取改额那天）。
        by_amount=True：同合同同类型同账期有多张（应退拆单）时按应收金额区分。"""
        if due_date is None and status in ("unpaid", "partial") and not voided and type in ("rent", "utility") and period:
            # 本脚本所有合同交租日 payment_day=1，整月账单的应缴日就是账期 1 日
            due_date = date(int(period[:4]), int(period[5:7]), 1)
        if period is None and type in ("other", "compensation", "water", "electric", "gas") and due_date is not None:
            period = f"{due_date.year:04d}-{due_date.month:02d}"  # 手工单账期默认 = 应缴日所在月
        if status in ("unpaid", "partial") and not voided and due_date is None:
            MISSING_DUE.append(f"{self.no} {lease} {type} {period}")
        self.expects.append(Exp("bill", dict(
            lease=lease, type=type, period=period, due=q(due), recv=q(recv), status=status, line=line,
            due_date=due_date, voided=voided, lines=({k: q(v) for k, v in lines.items()} if lines else None),
            eff=eff, pays=([(q(x[0]), x[1], x[2], *(x[3:])) for x in pays] if pays else None), meta=meta,
            amount=q(due) if by_amount else None,
        ), f, note, known))

    def x_dep(self, lease: str, amount, *, line="deposit", f: str = "") -> None:
        """一张已收齐的押金单（应收 = 已收 = amount）。"""
        what = "电费押金" if line == "electric_deposit" else "房屋押金"
        self.x_bill(lease, "deposit", None, amount, amount, "paid", line=line, f=f or f"{what} {q(amount)} 已收齐")

    def x_rents(self, lease: str, periods: list, amount, *, f: str = "", lines=None) -> None:
        """若干张已收齐的整月租金单（应收 = 已收 = amount）。"""
        for p in periods:
            self.x_bill(lease, "rent", p, amount, amount, "paid", f=f or f"整月租金 {q(amount)}，已收齐", lines=lines or {"rent": amount})

    def x_lease(self, lease: str, f: str = "", note: str = "", **fields) -> None:
        self.expects.append(Exp("lease", dict(lease=lease, fields=fields), f, note))

    def x_count(self, lease: str, type: str, n: int, *, period=None, f: str = "", include_voided=False, line=None) -> None:
        self.expects.append(Exp("count", dict(lease=lease, type=type, n=n, period=period, include_voided=include_voided, line=line), f))

    def x_meter(self, period: str, *, lease=None, reading, prev, usage, price, amount, f: str = "", meter="electric") -> None:
        self.expects.append(Exp("meter", dict(
            period=period, lease=lease, meter=meter, reading=D(reading),
            prev=None if prev is None else D(prev), usage=None if usage is None else D(usage),
            price=q(price), amount=None if amount is None else q(amount),
        ), f))

    def x_water(self, period: str, lease: str, *, adults, children, adult_price, child_price, amount, f: str = "") -> None:
        self.expects.append(Exp("water", dict(
            period=period, lease=lease, adults=adults, children=children,
            adult_price=None if adult_price is None else q(adult_price),
            child_price=None if child_price is None else q(child_price), amount=q(amount),
        ), f))

    def x_checkout(self, lease: str, f: str = "", note: str = "", *, manual=None, offsets=None, **fields) -> None:
        """退租结算响应里的字段（取自操作日志里留的结算结果）。

        manual / offsets：`manual_offset_bills` / `offset_bills` 的期望，[(账单类型, 抵扣额), …]，按响应顺序；
        None 表示不核对（manual=[] 表示必须为空）。"""
        self.expects.append(Exp("checkout", dict(
            lease=lease, fields={k: (q(v) if not isinstance(v, int) else v) for k, v in fields.items()},
            manual=None if manual is None else [(t, q(a)) for t, a in manual],
            offsets=None if offsets is None else [(t, q(a)) for t, a in offsets],
        ), f, note))

    def x_preview(self, lease: str, f: str = "") -> None:
        """退租预览（dry_run）与随后正式退租的结果一致（金额、抵扣清单、单号）。只在灌库的同一进程里能核对。"""
        self.expects.append(Exp("preview", dict(lease=lease), f))

    def x_bucket(self, lease: str, type: str, period, *, rent, utility, other, due_date=None, returned=0,
                 f: str = "", known: str | None = None) -> None:
        """这张账单的收款计入收入报表三桶（租金/水电/其他）的期望。核对时把这张单的每笔收入流水
        （不含多缴挪抵）交给系统的分桶函数求和，再从租金桶减去 returned（这张单随押金退还单退回的多缴——
        报表在退租账期把退回的多缴整笔冲在租金桶）。容差 = 每笔流水 0.01（逐笔舍入）。"""
        self.expects.append(Exp("bucket", dict(lease=lease, type=type, period=period, due_date=due_date,
                                               want=(q(rent), q(utility), q(other)), returned=q(returned)), f, known=known))

    def x_water_none(self, period: str, lease: str, f: str = "") -> None:
        """该合同该账期没有水费记录（补办退租清理掉了）。"""
        self.expects.append(Exp("water_none", dict(period=period, lease=lease), f))

    def x_paid_at(self, lease: str, type: str, period, times: list[str], f: str = "") -> None:
        """这张单的收款流水 paid_at（按流水 id 顺序，'YYYY-MM-DD HH:MM:SS'）。"""
        self.expects.append(Exp("paid_at", dict(lease=lease, type=type, period=period, times=times), f))

    def x_room(self, status: str, f: str = "") -> None:
        self.expects.append(Exp("room", dict(status=status), f))

    def x_room_price(self, electric_price, f: str = "") -> None:
        self.expects.append(Exp("room_price", dict(electric_price=q(electric_price)), f))

    def x_backfill(self, lease: str, f: str = "") -> None:
        self.expects.append(Exp("backfill", dict(lease=lease), f))


# ======================================================================================
# 运行期上下文：进程内 HTTP 客户端 + 冻结时钟
# ======================================================================================
class Ctx:
    def __init__(self, client: TestClient, admin_ns):
        self.client = client
        self.admin = admin_ns

    def call(self, method: str, path: str, *, json=None, params=None, expect: int = 200, code: str | None = None):
        r = self.client.request(method, "/api/v1" + path, json=json, params=params,
                                headers={"X-Forwarded-For": "127.0.0.1"})
        if r.status_code != expect:
            raise SeedError(f"{method} {path} 期望 HTTP {expect}，实际 {r.status_code}：{r.text[:400]}（请求 {json}）")
        body = r.json()
        if code is not None and body.get("error") != code:
            raise SeedError(f"{method} {path} 期望错误码 {code}，实际 {body.get('error')}：{body.get('message')}")
        return body.get("data")

    def bill(self, s: Scenario, lease: str, *, type: str, period=None, line=None, due_date=None,
             voided: bool = False, nth: int = 0) -> int:
        with SessionLocal() as db:
            found = find_bills(db, s.lid(lease), type=type, period=period, line=line, due_date=due_date, voided=voided)
        if len(found) <= nth:
            raise SeedError(f"{s.no} 找不到账单 lease={lease} type={type} period={period} line={line} due={due_date}")
        return found[nth].id


def find_bills(db, lease_id: int, *, type: str, period=None, line=None, due_date=None, voided: bool = False,
               amount=None) -> list[Bill]:
    query = db.query(Bill).filter(Bill.lease_id == lease_id, Bill.type == type)
    if period:
        query = query.filter(Bill.period == period)
    if due_date:
        query = query.filter(Bill.due_date == due_date)
    if amount is not None:
        query = query.filter(Bill.amount_due == amount)
    query = query.filter(Bill.status == "voided") if voided else query.filter(Bill.status != "voided")
    bills = query.order_by(Bill.id).all()
    if line:
        bills = [b for b in bills if bill_kind.deposit_line(b.detail) == line]
    return bills


# ======================================================================================
# 场景定义
# ======================================================================================
DEFAULT_E_DEP = "300"  # 系统参数 electric_deposit_default 的默认值


def build_scenarios() -> None:
    STEPS.clear()
    SCENARIOS.clear()
    MISSING_DUE.clear()
    PAY_EVENTS.clear()
    _seq[0] = 0
    T = Cal.today

    # 全局：每月 1 日出账（单月 P-9 … P0）。出账是全局动作，对当时所有合同生效，幂等。
    for m in range(-9, 1):
        global_gen(M(m, 1), P(m))

    # ------------------------------------------------------------------ A 月付租金
    s = Scenario("SC-01", "月付整月、足额已收", "A", "月租 1000，6~9 月每月整月出账、次月初收齐；押金 1000 已收，无电费押金")
    s.room(1000)
    s.rule("月付整月不折算：应收 = 月租", "足额收款后账单 paid，已收 = 应收", "无水电读数时账单只有 rent 一行",
           "签约 / 续约入口只认月付、不收固定费用（D1 / D8）：传季付 / 年付或非空 fixed_fees → 422，不落库；"
           "合同日期超出 2000-01-01 ~ 2099-12-31 → 422")
    s.bb("PRORATE-001", "PAY-001", "CYCLE-016", "CYCLE-017", "CYCLE-019")
    a = year_end(M(-3, 1))
    s.reject_sign(M(-3, 1), M(-3, 1), a, 1000, expect=422, extra={"payment_cycle": "quarterly"},
                  desc="试签：同样的条款但付款周期 = 季付")
    s.reject_sign(M(-3, 1), M(-3, 1), a, 1000, expect=422, extra={"fixed_fees": [{"name": "网费", "amount": "50"}]},
                  desc="试签：月付但带固定费用 网费 50/月")
    s.reject_sign(M(-3, 1), M(-3, 1), "2100-01-01", 1000, expect=422, desc="试签：结束日 2100-01-01（超出合理范围）")
    s.sign("A", M(-3, 1), M(-3, 1), a, 1000, deposit=1000, e_dep=0)
    s.reject_renew(M(0, 3), "A", shift_year(a, 1), expect=422, extra={"payment_cycle": "yearly"},
                   desc="9/3 试着把 A 续约成年付")
    s.pay(M(-3, 1), "A", 1000, type="deposit", method="bank", desc="收押金 1000（银行转账）")
    for i, (m, meth) in enumerate([(-3, "cash"), (-2, "wechat"), (-1, "alipay"), (0, "bank")]):
        s.pay(M(m, 3), "A", 1000, type="rent", period=P(m), method=meth)
    for m in (-3, -2, -1, 0):
        s.x_bill("A", "rent", P(m), 1000, 1000, "paid", f="月租 1000 整月", lines={"rent": 1000}, due_date=M(m, 1))
    s.x_bill("A", "deposit", None, 1000, 1000, "paid", line="deposit", f="押金 1000 已收")
    s.x_count("A", "rent", 4, f="6~9 月各 1 张")
    s.x_count("A", "deposit", 1, f="电费押金 0 不开单，只有房屋押金单")
    s.x_lease("A", deposit_paid=1000, electric_deposit=0, electric_deposit_paid=0, deposit_total_paid=1000, unpaid_amount=0)

    s = Scenario("SC-02", "月中起租按日折算（30 天月）", "A", "9/11 起租，当月住 20 天：1000×20÷30 = 666.67，未收（逾期 18 天）")
    s.room(1000)
    s.rule("首月按日折算：月租×已住天数÷当月天数，四舍五入到分（不是先取日租再乘）", "应缴日 = max(账期首日·交租日, 起租日)")
    s.bb("PRORATE-002", "MONEY-001")
    st = M(0, 11)
    s.sign("A", st, st, year_end(st), 1000, deposit=1000, e_dep=0)
    s.pay(st, "A", 1000, type="deposit", desc="收押金 1000")
    s.gen(st, P(0), desc=f"出账 {P(0)}（起租当天手工出账）")
    s.x_bill("A", "rent", P(0), pr(1000, 20, 30), 0, "unpaid", f="1000×20÷30 = 666.666… → 666.67（9/11~9/30 共 20 天）",
             due_date=st, eff="overdue", lines={"rent": pr(1000, 20, 30)}, note="应缴日 9/11 已过 18 天 → 逾期 1-30 天桶")
    s.x_count("A", "rent", 1)
    s.x_dep("A", 1000)

    s = Scenario("SC-03", "31 日起租（31 天月只住 1 天）", "A", "8/31 起租：8 月只住 1 天 1000×1÷31 = 32.26 已收；9 月整月 1000 未收")
    s.room(1000)
    s.rule("31 天月折算分母是 31；住 1 天也要出账（金额 > 0）", "起租月应缴日 = 起租日，不是当月 1 日")
    s.bb("PRORATE-002")
    st = M(-1, 31)
    s.sign("A", st, st, year_end(st), 1000, deposit=1000, e_dep=0)
    s.pay(st, "A", 1000, type="deposit", desc="收押金 1000")
    s.gen(st, P(-1), desc=f"出账 {P(-1)}（起租当天手工出账）")
    s.pay(st, "A", pr(1000, 1, 31), type="rent", period=P(-1), full=True, desc=f"收 {P(-1)} 租金 {pr(1000, 1, 31)}（收清）")
    s.x_bill("A", "rent", P(-1), pr(1000, 1, 31), pr(1000, 1, 31), "paid", f="1000×1÷31 = 32.258… → 32.26", due_date=st)
    s.x_bill("A", "rent", P(0), 1000, 0, "unpaid", f="9 月整月 1000（全局 9/1 出账）", due_date=M(0, 1), eff="overdue",
             note="应缴日 9/1，逾期 28 天")
    s.x_dep("A", 1000)

    s = Scenario("SC-04", "2 月（28 天）起租 + 3 月（31 天）月中退租，当月未收 → 押金抵扣", "A",
                 "2/15 起租，2 月折算 500.00；3/20 退租，3 月折算 645.16 未收，押金 1000 抵扣后退 354.84，分两次退", room_end="vacant")
    s.room(1000)
    s.rule("2 月（平年）分母 28：14÷28 = 整半月", "退租当月未收 → 作废原整月单、重开折算结算单，由押金抵扣欠缴（pay_method=deposit 流水）",
           "应退 = 押金 − 欠缴；退款可分次登记")
    s.bb("MONEY-003", "PRORATE-003", "CHECKOUT-002", "REFUND-002", "REPORT-003b")
    st = M(-7, 15)
    s.sign("A", st, st, year_end(st), 1000, deposit=1000, e_dep=0)
    s.pay(st, "A", 1000, type="deposit", desc="收押金 1000")
    s.gen(st, P(-7), desc=f"出账 {P(-7)}（起租当天手工出账）")
    s.pay(M(-7, 16), "A", 500, type="rent", period=P(-7), desc="收 2 月租金 500.00")
    co = M(-6, 20)
    s.checkout(co, "A")
    s.refund(M(-6, 22), "A", 200, desc="登记退款 200.00（第 1 次，部分退）")
    s.refund(M(-6, 25), "A", None, desc="登记退款：剩余全部（第 2 次，154.84）")
    s.x_bill("A", "rent", P(-7), 500, 500, "paid", f="1000×14÷28 = 500.00（2/15~2/28 共 14 天）", due_date=st)
    s.x_bill("A", "rent", P(-6), 1000, 0, "voided", voided=True, f="3/1 出的整月单 1000，退租时作废")
    s.x_bill("A", "rent", P(-6), pr(1000, 20, 31), pr(1000, 20, 31), "paid",
             f="结算单：1000×20÷31 = 645.161… → 645.16（3/1~3/20 共 20 天）；由押金抵扣结清",
             due_date=co, pays=[(pr(1000, 20, 31), "in", "deposit")])
    s.x_bill("A", "deposit_refund", P(-6), D(1000) - pr(1000, 20, 31), D(1000) - pr(1000, 20, 31), "paid",
             f="押金 1000 − 欠缴 645.16 = 354.84", meta={}, pays=[(200, "out", "cash"), (D(1000) - pr(1000, 20, 31) - 200, "out", "cash")],
             note="退款 200.00 + 154.84 两笔")
    s.x_checkout("A", deposit=1000, electric_deposit=0, unpaid_total=pr(1000, 20, 31), compensation=0, overpaid=0,
                 refund=D(1000) - pr(1000, 20, 31), prorated_rent=pr(1000, 20, 31), occupied_days=20,
                 f="押金 1000；欠缴 645.16；多缴 0；应退 354.84")
    s.x_lease("A", status="terminated", checkout_date=co.isoformat())
    s.x_dep("A", 1000)

    s = Scenario("SC-05", "2 月月中退租，当月已交整月租 → 折算后多缴随押金退还", "A",
                 "12/1 起租，2 月已收整月 1000；2/10 退租折算 357.14，多缴 642.86，应退 1000+642.86 = 1642.86", room_end="vacant")
    s.room(1000)
    s.rule("已收的当期租金高于折算值：应收**降到**折算值（不 floor 到已收，U-04），已收保持 1000，差额是「多缴」，"
           "记在这张来源单自己的 detail.overpaid_out", "应退 = 押金 − 欠缴 − 赔偿 + 多缴；退回的多缴记在退款单 detail.overpaid",
           "账期口径（E1）：2 月应收 = 357.14，账期实收 = min(已收, 应收) = 357.14", "退款幂等键重放只产生 1 条流水")
    s.bb("CHECKOUT-001b", "CHECKOUT-003", "REFUND-006", "REPORT-010")
    st = M(-9, 1)
    s.sign("A", st, st, year_end(st), 1000, deposit=1000, e_dep=0)
    s.pay(st, "A", 1000, type="deposit", desc="收押金 1000")
    for m in (-9, -8, -7):
        s.pay(M(m, 2), "A", 1000, type="rent", period=P(m), desc=f"收 {P(m)} 租金 1000")
    co = M(-7, 10)
    s.checkout(co, "A")
    s.refund(M(-7, 12), "A", None, key="SC05-refund-1", replay=True, desc="登记退款：全额待退，幂等键 SC05-refund-1，随后重放一次")
    fair = pr(1000, 10, 28)
    over = D(1000) - fair
    s.x_bill("A", "rent", P(-7), fair, 1000, "paid", f="已收整月 1000，退租折算 1000×10÷28 = 357.142… → 357.14；应收降到 357.14（不 floor），多缴 = 1000 − 357.14 = 642.86",
             lines={"rent": fair}, meta={"overpaid_out": float(over)}, note="已收 > 应收是退租多缴来源单的正常形态（自检第 3 项对已退租合同豁免）")
    s.x_bill("A", "deposit_refund", P(-7), D(1000) + over, D(1000) + over, "paid", f="押金 1000 + 多缴 642.86 = 1642.86",
             meta={"overpaid": float(over)}, pays=[(D(1000) + over, "out", "cash")], note="幂等重放：只有 1 条退款流水")
    s.x_checkout("A", deposit=1000, electric_deposit=0, unpaid_total=0, compensation=0, overpaid=over,
                 refund=D(1000) + over, prorated_rent=fair, occupied_days=10)
    s.x_dep("A", 1000)
    s.x_rents("A", [P(-9), P(-8)], 1000)

    s = Scenario("SC-06", "闰年 2 月（29 天）折算：2028-02 待生效合同的未来账期", "A",
                 "2028-02-15 起租的待生效合同，提前出 2028-02 账：1000×15÷29 = 517.24", room_end="booked")
    s.room(1000)
    s.rule("闰年 2 月分母 29", "待生效合同也可预出未来账期")
    s.bb("MONEY-003")
    s.note("该场景绝对日期固定在 2028 年，与 --today 无关；全局出账 2028-02 时没有其他合同活到 2028-02。",
           "2028 年的退租（真正的闰日退租折算）无法在 today=2026 下造出，要验证请把 today 设到 2028-03 之后另灌。")
    st, en = date(2028, 2, 15), date(2029, 2, 14)
    s.sign("A", M(0, 20), st, en, 1000, deposit=0, e_dep=0,
           desc=f"签约 A（待生效）：{iso(st)} ~ {iso(en)}，月租 1000，押金 0，电费押金 0")
    s.gen(M(0, 20), "2028-02", desc="出账 2028-02（未来账期）")
    s.x_bill("A", "rent", "2028-02", pr(1000, 15, 29), 0, "unpaid", f="1000×15÷29 = 517.241… → 517.24（2/15~2/29 共 15 天）",
             due_date=st, lines={"rent": pr(1000, 15, 29)})
    s.x_lease("A", status="pending")

    s = Scenario("SC-07", "月租 1234.56 不能被天数整除", "A", "8/10 起租：1234.56×22÷31 = 876.14；9 月整月 1234.56 已收 600，欠 634.56（逾期 28 天）")
    s.room("1234.56")
    s.rule("舍入口径 ROUND_HALF_UP，一律到分", "部分收款：partial，余额 = 应收 − 已收")
    s.bb("MONEY-004", "PAY-002")
    st = M(-1, 10)
    s.sign("A", st, st, year_end(st), "1234.56", deposit="1234.56", e_dep=0)
    s.pay(st, "A", "1234.56", type="deposit", desc="收押金 1234.56")
    s.gen(st, P(-1), desc=f"出账 {P(-1)}（起租当天手工出账）")
    aug = pr("1234.56", 22, 31)
    s.pay(M(-1, 12), "A", aug, type="rent", period=P(-1), full=True, desc=f"收 {P(-1)} 租金 {aug}（收清）")
    s.pay(M(0, 5), "A", 600, type="rent", period=P(0), desc="收 9 月租金 600.00（部分）")
    s.x_bill("A", "rent", P(-1), aug, aug, "paid", f="1234.56×22÷31 = 27160.32÷31 = 876.139… → 876.14（8/10~8/31 共 22 天）", due_date=st)
    s.x_bill("A", "rent", P(0), "1234.56", 600, "partial", f="整月 1234.56；已收 600.00；余额 634.56", eff="overdue",
             note="余额 634.56，应缴日 9/1，逾期 28 天")
    s.x_dep("A", "1234.56")

    s = Scenario("SC-08", "月租 999.99 不能被天数整除 + 部分收款", "A", "9/7 起租：999.99×24÷30 = 799.99（799.992）；已收 300，欠 499.99（逾期 22 天）")
    s.room("999.99")
    s.rule("折算值 799.992 → 799.99（舍去第 3 位 2）")
    s.bb("MONEY-004")
    st = M(0, 7)
    s.sign("A", st, st, year_end(st), "999.99", deposit="999.99", e_dep=0)
    s.pay(st, "A", "999.99", type="deposit", desc="收押金 999.99")
    s.gen(st, P(0), desc=f"出账 {P(0)}（起租当天手工出账）")
    s.pay(M(0, 8), "A", 300, type="rent", period=P(0), desc="收 9 月租金 300.00（部分）")
    v = pr("999.99", 24, 30)
    s.x_bill("A", "rent", P(0), v, 300, "partial", f="999.99×24÷30 = 23999.76÷30 = 799.992 → 799.99（9/7~9/30 共 24 天）；余额 499.99",
             due_date=st, eff="overdue", note="应缴日 9/7，逾期 22 天，余额 499.99")
    s.x_dep("A", "999.99")

    s = Scenario("SC-09", "舍入中点 .005：1000.01×15÷30 = 500.005 → 500.01", "A", "9/16 起租，折算正好落在 x.xx5；HALF_UP 得 500.01（银行家舍入会得 500.00）")
    s.room("1000.01")
    s.rule("折算中点 500.005 必须向上舍入为 500.01（ROUND_HALF_UP）；float 实现会得 500.00")
    s.bb("MONEY-004")
    st = M(0, 16)
    s.sign("A", st, st, year_end(st), "1000.01", deposit=0, e_dep=0)
    s.gen(st, P(0), desc=f"出账 {P(0)}（起租当天手工出账）")
    s.x_bill("A", "rent", P(0), pr("1000.01", 15, 30), 0, "unpaid", f="1000.01×15÷30 = 500.005 → 500.01（9/16~9/30 共 15 天）",
             due_date=st, eff="overdue", note="逾期 13 天")

    # ------------------------------------------------------------------ B 改额 / 退租前手工单 / 退还单改额
    s = Scenario("SC-10", "部分收款后改额抹零（D2）：改到 = 已收即结清", "B",
                 "9 月租金 1000 收了 980；先改到 990（仍部分收）、试改 979.99 被拒、再改到 980 → 结清（discount −20）")
    s.room(1000)
    s.rule("已部分收款的账单允许改应收（D2，「收一部分、剩下抹零」）：新应收 ≥ 已收；= 已收即结清（status=paid）",
           "低于已收 → 400 bill_amount_below_received；调低的差额记 discount 行（ADR-0002），应收 = 行项目之和")
    s.bb("ADJUST-001", "ADJUST-002", "ADJUST-003")
    st = M(-1, 1)
    s.sign("A", st, st, year_end(st), 1000, deposit=0, e_dep=0)
    s.pay(M(-1, 3), "A", 1000, type="rent", period=P(-1), desc="收 8 月租金 1000")
    s.pay(M(0, 5), "A", 980, type="rent", period=P(0), desc="9/5 收 9 月租金 980.00（部分）")
    s.adjust_bill(M(0, 6), "A", 990, period=P(0), desc="9/6 把 9 月租金单改到 990.00（≥ 已收 980，仍是部分收款，discount −10）")
    s.adjust_bill(M(0, 8), "A", "979.99", period=P(0), expect_error="bill_amount_below_received",
                  desc="9/8 试改到 979.99（低于已收 980）。预期被拒：bill_amount_below_received")
    s.adjust_bill(M(0, 10), "A", 980, period=P(0), desc="9/10 改到 980.00（= 已收）→ 抹零结清，discount −20")
    s.x_bill("A", "rent", P(0), 980, 980, "paid", f="租金 1000 + 减免 −20 = 980.00；已收 980 → 改额即结清",
             lines={"rent": 1000, "discount": -20}, pays=[(980, "in", "cash")])
    s.x_bucket("A", "rent", P(0), rent=980, utility=0, other=0, f="减免按正额行占比摊回租金桶：980 全是租金")
    s.x_rents("A", [P(-1)], 1000)

    s = Scenario("SC-11", "上调应收记调增 surcharge（U-05）：收入归租金桶", "B",
                 "9 月租金 1000 先收 300；9/5 改到 1200（surcharge +200，仍部分收）；9/20 收 900 结清。1200 全部计入租金")
    s.room(1000)
    s.rule("手工调高应收记 surcharge 行（调增），不是正的 discount；同一张单 discount / surcharge 只留其一（ADR-0002 补充）",
           "调增跟账单类型进收入桶：租金单的调增算租金（以前正 discount 被兜底扔进「其他」）",
           "部分收款后上调照样允许（新应收 ≥ 已收）")
    s.bb("ADJUST-005", "REPORT-012")
    st = M(-1, 1)
    s.sign("A", st, st, year_end(st), 1000, deposit=0, e_dep=0)
    s.pay(M(-1, 3), "A", 1000, type="rent", period=P(-1), desc="收 8 月租金 1000")
    s.pay(M(0, 3), "A", 300, type="rent", period=P(0), desc="9/3 收 9 月租金 300.00（部分）")
    s.adjust_bill(M(0, 5), "A", 1200, period=P(0), desc="9/5 把 9 月租金单从 1000 上调到 1200.00（surcharge +200）")
    s.pay(M(0, 20), "A", 900, type="rent", period=P(0), desc="9/20 收 900.00，累计 1200 结清")
    s.x_bill("A", "rent", P(0), 1200, 1200, "paid", f="租金 1000 + 调增 200 = 1200.00；300 + 900 收清",
             lines={"rent": 1000, "surcharge": 200}, pays=[(300, "in", "cash"), (900, "in", "cash")])
    s.x_bucket("A", "rent", P(0), rent=1200, utility=0, other=0, f="租金单的调增算租金：两笔收款 1200 全进租金桶，「其他」0")
    s.x_rents("A", [P(-1)], 1000)

    s = Scenario("SC-12", "退租前手工赔偿单从押金扣（D3）+ 退租赔偿 + 退租预览", "B",
                 "押金 1500；9/5 手工赔偿 300 未收；9 月租金已收整月；9/20 先预览再退租（另赔 200）：押金抵 300+200，多缴 333.33，应退 1333.33",
                 room_end="vacant")
    s.room(1000)
    s.rule("退租从押金扣的欠缴 = 该合同全部未结清的租客应付单（D3）：退租前手工开的赔偿单也在内（以前单独追缴、押金照退）",
           "手工单在结果里单独列出 `manual_offset_bills`（前端醒目提示「以下手工账单将从押金中扣除」）；结算参数 compensation 新开的赔偿单不在其中",
           "退租预览 `POST /leases/{id}/checkout?dry_run=true` 与随后正式退租同一套计算：金额、抵扣清单、单号都一致，预览不落库",
           "当月已收整月租金 → 应收降到折算 666.67，多缴 333.33 随押金退还（无 floor）")
    s.bb("CHECKOUT-004", "CHECKOUT-004b", "CHECKOUT-018")
    st = M(-2, 1)
    s.sign("A", st, st, year_end(st), 1000, deposit=1500, e_dep=0)
    s.pay(st, "A", 1500, type="deposit", desc="收押金 1500")
    for m in (-2, -1, 0):
        s.pay(M(m, 3), "A", 1000, type="rent", period=P(m), desc=f"收 {P(m)} 租金 1000")
    s.manual_bill(M(0, 5), "A", "compensation", 300, M(0, 8), remark="墙面污损赔偿（退租前开、未收）")
    co = M(0, 20)
    s.checkout(co, "A", compensation=200, remark="门锁损坏", preview=True)
    s.refund(M(0, 22), "A", None, desc="9/22 登记退款：全额")
    fair = pr(1000, 20, 30)
    over = D(1000) - fair
    refund_amt = D(1500) - 300 - 200 + over
    s.x_dep("A", 1500)
    s.x_rents("A", [P(-2), P(-1)], 1000)
    s.x_bill("A", "rent", P(0), fair, 1000, "paid", f="已收整月 1000；退租折算 1000×20÷30 = 666.67（应收降到公平值）；多缴 333.33",
             lines={"rent": fair}, meta={"overpaid_out": float(over)})
    s.x_bill("A", "compensation", P(0), 300, 300, "paid", due_date=M(0, 8), lines={"compensation": 300}, pays=[(300, "in", "deposit")],
             f="退租前手工开的赔偿单 300：押金抵扣结清（D3）")
    s.x_bill("A", "compensation", P(0), 200, 200, "paid", due_date=co, lines={"compensation": 200}, pays=[(200, "in", "deposit")],
             f="退租参数 compensation=200 开的「退租赔偿」单：押金抵扣结清")
    s.x_bill("A", "deposit_refund", P(0), refund_amt, refund_amt, "paid", meta={"overpaid": float(over)},
             f="押金 1500 − 欠缴 300（手工赔偿）− 赔偿 200 + 多缴 333.33 = 1333.33")
    s.x_checkout("A", deposit=1500, electric_deposit=0, unpaid_total=300, compensation=200, overpaid=over, refund=refund_amt,
                 prorated_rent=fair, occupied_days=20, manual=[("compensation", 300)],
                 offsets=[("compensation", 300), ("compensation", 200)],
                 f="欠缴 unpaid_total 只含退租前的手工赔偿 300（当月租金已收）；manual_offset_bills 只列这张 300，退租新开的 200 不列")
    s.x_preview("A", f="dry_run 预览与正式退租：deposit/unpaid_total/compensation/overpaid/refund/occupied_days、抵扣清单、bills_created 单号完全一致")

    s = Scenario("SC-13", "退租前手工「其他」单 + 手工水费 / 电费单从押金扣（U-01）", "B",
                 "8 月手工其他 120、9 月手工电费 80（已收 30）、手工水费 45 均未结清；9/20 退租：连同 9 月折算租金 666.67 全由押金抵扣，应退 118.33",
                 room_end="vacant")
    s.room(1000)
    s.rule("手工开的水费 / 电费单与抄表无关，退租时是普通欠款：不作废、不按终读重算（U-01：以前未收的被作废、已收的被当多缴退回）",
           "欠缴按账期从老到新抵扣（同账期按应缴日）：8 月其他 → 9 月电费 → 9 月水费 → 9 月结算租金",
           "手工单不论账期都可追缴，退租时全部列入 manual_offset_bills")
    s.bb("CHECKOUT-017", "CHECKOUT-004")
    s.note("固定费用（网费）取消后，网费这类按月杂项改为手工开「其他」单（CONTEXT.md「固定费用」）——8 月那张 120 就是这种。")
    st = M(-2, 1)
    s.sign("A", st, st, year_end(st), 1000, deposit=1000, e_dep=0)
    s.pay(st, "A", 1000, type="deposit", desc="收押金 1000")
    for m in (-2, -1):
        s.pay(M(m, 3), "A", 1000, type="rent", period=P(m), desc=f"收 {P(m)} 租金 1000")
    s.manual_bill(M(-1, 25), "A", "other", 120, M(-1, 31), remark="网费（8 月）")
    s.manual_bill(M(0, 10), "A", "electric", 80, M(0, 12), remark="公共区域电费分摊")
    s.pay(M(0, 12), "A", 30, type="electric", due=M(0, 12), desc="9/12 收手工电费单 30.00（部分）")
    s.manual_bill(M(0, 12), "A", "water", 45, M(0, 15), remark="水管维修期间送水费")
    co = M(0, 20)
    s.checkout(co, "A", preview=True)
    s.refund(M(0, 22), "A", None, desc="9/22 登记退款：全额")
    sep = pr(1000, 20, 30)
    unpaid = D(120) + 50 + 45 + sep
    s.x_dep("A", 1000)
    s.x_rents("A", [P(-2), P(-1)], 1000)
    s.x_bill("A", "other", None, 120, 120, "paid", due_date=M(-1, 31), lines={"other": 120}, pays=[(120, "in", "deposit")],
             f="8 月手工「其他」120：账期 2026-08，押金先抵它（最老）")
    s.x_bill("A", "electric", None, 80, 80, "paid", due_date=M(0, 12), lines={"electric": 80}, pays=[(30, "in", "cash"), (50, "in", "deposit")],
             f="手工电费单 80：已收 30 + 押金抵扣 50；不按终读重算、不作废")
    s.x_bill("A", "water", None, 45, 45, "paid", due_date=M(0, 15), lines={"water": 45}, pays=[(45, "in", "deposit")],
             f="手工水费单 45：押金抵扣结清")
    s.x_bill("A", "rent", P(0), 1000, 0, "voided", voided=True, f="9/1 整月单未收，退租时作废", lines={"rent": 1000})
    s.x_bill("A", "rent", P(0), sep, sep, "paid", due_date=co, lines={"rent": sep}, pays=[(sep, "in", "deposit")],
             f="结算单：1000×20÷30 = 666.67，押金抵扣")
    s.x_bill("A", "deposit_refund", P(0), D(1000) - unpaid, D(1000) - unpaid, "paid",
             f="押金 1000 − 欠缴 (120 + 50 + 45 + 666.67 = 881.67) = 118.33")
    s.x_checkout("A", deposit=1000, electric_deposit=0, unpaid_total=unpaid, compensation=0, overpaid=0, refund=D(1000) - unpaid,
                 prorated_rent=sep, occupied_days=20, manual=[("other", 120), ("electric", 50), ("water", 45)],
                 offsets=[("other", 120), ("electric", 50), ("water", 45), ("rent", sep)],
                 f="欠缴 881.67 = 手工其他 120 + 手工电费余额 50 + 手工水费 45 + 结算租金 666.67")
    s.x_bucket("A", "electric", None, due_date=M(0, 12), rent=0, utility=80, other=0, f="手工电费单的收款（30 现金 + 50 押金抵扣）全进水电桶")
    s.x_preview("A", f="dry_run 预览与正式退租一致")

    s = Scenario("SC-14", "押金退还单改低（D4）：差额开「退租后追加扣款」并计收入", "B",
                 "9/15 退租应退 500；先退 100；9/18 管理员把退还单改到 350（试 99.99 被拒）→ 追加扣款单 150 押金抵扣结清；9/20 退剩余 250",
                 room_end="vacant")
    s.room(1000)
    s.rule("管理员把押金退还单从 R 改低到 R'（R' ≥ 已退）：自动开一张赔偿类「退租后追加扣款」单，金额 R − R'，账期当月、应缴日当天，"
           "detail.refund_bill_id 指回退还单；立即押金抵扣（pay_method=deposit）结清，计当天收入（其他桶），从在手押金扣掉",
           "改到低于已退 → 400 bill_amount_below_received；退还单的行项目 = deposit_refund 500 + discount −150")
    s.bb("REFUND-010", "REFUND-014")
    st = M(-2, 1)
    s.sign("A", st, st, year_end(st), 1000, deposit=1000, e_dep=0)
    s.pay(st, "A", 1000, type="deposit", desc="收押金 1000")
    for m in (-2, -1):
        s.pay(M(m, 3), "A", 1000, type="rent", period=P(m), desc=f"收 {P(m)} 租金 1000")
    co = M(0, 15)
    s.checkout(co, "A")
    s.refund(M(0, 17), "A", 100, desc="9/17 登记退款 100.00（部分）")
    s.adjust_bill(M(0, 18), "A", "99.99", type="deposit_refund", expect_error="bill_amount_below_received",
                  desc="9/18 管理员试把退还单改到 99.99（低于已退 100）。预期被拒：bill_amount_below_received")
    s.adjust_bill(M(0, 18), "A", 350, type="deposit_refund",
                  desc="9/18 管理员把押金退还单从 500.00 改到 350.00（发现损坏，再扣 150）")
    s.refund(M(0, 20), "A", None, desc="9/20 登记退款：剩余全部（250.00）")
    sep = pr(1000, 15, 30)
    s.x_dep("A", 1000)
    s.x_rents("A", [P(-2), P(-1)], 1000)
    s.x_bill("A", "rent", P(0), 1000, 0, "voided", voided=True, f="9/1 整月单未收，退租时作废", lines={"rent": 1000})
    s.x_bill("A", "rent", P(0), sep, sep, "paid", due_date=co, lines={"rent": sep}, pays=[(sep, "in", "deposit")],
             f="结算单 1000×15÷30 = 500.00，押金抵扣")
    s.x_bill("A", "deposit_refund", P(0), 350, 350, "paid", lines={"deposit_refund": 500, "discount": -150},
             pays=[(100, "out", "cash"), (250, "out", "cash")], f="结算应退 1000 − 500 = 500.00；改低到 350.00；退 100 + 250")
    s.x_bill("A", "compensation", None, 150, 150, "paid", due_date=M(0, 18), lines={"compensation": 150},
             meta={"refund_bill_id": REFUND_BILL}, pays=[(150, "in", "deposit", M(0, 18))],
             f="退租后追加扣款 = 500 − 350 = 150.00：账期 2026-09、应缴日 9/18，押金抵扣结清（计 9/18 收入）")
    s.x_bucket("A", "compensation", None, due_date=M(0, 18), rent=0, utility=0, other=150, f="追加扣款计入「其他」收入")
    s.x_checkout("A", deposit=1000, electric_deposit=0, unpaid_total=sep, compensation=0, overpaid=0, refund=D(1000) - sep,
                 prorated_rent=sep, occupied_days=15, manual=[])

    s = Scenario("SC-15", "押金退还单改低两次、再改高（D4）：动到多缴、后进先出撤销", "B",
                 "9 月整月已收、9/10 退租应退 1666.67（含多缴 666.67）；改低到 566.67（扣款 K1 1100：押金 1000 + 多缴 100）、"
                 "再到 516.67（K2 50 全是多缴）；改高到 1516.67 → 撤销 K2、K1，重开 K3 150；退 1000，待退 516.67",
                 room_end="vacant")
    s.room(1000)
    s.rule("改低先扣退还单里的押金部分，押金部分不够才动多缴：动到的多缴用 ovp-offset 流水抵扣（不重复计收入），退还单 detail.overpaid 同步调小",
           "改高按后进先出撤销追加扣款：扣款单作废、负数流水冲回抵扣（资金记录只增不删）；撤多了按差额重开一张",
           "改高不得超过退租结算算出的应退（deposit_refund 行）→ 400 refund_raise_exceeds_settlement")
    s.bb("REFUND-011", "REFUND-012", "REFUND-013")
    st = M(-2, 1)
    s.sign("A", st, st, year_end(st), 1000, deposit=1000, e_dep=0)
    s.pay(st, "A", 1000, type="deposit", desc="收押金 1000")
    for m in (-2, -1, 0):
        s.pay(M(m, 3), "A", 1000, type="rent", period=P(m), desc=f"收 {P(m)} 租金 1000")
    co = M(0, 10)
    s.checkout(co, "A")
    fair = pr(1000, 10, 30)
    over = D(1000) - fair
    r0 = D(1000) + over
    s.adjust_bill(M(0, 12), "A", r0 - 1100, type="deposit_refund",
                  desc=f"9/12 管理员把退还单从 {r0} 改到 {r0 - 1100}（K1 = 1100：押金部分 1000 + 多缴 100）")
    s.adjust_bill(M(0, 14), "A", r0 - 1150, type="deposit_refund",
                  desc=f"9/14 再改到 {r0 - 1150}（K2 = 50：押金部分已扣完，全部动多缴）")
    s.adjust_bill(M(0, 16), "A", r0 - 150, type="deposit_refund",
                  desc=f"9/16 改高到 {r0 - 150}：先撤 K2（→{r0 - 1100}）、仍不够再撤 K1（→{r0}），超出目标 150 → 重开 K3 150")
    s.adjust_bill(M(0, 17), "A", r0 + D("0.01"), type="deposit_refund", expect_error="refund_raise_exceeds_settlement",
                  desc=f"9/17 试改到 {r0 + D('0.01')}（超过结算应退 {r0}）。预期被拒：refund_raise_exceeds_settlement")
    s.refund(M(0, 20), "A", 1000, desc="9/20 登记退款 1000.00（部分）")
    final = r0 - 150
    s.x_dep("A", 1000)
    s.x_rents("A", [P(-2), P(-1)], 1000)
    s.x_bill("A", "rent", P(0), fair, 1000, "paid", lines={"rent": fair}, meta={"overpaid_out": float(over)},
             f="已收整月 1000，退租折算 1000×10÷30 = 333.33，多缴 666.67")
    s.x_bill("A", "deposit_refund", P(0), final, 1000, "partial", due_date=co, meta={"overpaid": float(over)},
             lines={"deposit_refund": r0, "discount": -150}, pays=[(1000, "out", "cash")],
             f="结算应退 1000 + 666.67 = 1666.67；最终 1516.67（K3 扣 150，全部来自押金部分，多缴仍 666.67）；已退 1000，待退 516.67")
    s.x_bill("A", "compensation", None, 1100, 0, "voided", voided=True, due_date=M(0, 12), lines={"compensation": 1100},
             pays=[(1000, "in", "deposit", M(0, 12)), (100, "in", "deposit", "ovp", M(0, 12)),
                   (-1000, "in", "deposit", M(0, 16)), (-100, "in", "deposit", "ovp", M(0, 16))],
             f="K1：押金抵 1000 + 多缴抵 100；9/16 改高时撤销 → 两笔负数流水冲回、作废")
    s.x_bill("A", "compensation", None, 50, 0, "voided", voided=True, due_date=M(0, 14), lines={"compensation": 50},
             pays=[(50, "in", "deposit", "ovp", M(0, 14)), (-50, "in", "deposit", "ovp", M(0, 16))],
             f="K2：全部多缴抵扣 50；9/16 先被撤销（后进先出）")
    s.x_bill("A", "compensation", None, 150, 150, "paid", due_date=M(0, 16), lines={"compensation": 150},
             meta={"refund_bill_id": REFUND_BILL}, pays=[(150, "in", "deposit", M(0, 16))],
             f="K3：撤销 K1、K2 后退还单回到 1666.67，比目标多 150 → 重开一张 150，押金部分抵扣")
    s.x_checkout("A", deposit=1000, electric_deposit=0, unpaid_total=0, compensation=0, overpaid=over, refund=r0,
                 prorated_rent=fair, occupied_days=10)

    # ------------------------------------------------------------------ C 水电
    s = Scenario("SC-16", "月付：水电并入租金单；已结清后读数/水费锁定", "C", "月付 1000：租金 + 水费 15 + 电费并入同一张综合账单；7、8 月已收后读数与水费锁定")
    s.room(1000)
    s.rule("月付合同的水电并入当月租金单（不另开水电单）", "承载账单结清后，该月读数与水费记录锁定（meter_reading_locked / water_charge_locked）",
           "出账后再抄表会同步到未结清的承载单")
    s.bb("UTILITY-009", "UTILITY-024")
    st = M(-2, 1)
    s.sign("A", st, st, year_end(st), 1000, deposit=1000, e_dep=0)
    s.pay(st, "A", 1000, type="deposit", desc="收押金 1000")
    s.reading(M(-3, 30), 500, desc="6/30 抄基准读数 500（首条读数不计费）")
    s.water(M(-2, 1), P(-2), "A", adults=1)
    s.reading(M(-2, 30), 560)
    s.water(M(-1, 1), P(-1), "A", adults=1)
    s.reading(M(-1, 30), 640)
    s.water(M(0, 1), P(0), "A", adults=1)
    s.reading(M(0, 28), "700.50")
    e7, e8, e9 = D("1.5") * 60, D("1.5") * 80, D("1.5") * D("60.5")
    s.pay(M(-1, 2), "A", 1000 + 15 + e7, type="rent", period=P(-2), desc=f"收 {P(-2)} 综合账单 {q(1000 + 15 + e7)}")
    s.pay(M(0, 2), "A", 1000 + 15 + e8, type="rent", period=P(-1), desc=f"收 {P(-1)} 综合账单 {q(1000 + 15 + e8)}")
    s.reading_fix(M(-1, 5), P(-2), 570, expect_error="meter_reading_locked", desc=f"8/5 尝试把 {P(-2)} 读数改成 570：预期被拒 meter_reading_locked（该月账单已结清）")
    s.water_fix(M(-1, 5), P(-2), "A", adults=2, expect_error="water_charge_locked", desc=f"8/5 尝试把 {P(-2)} 水费改成 2 大人：预期被拒 water_charge_locked")
    s.x_bill("A", "rent", P(-2), 1000 + 15 + e7, 1000 + 15 + e7, "paid", f="租金 1000 + 水费 1×15 + 电费 60度×1.5=90.00 = 1105.00",
             lines={"rent": 1000, "water": 15, "electric": e7})
    s.x_bill("A", "rent", P(-1), 1000 + 15 + e8, 1000 + 15 + e8, "paid", f="1000 + 15 + 80度×1.5=120.00 = 1135.00",
             lines={"rent": 1000, "water": 15, "electric": e8})
    s.x_bill("A", "rent", P(0), 1000 + 15 + e9, 0, "unpaid", f="1000 + 15 + 60.5度×1.5=90.75 = 1105.75",
             lines={"rent": 1000, "water": 15, "electric": e9}, eff="overdue", note="应缴日 9/1，逾期 28 天")
    s.x_count("A", "utility", 0, f="月付合同没有独立水电杂费单")
    s.x_meter(P(-3), reading=500, prev=None, usage=None, price="1.50", amount=None, f="基准读数：首条读数不计费（用量/金额为空）")
    s.x_meter(P(-2), lease="A", reading=560, prev=500, usage=60, price="1.50", amount=e7, f="60 度×1.50 = 90.00")
    s.x_meter(P(-1), lease="A", reading=640, prev=560, usage=80, price="1.50", amount=e8, f="80 度×1.50 = 120.00")
    s.x_meter(P(0), lease="A", reading="700.50", prev=640, usage="60.50", price="1.50", amount=e9, f="60.5 度×1.50 = 90.75")
    s.x_dep("A", 1000)

    s = Scenario("SC-17", "房间电价覆盖院落价 + 跨月取最近读数 + 单价快照", "C", "房间电价 1.20（院落 1.50）；7 月漏抄，8 月用量跨月 150 度；9/10 房间调价到 2.00 后新读数用新价，旧读数不变")
    s.room(800, electric_price="1.20")
    s.rule("单价：房间价优先，否则院落价；读数录入时冻结单价快照，之后调价不改旧读数", "用量 = 本次读数 − 链上最近一次读数（可跨月）")
    s.bb("UTILITY-002", "UTILITY-001")
    st = M(-2, 1)
    s.sign("A", st, st, year_end(st), 800, deposit=800, e_dep=0)
    s.pay(st, "A", 800, type="deposit", desc="收押金 800")
    s.reading(M(-3, 30), 2000, desc="6/30 抄基准读数 2000（空置期）")
    s.reading(M(-1, 30), 2150, desc="8/30 抄表 2150（7 月漏抄）")
    s.pay(M(-2, 3), "A", 800, type="rent", period=P(-2), desc="收 7 月租金 800")

    def reprice(c: Ctx, sc: Scenario):
        spec = sc.room_spec
        c.call("PUT", f"/rooms/{sc.room_id}", json={
            "courtyard_id": c.courtyard_ids[spec["courtyard"]], "room_no": sc.room_no, "rent_price": str(spec["rent"]),
            "electric_price": "2.00", "facilities": [], "images": [],
        })

    s.custom(M(0, 10), P_AFTER, "9/10 房间电价从 1.20 调到 2.00", reprice)
    s.reading(M(0, 28), 2200, desc="9/28 抄表 2200（用新价 2.00）")
    s.pay(M(0, 2), "A", 800 + D("1.2") * 150, type="rent", period=P(-1), desc=f"收 8 月账单 {q(800 + D('1.2') * 150)}")
    s.x_bill("A", "rent", P(-2), 800, 800, "paid", f="7 月没有读数：只收租金 800.00", lines={"rent": 800})
    s.x_bill("A", "rent", P(-1), 800 + D("1.2") * 150, 800 + D("1.2") * 150, "paid", f="800 + 150度×1.20=180.00 = 980.00（用量 2150−2000=150，跨月）",
             lines={"rent": 800, "electric": D("1.2") * 150})
    s.x_bill("A", "rent", P(0), 800 + D(2) * 50, 0, "unpaid", f="800 + 50度×2.00=100.00 = 900.00（新价）", lines={"rent": 800, "electric": 100},
             eff="overdue", note="应缴日 9/1，逾期 28 天")
    s.x_meter(P(-1), lease="A", reading=2150, prev=2000, usage=150, price="1.20", amount=D("1.2") * 150, f="150 度×1.20 = 180.00（调价后不变）")
    s.x_meter(P(0), lease="A", reading=2200, prev=2150, usage=50, price="2.00", amount=100, f="50 度×2.00 = 100.00")
    s.x_room_price("2.00")
    s.x_dep("A", 800)

    s = Scenario("SC-18", "房间电价 0 = 免费（不是继承院落价）", "C", "房间电价 0.00：用量 80 度、金额 0.00，账单不出现 electric 行")
    s.room(700, electric_price="0.00")
    s.rule("房间单价 0 是有效价（免费），不能当成「没填」回退到院落价", "金额 0 的行项目不落进明细")
    s.bb("UTILITY-003")
    st = M(-1, 1)
    s.sign("A", st, st, year_end(st), 700, deposit=700, e_dep=0)
    s.pay(st, "A", 700, type="deposit", desc="收押金 700")
    s.reading(M(-2, 31), 300, desc="7/31 抄基准读数 300")
    s.reading(M(-1, 30), 380)
    s.reading(M(0, 28), 400)
    s.pay(M(0, 2), "A", 700, type="rent", period=P(-1), desc="收 8 月租金 700（先抄表后收租）")
    s.x_bill("A", "rent", P(-1), 700, 700, "paid", f="电费 80度×0.00 = 0 → 不出 electric 行；只有租金 700", lines={"rent": 700})
    s.x_bill("A", "rent", P(0), 700, 0, "unpaid", f="9 月同样只有租金 700", lines={"rent": 700}, eff="overdue", note="逾期 28 天")
    s.x_meter(P(-1), lease="A", reading=380, prev=300, usage=80, price="0.00", amount=0, f="80 度×0.00 = 0.00")
    s.x_meter(P(0), lease="A", reading=400, prev=380, usage=20, price="0.00", amount=0, f="20 度×0.00 = 0.00")
    s.x_dep("A", 700)

    s = Scenario("SC-19", "首条读数不计费", "C", "合同期内第一次抄表 888（房间此前无任何读数）：用量/金额为空，账单只有租金 900")
    s.room(900)
    s.rule("没有上次读数的首条读数不计费（用量、金额均为空）")
    s.bb("UTILITY-004")
    st = M(0, 1)
    s.sign("A", st, st, year_end(st), 900, deposit=0, e_dep=0)
    s.reading(M(0, 28), 888)
    s.x_bill("A", "rent", P(0), 900, 0, "unpaid", f="首条读数不计费：只有租金 900", lines={"rent": 900}, eff="overdue", note="逾期 28 天")
    s.x_meter(P(0), lease="A", reading=888, prev=None, usage=None, price="1.50", amount=None, f="首条读数：用量/金额为空")

    s = Scenario("SC-20", "抄表金额中点：0.125→0.13，0.225→0.23", "C", "电价 0.10：7 月用量 1.25 度 = 0.125 → 0.13；8 月用量 2.25 度 = 0.225 → 0.23（银行家舍入会得 0.12/0.22）")
    s.room(600, electric_price="0.10")
    s.rule("抄表金额与全局金额口径一致：ROUND_HALF_UP")
    s.bb("UTILITY-006")
    st = M(-2, 1)
    s.sign("A", st, st, year_end(st), 600, deposit=0, e_dep=0)
    s.reading(M(-3, 30), 100, desc="6/30 抄基准读数 100")
    s.reading(M(-2, 30), "101.25")
    s.reading(M(-1, 30), "103.50")
    s.pay(M(-1, 2), "A", "600.13", type="rent", period=P(-2), desc="收 7 月账单 600.13")
    s.pay(M(0, 2), "A", "600.23", type="rent", period=P(-1), desc="收 8 月账单 600.23")
    s.x_bill("A", "rent", P(-2), "600.13", "600.13", "paid", f="600 + 1.25度×0.10 = 0.125 → 0.13 = 600.13", lines={"rent": 600, "electric": "0.13"})
    s.x_bill("A", "rent", P(-1), "600.23", "600.23", "paid", f="600 + 2.25度×0.10 = 0.225 → 0.23 = 600.23", lines={"rent": 600, "electric": "0.23"})
    s.x_bill("A", "rent", P(0), 600, 0, "unpaid", f="9 月没抄表：600.00", lines={"rent": 600}, eff="overdue", note="逾期 28 天")
    s.x_meter(P(-2), lease="A", reading="101.25", prev=100, usage="1.25", price="0.10", amount="0.13", f="1.25×0.10 = 0.125 → 0.13")
    s.x_meter(P(-1), lease="A", reading="103.50", prev="101.25", usage="2.25", price="0.10", amount="0.23", f="2.25×0.10 = 0.225 → 0.23")

    s = Scenario("SC-21", "水费只给金额（不满月）", "C", "9/16 起租折算租金 500.00，水费直接填 7.50 → 账单 507.50")
    s.room(1000)
    s.rule("水费可「直接填金额」（不满月），记录无人数无单价快照", "水费记录录在出账前，出账时并入当月承载账单")
    s.bb("UTILITY-020")
    st = M(0, 16)
    s.sign("A", st, st, year_end(st), 1000, deposit=0, e_dep=0)
    s.water(st, P(0), "A", amount="7.50")
    s.gen(st, P(0), desc=f"出账 {P(0)}（起租当天手工出账，水费已先录）")
    s.x_bill("A", "rent", P(0), 500 + D("7.5"), 0, "unpaid", f="租金 1000×15÷30 = 500.00 + 水费 7.50 = 507.50", lines={"rent": 500, "water": "7.50"},
             due_date=st, eff="overdue", note="逾期 13 天")
    s.x_water(P(0), "A", adults=None, children=None, adult_price=None, child_price=None, amount="7.50", f="直接填金额：人数/单价为空")

    s = Scenario("SC-22", "水费纯大人 + 价格快照（调价不影响已录）", "C", "3 个大人：8 月 3×15 = 45；9/5 把大人单价调到 20 后录 9 月 = 60；8 月仍 45（快照 15）")
    s.room(1000)
    s.rule("水费 = 大人×大人单价 + 小孩×小孩单价，单价存快照；小孩省略 = 0", "调价（系统参数）不改变已录记录")
    s.bb("UTILITY-019", "UTILITY-021")
    s.note("9/5 的调价与复原都在同一步里完成（单价临时改成 20 再改回 15），不影响其他场景。")
    st = M(-1, 1)
    s.sign("A", st, st, year_end(st), 1000, deposit=0, e_dep=0, adults=3, children=0)
    s.water(M(-1, 1), P(-1), "A", adults=3)
    s.pay(M(-1, 3), "A", 1045, type="rent", period=P(-1), desc="收 8 月账单 1045.00")

    def reprice_water(c: Ctx, sc: Scenario):
        c.call("PUT", "/config", json={"items": {"water_fee_per_adult": "20"}})
        data = c.call("POST", "/water-charges/batch", json={"period": P(0), "items": [{"lease_id": sc.lid("A"), "adults": 3}]})
        if data["errors"]:
            raise SeedError(f"{sc.no} 调价后录水费失败：{data['errors']}")
        c.call("PUT", "/config", json={"items": {"water_fee_per_adult": "15"}})

    s.custom(M(0, 5), P_AFTER, "9/5 临时把大人单价改为 20，录 9 月水费大人 3 人，再改回 15", reprice_water)
    s.x_bill("A", "rent", P(-1), 1045, 1045, "paid", f="1000 + 3×15 = 1045.00", lines={"rent": 1000, "water": 45})
    s.x_bill("A", "rent", P(0), 1060, 0, "unpaid", f="1000 + 3×20（9/5 单价）= 1060.00", lines={"rent": 1000, "water": 60}, eff="overdue", note="逾期 28 天")
    s.x_water(P(-1), "A", adults=3, children=0, adult_price=15, child_price=5, amount=45, f="3×15 + 0×5 = 45.00，快照单价 15/5")
    s.x_water(P(0), "A", adults=3, children=0, adult_price=20, child_price=5, amount=60, f="3×20 + 0×5 = 60.00，快照单价 20/5")

    s = Scenario("SC-23", "历史水表读数的老账期 + 水费记录叠加", "C", "上线前录的水表读数 10 吨×4.50 = 45 与水费记录 5.00 叠加：5 月水费行 50.00，账单 850.00")
    s.room(800, water_price="4.50")
    s.rule("某账期水费 = 历史水表读数金额 + 水费记录金额（water_fee.utility_amounts）", "历史水表读数仍可修改并同步账单；不能再新录水表读数")
    s.bb("UTILITY-026", "UTILITY-025")
    s.note("历史水表读数接口已退役（water_reading_retired），按「上线前就存在的数据」直接写入 meter_reading，再用 PUT 同值触发同步。")
    st = M(-4, 1)
    s.sign("A", st, st, year_end(st), 800, deposit=800, e_dep=0)
    s.pay(st, "A", 800, type="deposit", desc="收押金 800")

    def legacy(c: Ctx, sc: Scenario):
        with SessionLocal() as db:
            price = Decimal("4.50")
            db.add(MeterReading(room_id=sc.room_id, lease_id=None, meter_type="water", reading=Decimal("100.00"),
                                previous_reading=None, usage_amount=None, unit_price=price, amount=None,
                                reading_date=M(-5, 30), billing_month=P(-5)))
            usage = Decimal("10.00")
            db.add(MeterReading(room_id=sc.room_id, lease_id=sc.lid("A"), meter_type="water", reading=Decimal("110.00"),
                                previous_reading=Decimal("100.00"), usage_amount=usage, unit_price=price,
                                amount=q(usage * price), reading_date=M(-4, 31), billing_month=P(-4)))
            db.commit()
            rid = db.query(MeterReading.id).filter(MeterReading.room_id == sc.room_id, MeterReading.billing_month == P(-4),
                                                  MeterReading.meter_type == "water").first()[0]
        c.call("PUT", f"/meter-readings/{rid}", json={"reading": "110.00"})  # 同值保存 → 同步承载账单

    s.custom(M(-4, 31), P_INPUT, "5/31 写入历史水表读数（基准 100、本月 110，10 吨×4.50 = 45.00），并同值保存触发同步", legacy)
    s.water(M(-4, 31), P(-4), "A", amount="5.00", desc="5/31 录 5 月水费记录：直接填金额 5.00")
    s.pay(M(-3, 2), "A", 850, type="rent", period=P(-4), desc="收 5 月账单 850.00")
    for m in (-3, -2, -1):
        s.pay(M(m, 3), "A", 800, type="rent", period=P(m), desc=f"收 {P(m)} 租金 800")
    s.x_bill("A", "rent", P(-4), 850, 850, "paid", f="租金 800 + 水费（历史读数 10吨×4.50=45.00 + 水费记录 5.00 = 50.00）= 850.00",
             lines={"rent": 800, "water": 50})
    s.x_bill("A", "rent", P(0), 800, 0, "unpaid", f="9 月无水费记录：800.00", lines={"rent": 800}, eff="overdue", note="逾期 28 天")
    s.x_meter(P(-4), lease="A", reading=110, prev=100, usage=10, price="4.50", amount=45, meter="water", f="历史水表：10 吨×4.50 = 45.00")
    s.x_water(P(-4), "A", adults=None, children=None, adult_price=None, child_price=None, amount=5, f="水费记录（直接填金额）5.00")
    s.x_dep("A", 800)
    s.x_rents("A", [P(-3), P(-2), P(-1)], 800)

    s = Scenario("SC-57", "院落默认电价 2.00（场景二院，房间不覆盖）+ 读数三位小数先量化", "C",
                 "场景二院电价 2.00：8 月用量 30 度 = 60.00；9 月读数录 150.005 → 落库 150.01，用量 20.01 度 = 40.02")
    s.room(800, courtyard=2)
    s.rule("房间没填电价时取所在院落的默认电价（这里是 2.00，与场景一院的 1.50 不同）",
           "读数统一两位小数：入参多于两位先 HALF_UP 量化再算用量与金额，落库读数、用量 × 单价、金额三者恒等（U-15）")
    s.bb("UTILITY-001", "UTILITY-006")
    st = M(-1, 1)
    s.sign("A", st, st, year_end(st), 800, deposit=800, e_dep=0)
    s.pay(st, "A", 800, type="deposit", desc="收押金 800")
    s.reading(M(-2, 31), 100, desc="7/31 抄基准读数 100")
    s.reading(M(-1, 30), 130)
    s.reading(M(0, 28), "150.005", desc="9/28 抄表录入 150.005（三位小数）")
    s.pay(M(0, 2), "A", 860, type="rent", period=P(-1), desc="收 8 月账单 860.00")
    s.x_dep("A", 800)
    s.x_bill("A", "rent", P(-1), 860, 860, "paid", f="800 + 30度×2.00 = 60.00 = 860.00", lines={"rent": 800, "electric": 60})
    s.x_bill("A", "rent", P(0), "840.02", 0, "unpaid", f="800 + 20.01度×2.00 = 40.02 = 840.02", lines={"rent": 800, "electric": "40.02"},
             eff="overdue", note="应缴日 9/1，逾期 28 天")
    s.x_meter(P(-1), lease="A", reading=130, prev=100, usage=30, price="2.00", amount=60, f="30 度×2.00（院落价）")
    s.x_meter(P(0), lease="A", reading="150.01", prev=130, usage="20.01", price="2.00", amount="40.02",
              f="150.005 → HALF_UP 量化为 150.01；用量 20.01 度 ×2.00 = 40.02（若按 150.005 算会得 40.01，与落库用量×单价差 1 分）")

    s = Scenario("SC-24", "手工减免不被抄表重算冲掉", "C", "8 月综合账单 1150 → 手工减到 1050（discount −100）→ 改读数后 1080，减免保留")
    s.room(1000)
    s.rule("手工减免记成独立 discount 行（ADR-0002），抄表重算水电时保留", "amount_due = 行项目之和（含负数 discount）")
    s.bb("REPORT-001")
    st = M(-1, 1)
    s.sign("A", st, st, year_end(st), 1000, deposit=0, e_dep=0)
    s.reading(M(-2, 31), 1000, desc="7/31 抄基准读数 1000")
    s.reading(M(-1, 30), 1100)
    s.adjust_bill(M(-1, 31), "A", 1050, period=P(-1), desc="8/31 把 8 月账单从 1150.00 手工调到 1050.00（discount −100）")
    s.reading_fix(M(0, 5), P(-1), 1120, desc="9/5 更正 8 月读数 1100 → 1120（用量 120）")
    s.pay(M(0, 6), "A", 1080, type="rent", period=P(-1), desc="收 8 月账单 1080.00")
    s.reading(M(0, 28), 1140)
    s.x_bill("A", "rent", P(-1), 1080, 1080, "paid", f="租金 1000 + 电费 120度×1.5=180.00 + 减免 −100 = 1080.00",
             lines={"rent": 1000, "electric": 180, "discount": -100})
    s.x_bill("A", "rent", P(0), 1030, 0, "unpaid", f="租金 1000 + 电费 (1140−1120)=20度×1.5=30.00 = 1030.00", lines={"rent": 1000, "electric": 30}, eff="overdue", note="逾期 28 天")
    s.x_meter(P(-1), lease="A", reading=1120, prev=1000, usage=120, price="1.50", amount=180, f="更正后 120 度×1.50 = 180.00")
    s.x_meter(P(0), lease="A", reading=1140, prev=1120, usage=20, price="1.50", amount=30, f="链上上次读数是更正后的 1120：20 度×1.50 = 30.00")

    # ------------------------------------------------------------------ D 押金
    s = Scenario("SC-25", "房屋押金 + 电费押金（默认 300）已收齐", "D", "押金 1500 + 默认电费押金 300 各开一张押金单，均已收；合同详情 deposit_paid=1500、electric_deposit_paid=300")
    s.room(1000)
    s.rule("签约不填电费押金 → 取系统参数默认 300，另开一张押金类账单（行项目 electric_deposit）", "押金与电费押金分开收款；押金不计收入")
    s.bb("DEPOSIT-001", "DEPOSIT-013")
    st = M(-2, 1)
    s.sign("A", st, st, year_end(st), 1000, deposit=1500, e_dep=None)
    s.pay(st, "A", 1500, type="deposit", line="deposit", desc="收房屋押金 1500")
    s.pay(st, "A", 300, type="deposit", line="electric_deposit", desc="收电费押金 300")
    for m in (-2, -1, 0):
        s.pay(M(m, 3), "A", 1000, type="rent", period=P(m), desc=f"收 {P(m)} 租金 1000")
    s.x_bill("A", "deposit", None, 1500, 1500, "paid", line="deposit", f="房屋押金 1500", lines={"deposit": 1500})
    s.x_bill("A", "deposit", None, 300, 300, "paid", line="electric_deposit", f="电费押金 300（系统默认）", lines={"electric_deposit": 300})
    s.x_lease("A", electric_deposit=300, deposit_paid=1500, electric_deposit_paid=300, deposit_total_paid=1800)
    s.x_rents("A", [P(-2), P(-1), P(0)], 1000)

    s = Scenario("SC-26", "押金只收一部分（房屋 800/2000，电费 100/300）", "D", "两张押金单都只收了一部分：合同详情 deposit_paid=800、electric_deposit_paid=100；余额逾期 90 天")
    s.room(1000)
    s.rule("实收押金按账单实收算，不按合同约定数字", "押金类账单也进逾期（应缴日 = 起租日）")
    s.bb("DEPOSIT-003")
    st = M(-2, 1)
    s.sign("A", st, st, year_end(st), 1000, deposit=2000, e_dep=300)
    s.pay(st, "A", 800, type="deposit", line="deposit", desc="收房屋押金 800（部分）")
    s.pay(st, "A", 100, type="deposit", line="electric_deposit", desc="收电费押金 100（部分）")
    for m in (-2, -1, 0):
        s.pay(M(m, 3), "A", 1000, type="rent", period=P(m), desc=f"收 {P(m)} 租金 1000")
    s.x_bill("A", "deposit", None, 2000, 800, "partial", line="deposit", due_date=M(-2, 1), f="应收 2000，实收 800，余额 1200", eff="overdue", note="应缴日 7/1，逾期 90 天（61-90 天桶的边界）")
    s.x_bill("A", "deposit", None, 300, 100, "partial", line="electric_deposit", due_date=M(-2, 1), f="应收 300，实收 100，余额 200", eff="overdue", note="逾期 90 天")
    s.x_lease("A", electric_deposit=300, deposit_paid=800, electric_deposit_paid=100, deposit_total_paid=900)
    s.x_rents("A", [P(-2), P(-1), P(0)], 1000)

    s = Scenario("SC-27", "押金与电费押金都未收", "D", "押金 1000、电费押金 300 都没收：deposit_paid=0、electric_deposit_paid=0；退租时一分都不退")
    s.room(1000)
    s.rule("没收到的押金不算押金（退租按实收）")
    s.bb("DEPOSIT-001")
    st = M(-1, 1)
    s.sign("A", st, st, year_end(st), 1000, deposit=1000, e_dep=300)
    s.pay(M(-1, 3), "A", 1000, type="rent", period=P(-1), desc="收 8 月租金 1000")
    s.pay(M(0, 3), "A", 1000, type="rent", period=P(0), desc="收 9 月租金 1000")
    s.x_bill("A", "deposit", None, 1000, 0, "unpaid", line="deposit", due_date=M(-1, 1), f="应收 1000，未收", eff="overdue", note="应缴日 8/1，逾期 59 天")
    s.x_bill("A", "deposit", None, 300, 0, "unpaid", line="electric_deposit", due_date=M(-1, 1), f="应收 300，未收", eff="overdue", note="逾期 59 天")
    s.x_lease("A", deposit_paid=0, electric_deposit_paid=0, deposit_total_paid=0)
    s.x_rents("A", [P(-1), P(0)], 1000)

    s = Scenario("SC-28", "电费押金填 0：不开单", "D", "签约电费押金填 0 = 明确不收：不生成电费押金单，合同 electric_deposit=0")
    s.room(1000)
    s.rule("电费押金 0 是明确约定「不收」，与 NULL（老合同未约定）不同")
    s.bb("DEPOSIT-014")
    st = M(-1, 1)
    s.sign("A", st, st, year_end(st), 1000, deposit=1000, e_dep=0)
    s.pay(st, "A", 1000, type="deposit", desc="收押金 1000")
    for m in (-1, 0):
        s.pay(M(m, 3), "A", 1000, type="rent", period=P(m), desc=f"收 {P(m)} 租金 1000")
    s.x_count("A", "deposit", 1, f="只有房屋押金一张")
    s.x_lease("A", electric_deposit=0, deposit_paid=1000, electric_deposit_paid=0)
    s.x_dep("A", 1000)
    s.x_rents("A", [P(-1), P(0)], 1000)

    s = Scenario("SC-29", "老合同：电费押金 NULL（上线前未约定，补开候选）", "D", "合同 electric_deposit=NULL，没有电费押金单；补开预览（dry_run）会列出它")
    s.room(900)
    s.rule("NULL = 功能上线前未约定，≠ 0；补开电费押金只针对 NULL 的仍占用合同（预览可重复、不开单）")
    s.bb("DEPOSIT-018")
    s.note("本库里唯一的 NULL 合同；请只用 dry_run=true 预览，别执行补开（执行会给它开一张 300 的单）。")
    st = M(-3, 1)
    s.sign_legacy("A", st, st, year_end(st), 900, deposit=900)
    s.pay(st, "A", 900, type="deposit", desc="收押金 900")
    for m in (-3, -2, -1, 0):
        s.pay(M(m, 3), "A", 900, type="rent", period=P(m), desc=f"收 {P(m)} 租金 900")
    s.x_count("A", "deposit", 1, f="只有房屋押金一张，没有电费押金单")
    s.x_lease("A", electric_deposit=None, deposit_paid=900, electric_deposit_paid=0)
    s.x_backfill("A", f="POST /system/electric-deposit-backfill?dry_run=true → count=1，amount=300.00，名单含本合同")
    s.x_dep("A", 900)
    s.x_rents("A", [P(-3), P(-2), P(-1), P(0)], 900)

    s = Scenario("SC-30", "续约：涨租、涨押金、涨电费押金", "D", "A 合同 3/1~8/31（租 1000/押 1000/电押 300）；8/20 续约 B（租 1100/押 1500/电押 400）：差额单 500 与 100")
    s.room(1000)
    s.rule("续约沿用押金不重复收，上调只就差额开单（备注「续约押金差额」），应缴日 = max(新合同起租日, 今天)", "实收押金沿接续链继承：B 的 deposit_paid = A 的 1000 + B 差额单已收 500",
           "续约合同的月租按新租金出账")
    s.bb("DEPOSIT-004", "DEPOSIT-010", "DEPOSIT-015")
    st = M(-6, 1)
    a_end = M(-1, 31)
    s.sign("A", st, st, a_end, 1000, deposit=1000, e_dep=300)
    s.pay(st, "A", 1000, type="deposit", line="deposit", desc="收房屋押金 1000")
    s.pay(st, "A", 300, type="deposit", line="electric_deposit", desc="收电费押金 300")
    for m in (-6, -5, -4, -3, -2, -1):
        s.pay(M(m, 3), "A", 1000, type="rent", period=P(m), desc=f"收 {P(m)} 租金 1000")
    b_end = shift_year(a_end, 1)
    s.renew(M(-1, 20), "A", "B", b_end, rent=1100, deposit=1500, e_dep=400,
            desc=f"8/20 续约：A → B（{iso(M(0, 1))} ~ {iso(b_end)}），月租 1100，押金 1500（+500），电费押金 400（+100）")
    s.pay(M(0, 2), "B", 1100, type="rent", period=P(0), desc="收 B 的 9 月租金 1100")
    s.pay(M(0, 3), "B", 500, type="deposit", line="deposit", desc="收 B 的押金差额 500")
    s.x_bill("B", "deposit", None, 500, 500, "paid", line="deposit", f="押金差额 1500 − 1000 = 500", due_date=M(0, 1))
    s.x_bill("B", "deposit", None, 100, 0, "unpaid", line="electric_deposit", f="电费押金差额 400 − 300 = 100，未收", due_date=M(0, 1), eff="overdue", note="应缴日 9/1，逾期 28 天")
    s.x_bill("B", "rent", P(0), 1100, 1100, "paid", f="新月租 1100，整月", lines={"rent": 1100})
    s.x_lease("B", status="active", deposit=1500, electric_deposit=400, deposit_paid=1500, electric_deposit_paid=300, deposit_total_paid=1800,
              f="B 的 deposit_paid = A 的 1000 + 差额单 500；electric_deposit_paid = A 的 300 + 差额单 0（未收）")
    s.x_lease("A", status="terminated", checkout_date=a_end.isoformat())
    s.x_dep("A", 1000)
    s.x_dep("A", 300, line="electric_deposit")
    s.x_rents("A", [P(m) for m in range(-6, 0)], 1000)

    # ------------------------------------------------------------------ E 收款/逾期/手工单
    s = Scenario("SC-31", "收款：部分、分次收清、同日多笔、幂等重放、1 分钱", "E", "8 月分 4 笔收清（含同一天 3 笔、幂等重放）；9 月只收 0.01，欠 999.99")
    s.room(1000)
    s.rule("收款可部分、可多笔累计，已收 = 流水之和", "同一幂等键重放只产生 1 条流水", "超过剩余应缴被拒（pay_over_remaining）")
    s.bb("PAY-002", "PAY-003", "PAY-006", "MONEY-005", "PAY-004")
    st = M(-1, 1)
    s.sign("A", st, st, year_end(st), 1000, deposit=0, e_dep=0)
    s.pay(M(-1, 5), "A", 300, period=P(-1), key="SC31-a", replay=True, desc="8/5 收 300.00（幂等键 SC31-a，随后重放一次：不应多出流水）")
    s.pay(M(-1, 5), "A", 200, period=P(-1), key="SC31-b", method="wechat", desc="8/5 同日再收 200.00（微信）")
    s.pay(M(-1, 5), "A", 100, period=P(-1), key="SC31-c", method="alipay", desc="8/5 同日再收 100.00（支付宝）")
    s.pay(M(-1, 20), "A", 400, period=P(-1), method="bank", desc="8/20 收 400.00（银行转账），累计 1000 结清")
    s.pay(M(0, 3), "A", "0.01", period=P(0), desc="9/3 收 0.01（1 分钱，partial）")
    s.pay(M(0, 4), "A", 1000, period=P(0), expect_error="pay_over_remaining", desc="9/4 尝试收 1000.00（剩余应缴 999.99）：预期被拒 pay_over_remaining")
    s.x_bill("A", "rent", P(-1), 1000, 1000, "paid", f="300 + 200 + 100 + 400 = 1000.00，4 条流水（含同日 3 笔）",
             pays=[(300, "in", "cash"), (200, "in", "wechat"), (100, "in", "alipay"), (400, "in", "bank")])
    s.x_bill("A", "rent", P(0), 1000, "0.01", "partial", f="只收 0.01，余额 999.99；超收 1000.00 被拒、未产生流水", pays=[("0.01", "in", "cash")],
             eff="overdue", note="余额 999.99，应缴日 9/1，逾期 28 天")

    s = Scenario("SC-32", "逾期账龄边界（宽限 0 天）：1/30/31/60/61/90/91 天及未逾期", "E", "用手工单精确造出逾期 1、30、31、60、61、90、91 天，以及应缴日=今天、明天各一张（均不逾期）")
    s.room(500)
    s.rule("逾期 = 应缴日 + 宽限天数 < 今天；应缴日=今天不逾期", "账龄桶 1-30 / 31-60 / 61-90 / 90 天以上，边界日归入左侧桶（30→1-30，31→31-60，90→61-90，91→90 天以上）")
    s.bb("OVERDUE-001", "OVERDUE-002", "OVERDUE-008")
    s.note("宽限天数（系统参数 overdue_grace_days）造数据时为默认 0。把它改成 3 后各单的逾期天数各减 3，见文档表格。",
           "该合同的 6~9 月租金单均已收，本合同的逾期金额只来自这 9 张手工「其他」单。")
    st = M(-3, 1)
    s.sign("A", st, st, year_end(st), 500, deposit=0, e_dep=0)
    for m in (-3, -2, -1, 0):
        s.pay(M(m, 2), "A", 500, type="rent", period=P(m), desc=f"收 {P(m)} 租金 500")
    ages = [(1, 101), (30, 130), (31, 131), (60, 160), (61, 161), (90, 190), (91, 191)]
    for days, amt in ages:
        s.manual_bill(M(0, 28), "A", "other", amt, T - timedelta(days=days), remark=f"账龄边界：逾期 {days} 天")
    s.manual_bill(M(0, 28), "A", "other", 100, T, remark="账龄边界：应缴日=今天")
    s.manual_bill(M(0, 28), "A", "other", 150, T + timedelta(days=1), remark="账龄边界：应缴日=明天")
    for days, amt in ages:
        bucket = "1-30 天" if days <= 30 else "31-60 天" if days <= 60 else "61-90 天" if days <= 90 else "90 天以上"
        s.x_bill("A", "other", None, amt, 0, "unpaid", due_date=T - timedelta(days=days), eff="overdue",
                 f=f"应缴日 = 今天 − {days} 天，逾期 {days} 天 → {bucket}桶", lines={"other": amt})
    s.x_bill("A", "other", None, 100, 0, "unpaid", due_date=T, eff="unpaid", f="应缴日 = 今天：不逾期", lines={"other": 100})
    s.x_bill("A", "other", None, 150, 0, "unpaid", due_date=T + timedelta(days=1), eff="unpaid", f="应缴日 = 明天：不逾期", lines={"other": 150})
    s.x_rents("A", [P(-3), P(-2), P(-1), P(0)], 500)

    s = Scenario("SC-33", "已作废账单不进逾期与汇总", "E", "作废一张未收的 200 手工单；另有未收的赔偿 300（逾期）、已收的 50（作废被拒）")
    s.room(800)
    s.rule("作废单不计入应收/逾期；已有收款的账单不能作废（bill_void_has_payments）", "作废只改状态，金额不动")
    s.bb("OVERDUE-006", "PAY-009")
    st = M(0, 1)
    s.sign("A", st, st, year_end(st), 800, deposit=0, e_dep=0)
    s.manual_bill(M(0, 3), "A", "other", 200, M(0, 5), remark="将被作废")
    s.void_bill(M(0, 4), "A", type="other", due=M(0, 5), desc="9/4 作废 200 的手工单")
    s.manual_bill(M(0, 8), "A", "other", 50, M(0, 9), remark="已收")
    s.pay(M(0, 9), "A", 50, type="other", due=M(0, 9), desc="9/9 收 50")
    s.void_bill(M(0, 10), "A", type="other", due=M(0, 9), expect_error="bill_void_has_payments", desc="9/10 尝试作废已收的 50：预期被拒 bill_void_has_payments")
    s.manual_bill(M(0, 8), "A", "compensation", 300, M(0, 10), remark="损坏赔偿，未收")
    s.x_bill("A", "other", None, 200, 0, "voided", due_date=M(0, 5), voided=True, f="作废：金额保留 200，状态 voided，不进逾期", lines={"other": 200})
    s.x_bill("A", "other", None, 50, 50, "paid", due_date=M(0, 9), f="已收 50，作废被拒")
    s.x_bill("A", "compensation", None, 300, 0, "unpaid", due_date=M(0, 10), eff="overdue", f="赔偿 300 未收，逾期 19 天", lines={"compensation": 300})
    s.x_bill("A", "rent", P(0), 800, 0, "unpaid", f="9 月租金 800 未收", eff="overdue", lines={"rent": 800}, note="逾期 28 天")

    s = Scenario("SC-34", "手工开单（赔偿/其他）+ 手工减免", "E", "7/1 起租；8 月手工赔偿 450 已收；9 月租金手工减到 900 后已收；9/10 手工「其他」120 未收")
    s.room(1000)
    s.rule("手工单类型只能是 赔偿/其他/水/电/燃气/网费；赔偿记 compensation 行、其他记 other 行", "手工减免 = 独立 discount 行，应收 = 行项目之和")
    s.bb("MONEY-010", "REPORT-001")
    st = M(-2, 1)
    s.sign("A", st, st, year_end(st), 1000, deposit=0, e_dep=0)
    for m in (-2, -1):
        s.pay(M(m, 3), "A", 1000, type="rent", period=P(m), desc=f"收 {P(m)} 租金 1000")
    s.manual_bill(M(-1, 3), "A", "compensation", 450, M(-1, 5), remark="门锁损坏赔偿")
    s.pay(M(-1, 6), "A", 450, type="compensation", due=M(-1, 5), desc="8/6 收赔偿 450")
    s.adjust_bill(M(0, 2), "A", 900, period=P(0), desc="9/2 把 9 月租金单手工调到 900.00（discount −100）")
    s.pay(M(0, 20), "A", 900, type="rent", period=P(0), desc="9/20 收 9 月租金 900.00")
    s.manual_bill(M(0, 8), "A", "other", 120, M(0, 10), remark="公共水电分摊")
    s.x_bill("A", "compensation", None, 450, 450, "paid", due_date=M(-1, 5), f="手工赔偿 450 已收", lines={"compensation": 450})
    s.x_bill("A", "rent", P(0), 900, 900, "paid", f="租金 1000 + 减免 −100 = 900.00，已收 900", lines={"rent": 1000, "discount": -100})
    s.x_bill("A", "other", None, 120, 0, "unpaid", due_date=M(0, 10), eff="overdue", f="手工其他 120 未收，逾期 19 天", lines={"other": 120})
    s.x_rents("A", [P(-2), P(-1)], 1000)

    s = Scenario("SC-35", "报修转租客收费单（含改费用、重开工单）", "E", "9/10 报修、9/12 完成并由租客承担 180 → 自动开赔偿账单；9/13 改费用为 200；9/15 收 100")
    s.room(1000)
    s.rule("工单「完成 + 租客承担」自动开一张赔偿账单（compensation）；账单未收款时改工单费用会同步账单（Charges 唯一写入口）", "已有收款则不允许改费用/承担方")
    s.bb()
    st = M(-2, 1)
    s.sign("A", st, st, year_end(st), 1000, deposit=0, e_dep=0)
    for m in (-2, -1, 0):
        s.pay(M(m, 3), "A", 1000, type="rent", period=P(m), desc=f"收 {P(m)} 租金 1000")

    def repair_open(c: Ctx, sc: Scenario):
        sc.vars["order"] = c.call("POST", "/repairs", json={
            "room_id": sc.room_id, "category": "door_window", "title": "窗户玻璃破裂", "description": "租客不慎打碎"})["id"]

    def repair_done(c: Ctx, sc: Scenario):
        c.call("PUT", f"/repairs/{sc.vars['order']}", json={"status": "done", "cost": "180.00", "cost_bearer": "tenant"})

    def repair_reopen_fix(c: Ctx, sc: Scenario):
        c.call("PUT", f"/repairs/{sc.vars['order']}", json={"status": "processing", "cost": "200.00"})
        c.call("PUT", f"/repairs/{sc.vars['order']}", json={"status": "done"})

    s.custom(M(0, 10), P_AFTER, "9/10 登记报修：窗户玻璃破裂", repair_open)
    s.custom(M(0, 12), P_AFTER, "9/12 工单完成，费用 180.00 由租客承担 → 自动开维修费账单", repair_done)
    s.custom(M(0, 13), P_AFTER, "9/13 重新打开工单、费用改为 200.00（账单同步），再次完成", repair_reopen_fix)
    s.pay(M(0, 15), "A", 100, type="compensation", desc="9/15 收维修费 100.00（部分）")
    s.x_bill("A", "compensation", P(0), 200, 100, "partial", f="维修费 200.00（先 180，改费用后同步为 200）；已收 100.00，余额 100.00",
             lines={"compensation": 200}, due_date=M(0, 12), eff="overdue", note="应缴日 9/12，逾期 17 天")
    s.x_rents("A", [P(-2), P(-1), P(0)], 1000)

    # ------------------------------------------------------------------ F 退租
    s = Scenario("SC-36", "押金不够抵欠缴：应退为负（租客另付）", "F", "押金 500；8 月欠 1000、9 月折算 666.67 未收；押金先抵 8 月 500，应退 −1166.67，不开退款单", room_end="vacant")
    s.room(1000)
    s.rule("出账周期单（租金/水电杂费）只算退租账期及之前（手工单不论账期都算，见 SC-12/13）；押金先抵老账；押金不够时应退为负、不开退款单，剩余欠缴照常追缴（仍进逾期）",
           "应退 = 押金 − 欠缴 − 赔偿 + 多缴")
    s.bb("CHECKOUT-005")
    st = M(-3, 1)
    s.sign("A", st, st, year_end(st), 1000, deposit=500, e_dep=0)
    s.pay(st, "A", 500, type="deposit", desc="收押金 500")
    for m in (-3, -2):
        s.pay(M(m, 3), "A", 1000, type="rent", period=P(m), desc=f"收 {P(m)} 租金 1000")
    co = M(0, 20)
    s.checkout(co, "A")
    sep = pr(1000, 20, 30)
    s.x_bill("A", "rent", P(-1), 1000, 500, "partial", f="8 月欠 1000 未收；退租押金抵扣 500.00 → 已收 500.00，余额 500.00",
             pays=[(500, "in", "deposit")], eff="overdue", note="余额 500.00，应缴日 8/1，逾期 59 天")
    s.x_bill("A", "rent", P(0), 1000, 0, "voided", voided=True, f="9/1 出的整月单，退租时作废")
    s.x_bill("A", "rent", P(0), sep, 0, "unpaid", f="9 月结算单 1000×20÷30 = 666.67（9/1~9/20 共 20 天），押金已用尽，未抵扣", due_date=co,
             eff="overdue", note="应缴日 9/20，逾期 9 天")
    s.x_count("A", "deposit_refund", 0, f="不开退款单")
    s.x_bill("A", "deposit", None, 500, 500, "paid", line="deposit", f="押金单 500 已收")
    s.x_checkout("A", deposit=500, electric_deposit=0, unpaid_total=1000 + sep, compensation=0, overpaid=0, refund=D(500) - 1000 - sep,
                 prorated_rent=sep, occupied_days=20, f="欠缴 = 8 月 1000 + 9 月结算 666.67 = 1666.67；应退 500 − 1666.67 = −1166.67")
    s.x_rents("A", [P(-3), P(-2)], 1000)

    s = Scenario("SC-37", "带赔偿退租：赔偿落成赔偿单、押金抵扣", "F", "押金 2000，9 月租金已收整月；9/10 退租并赔偿 300：多缴 666.67，应退 2000−300+666.67 = 2366.67", room_end="vacant")
    s.room(1000)
    s.rule("退租参数 compensation 开成一张赔偿单（账期=退租账期，应缴日=退租日），由押金抵扣（计入收入）", "应退 = 押金 − 欠缴 − 赔偿单 + 多缴")
    s.bb("CHECKOUT-004b")
    st = M(-2, 1)
    s.sign("A", st, st, year_end(st), 1000, deposit=2000, e_dep=0)
    s.pay(st, "A", 2000, type="deposit", desc="收押金 2000")
    for m in (-2, -1, 0):
        s.pay(M(m, 3), "A", 1000, type="rent", period=P(m), desc=f"收 {P(m)} 租金 1000")
    co = M(0, 10)
    s.checkout(co, "A", compensation=300, remark="门锁损坏")
    s.refund(M(0, 12), "A", None, desc="9/12 登记退款：全额")
    fair = pr(1000, 10, 30)
    over = D(1000) - fair
    refund_amt = D(2000) - 300 + over
    s.x_bill("A", "rent", P(0), fair, 1000, "paid", f="已收整月 1000；折算 1000×10÷30 = 333.33（应收降到公平值）；多缴 666.67",
             lines={"rent": fair}, meta={"overpaid_out": float(over)})
    s.x_bill("A", "compensation", P(0), 300, 300, "paid", f="退租赔偿单 300，押金抵扣结清（pay_method=deposit）", due_date=co, pays=[(300, "in", "deposit")], lines={"compensation": 300})
    s.x_bill("A", "deposit_refund", P(0), refund_amt, refund_amt, "paid", f="押金 2000 − 赔偿 300 + 多缴 666.67 = 2366.67", meta={"overpaid": float(over)})
    s.x_checkout("A", deposit=2000, electric_deposit=0, unpaid_total=0, compensation=300, overpaid=over, refund=refund_amt, prorated_rent=fair, occupied_days=10)
    s.x_dep("A", 2000)
    s.x_rents("A", [P(-2), P(-1)], 1000)

    s = Scenario("SC-38", "当月已收整月租金 + 水费后带终读月中退租：不 floor，多缴退还（分两次）", "F",
                 "9 月综合单 1015（租金 1000 + 水费 15）已收；9/20 带终读退租：公平值 666.67+15+60 = 741.67，多缴 273.33，应退 1273.33",
                 room_end="vacant")
    s.room(1000)
    s.rule("退租重算已收款的承载单：行项目改写成真实构成（租金折算 + 当月水费 + 终读电费），应收就是公平值，**不 floor 到已收**（U-04）",
           "已收高出公平值的部分是多缴：记在来源单 detail.overpaid_out，随押金退还单退回（退款单 detail.overpaid）",
           "公平值里的电费可能高于原单（原单 9/1 出账时还没有 9 月读数）：应收 1015 → 741.67 是净结果")
    s.bb("CHECKOUT-001b", "CHECKOUT-003", "CHECKOUT-015", "REPORT-010", "REFUND-002")
    st = M(-2, 1)
    s.sign("A", st, st, year_end(st), 1000, deposit=1000, e_dep=0)
    s.pay(st, "A", 1000, type="deposit", desc="收押金 1000")
    s.reading(M(-3, 30), 500, desc="6/30 抄基准读数 500")
    for m in (-2, -1, 0):
        s.water(M(m, 1), P(m), "A", adults=1)
    s.reading(M(-2, 30), 560)
    s.reading(M(-1, 30), 640)
    s.pay(M(-1, 2), "A", 1105, type="rent", period=P(-2), desc="收 7 月账单 1105.00")
    s.pay(M(0, 2), "A", 1135, type="rent", period=P(-1), desc="收 8 月账单 1135.00")
    s.pay(M(0, 3), "A", 1015, type="rent", period=P(0), desc="9/3 收 9 月账单 1015.00（整月租金 + 水费）")
    co = M(0, 20)
    s.checkout(co, "A", electric_reading=680)
    fair_rent, el = pr(1000, 20, 30), D("1.5") * 40
    fair = fair_rent + 15 + el
    over = D(1015) - fair
    s.refund(M(0, 22), "A", 1000, desc="9/22 登记退款 1000.00（第 1 次）")
    s.refund(M(0, 25), "A", None, desc=f"9/25 登记退款：剩余全部（{q(D(1000) + over - 1000)}）")
    s.x_dep("A", 1000)
    s.x_bill("A", "rent", P(-2), 1105, 1105, "paid", f="1000 + 水费 15 + 60度×1.5 = 90.00 = 1105.00", lines={"rent": 1000, "water": 15, "electric": 90})
    s.x_bill("A", "rent", P(-1), 1135, 1135, "paid", f="1000 + 水费 15 + 80度×1.5 = 120.00 = 1135.00", lines={"rent": 1000, "water": 15, "electric": 120})
    s.x_bill("A", "rent", P(0), fair, 1015, "paid", lines={"rent": fair_rent, "water": 15, "electric": el}, meta={"overpaid_out": float(over)},
             f="原单 1015 已收；退租改写为 租金 1000×20÷30 = 666.67 + 水费 15 + 电费 (680−640)=40度×1.5 = 60.00 = 741.67；多缴 1015 − 741.67 = 273.33")
    s.x_bill("A", "deposit_refund", P(0), D(1000) + over, D(1000) + over, "paid", meta={"overpaid": float(over)},
             pays=[(1000, "out", "cash"), (over, "out", "cash")], f="押金 1000 + 多缴 273.33 = 1273.33；分 1000 + 273.33 两次退")
    s.x_meter(P(0), lease="A", reading=680, prev=640, usage=40, price="1.50", amount=el, f="终读 680 − 8/30 的 640 = 40 度 ×1.50 = 60.00")
    s.x_water(P(0), "A", adults=1, children=0, adult_price=15, child_price=5, amount=15, f="9/1 录入：1×15 = 15.00")
    s.x_bucket("A", "rent", P(0), rent=fair_rent, utility=D(15) + el, other=0, returned=over,
               f="按真实构成：租金 666.67、水电 75.00（多缴 273.33 全是预收租金，退回后从租金桶冲掉）")
    s.x_checkout("A", deposit=1000, electric_deposit=0, unpaid_total=0, compensation=0, overpaid=over, refund=D(1000) + over,
                 prorated_rent=fair_rent, occupied_days=20, manual=[])

    s = Scenario("SC-39", "补办退租（D6）：退租账期之后已录的水费删除、读数解除归属、9 月单作废", "F",
                 "租客 8/20 已搬走，9/29 才补办退租（带终读 260）：8 月单作废重开结算 645.16+15+60 = 720.16；9 月单作废、9 月水费删除、9/28 读数转空置期",
                 room_end="vacant")
    s.room(1000)
    s.rule("补办退租（退租日早于该合同已录的后续账期水费/读数）：退租账期**之后**的水费记录删除、读数 lease_id 置空（读数链保留，按空置期处理），"
           "承载账单随「作废未来账期」一起作废，自检不报红（D6）",
           "终读写在退租账期（8 月），链上下一条（9/28 的 330）的「上次读数」改成终读 260，用量/金额随之重算，但它已不归属任何合同、不进账单",
           "押金抵扣流水日期 = 退租日（8/20），收入按到账月计 8 月；退回的多缴/押金按退租账期 2026-08")
    s.bb("CHECKOUT-020", "CHECKOUT-015")
    st = M(-3, 1)
    s.sign("A", st, st, year_end(st), 1000, deposit=1000, e_dep=0)
    s.pay(st, "A", 1000, type="deposit", desc="收押金 1000")
    s.reading(M(-4, 31), 100, desc="5/31 抄基准读数 100")
    for m in (-3, -2, -1, 0):
        s.water(M(m, 1), P(m), "A", adults=1)
    s.reading(M(-3, 30), 160)
    s.reading(M(-2, 31), 220, desc="7/31 抄表 220（8 月漏抄）")
    s.reading(M(0, 28), 330, desc="9/28 抄表 330（此时合同还在，读数归属本合同、同步进 9 月单）")
    s.pay(M(-2, 3), "A", 1105, type="rent", period=P(-3), desc="收 6 月账单 1105.00")
    s.pay(M(-1, 3), "A", 1105, type="rent", period=P(-2), desc="收 7 月账单 1105.00")
    co = M(-1, 20)
    s.checkout(co, "A", electric_reading=260, run_on=M(0, 29))
    s.refund(M(0, 29), "A", None, desc="9/29 登记退款：全额")
    aug = pr(1000, 20, 31)
    el = D("1.5") * 40
    settle = aug + 15 + el
    s.x_dep("A", 1000)
    s.x_bill("A", "rent", P(-3), 1105, 1105, "paid", f="1000 + 水费 15 + 60度×1.5 = 1105.00", lines={"rent": 1000, "water": 15, "electric": 90})
    s.x_bill("A", "rent", P(-2), 1105, 1105, "paid", f="1000 + 水费 15 + 60度×1.5 = 1105.00", lines={"rent": 1000, "water": 15, "electric": 90})
    s.x_bill("A", "rent", P(-1), 1015, 0, "voided", voided=True, lines={"rent": 1000, "water": 15}, f="8/1 出的 8 月单（租金 + 水费，8 月没抄表），未收，退租作废")
    s.x_bill("A", "rent", P(-1), settle, settle, "paid", due_date=co, lines={"rent": aug, "water": 15, "electric": el},
             pays=[(settle, "in", "deposit")],
             f="8 月结算单：租金 1000×20÷31 = 645.16 + 水费 15 + 电费 (260−220)=40度×1.5 = 60.00 = 720.16；押金抵扣（流水日期 8/20）")
    s.x_bill("A", "rent", P(0), D(1015) + D("1.5") * 110, 0, "voided", voided=True,
             lines={"rent": 1000, "water": 15, "electric": D("1.5") * 110},
             f="9/1 出的 9 月单（9/28 抄表后同步为 1000 + 15 + 110度×1.5 = 1180.00），退租账期之后 → 作废")
    s.x_bill("A", "deposit_refund", P(-1), D(1000) - settle, D(1000) - settle, "paid",
             f="押金 1000 − 欠缴 720.16 = 279.84（退款单账期 = 退租账期 2026-08）")
    s.x_meter(P(-1), lease="A", reading=260, prev=220, usage=40, price="1.50", amount=el, f="终读 260（读数日 8/20）− 7/31 的 220 = 40 度")
    s.x_meter(P(0), lease=None, reading=330, prev=260, usage=70, price="1.50", amount=D("1.5") * 70,
              f="9/28 的 330 解除归属（lease_id 置空）；上次读数改为终读 260，用量 70、金额 105.00，不进任何账单")
    s.x_water(P(-1), "A", adults=1, children=0, adult_price=15, child_price=5, amount=15, f="8 月水费 15 保留（退租账期内）")
    s.x_water_none(P(0), "A", f="9 月水费记录（9/1 录的 15）被删除")
    s.x_checkout("A", deposit=1000, electric_deposit=0, unpaid_total=settle, compensation=0, overpaid=0, refund=D(1000) - settle,
                 prorated_rent=aug, occupied_days=20, manual=[])

    s = Scenario("SC-40", "押金只收部分后退租：按实收结清，未收的电费押金单作废", "F", "房屋押金 2000 只收 800、电费押金 300 没收；9/15 退租：折算 500 抵扣，应退 800−500 = 300", room_end="vacant")
    s.room(1000)
    s.rule("退租按实收押金结算：收了一部分的押金单应收调到已收并结清，一分没收的作废", "押金抵扣欠缴后才退")
    s.bb("CHECKOUT-005c")
    st = M(-3, 1)
    s.sign("A", st, st, year_end(st), 1000, deposit=2000, e_dep=300)
    s.pay(st, "A", 800, type="deposit", line="deposit", desc="收房屋押金 800（部分）")
    for m in (-3, -2, -1):
        s.pay(M(m, 3), "A", 1000, type="rent", period=P(m), desc=f"收 {P(m)} 租金 1000")
    co = M(0, 15)
    s.checkout(co, "A")
    s.refund(M(0, 16), "A", None, desc="9/16 登记退款：全额")
    sep = pr(1000, 15, 30)
    s.x_bill("A", "deposit", None, 800, 800, "paid", line="deposit", f="押金单应收 2000 → 按实收调到 800 并结清")
    s.x_bill("A", "deposit", None, 300, 0, "voided", line="electric_deposit", voided=True, f="电费押金一分没收：作废")
    s.x_bill("A", "rent", P(0), sep, sep, "paid", f="9 月结算单 1000×15÷30 = 500.00，押金抵扣", due_date=co, pays=[(sep, "in", "deposit")])
    s.x_bill("A", "deposit_refund", P(0), D(800) - sep, D(800) - sep, "paid", f="押金 800 − 欠缴 500 = 300.00")
    s.x_checkout("A", deposit=800, electric_deposit=0, unpaid_total=sep, compensation=0, overpaid=0, refund=D(800) - sep, prorated_rent=sep, occupied_days=15)
    s.x_rents("A", [P(-3), P(-2), P(-1)], 1000)
    s.x_bill("A", "rent", P(0), 1000, 0, "voided", voided=True, f="9/1 整月单，退租时作废", lines={"rent": 1000})

    s = Scenario("SC-41", "超期居住：到期未退，7/8/9 月整月出账，退租月折算", "F", "合同 3/1~6/30 到期未退；7、8 月超期整月 1000 各已收；9 月整月 1000 未收，9/15 退租折算 500，押金 1000 抵扣后退 500", room_end="vacant")
    s.room(1000)
    s.rule("到期未退（expired）的合同，到期月之后按原月租整月逐月出账（备注「超期占用」）", "退租月由结算按天折算，作废原整月单、重开折算单")
    s.bb("CYCLE-013", "CYCLE-012")
    st = M(-6, 1)
    en = M(-3, 31)  # 月末（钳位）
    s.sign("A", st, st, en, 1000, deposit=1000, e_dep=0)
    s.pay(st, "A", 1000, type="deposit", desc="收押金 1000")
    for m in (-6, -5, -4, -3):
        s.pay(M(m, 3), "A", 1000, type="rent", period=P(m), desc=f"收 {P(m)} 租金 1000")
    s.pay(M(-2, 5), "A", 1000, type="rent", period=P(-2), desc="收 7 月（超期）租金 1000")
    s.pay(M(-1, 3), "A", 1000, type="rent", period=P(-1), desc="收 8 月（超期）租金 1000")
    co = M(0, 15)
    s.checkout(co, "A")
    s.refund(M(0, 16), "A", None, desc="9/16 登记退款：全额")
    sep = pr(1000, 15, 30)
    for m in (-2, -1):
        s.x_bill("A", "rent", P(m), 1000, 1000, "paid", f="超期占用整月 1000（不折算）", lines={"rent": 1000})
    s.x_bill("A", "rent", P(0), 1000, 0, "voided", voided=True, f="9/1 超期整月单，退租时作废")
    s.x_bill("A", "rent", P(0), sep, sep, "paid", f="9 月结算单 1000×15÷30 = 500.00，押金抵扣", due_date=co, pays=[(sep, "in", "deposit")])
    s.x_bill("A", "deposit_refund", P(0), D(1000) - sep, D(1000) - sep, "paid", f="押金 1000 − 欠缴 500 = 500.00")
    s.x_checkout("A", deposit=1000, electric_deposit=0, unpaid_total=sep, compensation=0, overpaid=0, refund=D(1000) - sep, prorated_rent=sep, occupied_days=15)
    s.x_dep("A", 1000)
    s.x_rents("A", [P(-6), P(-5), P(-4), P(-3)], 1000)

    s = Scenario("SC-42", "带终读退租：终读按链上上次读数计费", "F", "9/20 退租带电表终读 1350：用量 130×1.5 = 195.00；结算 666.67+195.00 = 861.67，应退 138.33", room_end="vacant")
    s.room(1000)
    s.rule("退租终读写成归属本合同的读数（上次读数 = 链上上一条），电费进结算单；租金折算", "押金抵扣欠缴后应退")
    s.bb("CHECKOUT-015", "COMBO-004")
    st = M(-2, 1)
    s.sign("A", st, st, year_end(st), 1000, deposit=1000, e_dep=0)
    s.pay(st, "A", 1000, type="deposit", desc="收押金 1000")
    s.reading(M(-3, 30), 1000, desc="6/30 抄基准读数 1000")
    s.reading(M(-2, 30), 1100)
    s.reading(M(-1, 30), 1220)
    s.pay(M(-1, 2), "A", 1150, type="rent", period=P(-2), desc="收 7 月账单 1150.00")
    s.pay(M(0, 2), "A", 1180, type="rent", period=P(-1), desc="收 8 月账单 1180.00")
    co = M(0, 20)
    s.checkout(co, "A", electric_reading=1350)
    s.refund(M(0, 22), "A", None, desc="9/22 登记退款：全额")
    rent_p, el = pr(1000, 20, 30), D("1.5") * 130
    s.x_bill("A", "rent", P(-2), 1150, 1150, "paid", f="1000 + 100度×1.5 = 1150.00", lines={"rent": 1000, "electric": 150})
    s.x_bill("A", "rent", P(-1), 1180, 1180, "paid", f="1000 + 120度×1.5 = 1180.00", lines={"rent": 1000, "electric": 180})
    s.x_bill("A", "rent", P(0), 1000, 0, "voided", voided=True, f="9/1 整月单作废")
    s.x_bill("A", "rent", P(0), rent_p + el, rent_p + el, "paid", f="结算单：租金 1000×20÷30 = 666.67 + 电费 (1350−1220)=130度×1.5 = 195.00 = 861.67",
             lines={"rent": rent_p, "electric": el}, due_date=co, pays=[(rent_p + el, "in", "deposit")])
    s.x_bill("A", "deposit_refund", P(0), D(1000) - rent_p - el, D(1000) - rent_p - el, "paid", f="押金 1000 − 欠缴 861.67 = 138.33")
    s.x_meter(P(0), lease="A", reading=1350, prev=1220, usage=130, price="1.50", amount=el, f="终读 1350 − 上次 1220 = 130 度 ×1.50 = 195.00")
    s.x_checkout("A", deposit=1000, electric_deposit=0, unpaid_total=rent_p + el, compensation=0, overpaid=0, refund=D(1000) - rent_p - el, prorated_rent=rent_p, occupied_days=20)
    s.x_dep("A", 1000)

    s = Scenario("SC-43", "不带终读退租：回退当月已录读数，不按 0 计", "F", "9/12 已抄表 740 记 60.00；9/15 退租不带终读：结算 500.00+60.00 = 560.00，应退 440.00", room_end="vacant")
    s.room(1000)
    s.rule("退租不带终读时，电费回退当月已录金额（否则租客白用水电）")
    s.bb("UTILITY-016", "CHECKOUT-015")
    st = M(-2, 1)
    s.sign("A", st, st, year_end(st), 1000, deposit=1000, e_dep=0)
    s.pay(st, "A", 1000, type="deposit", desc="收押金 1000")
    s.reading(M(-3, 30), 500, desc="6/30 抄基准读数 500")
    s.reading(M(-2, 30), 600)
    s.reading(M(-1, 30), 700)
    s.reading(M(0, 12), 740, desc="9/12 抄表 740（9 月，同步进未收的 9 月账单）")
    s.pay(M(-1, 2), "A", 1150, type="rent", period=P(-2), desc="收 7 月账单 1150.00")
    s.pay(M(0, 2), "A", 1150, type="rent", period=P(-1), desc="收 8 月账单 1150.00")
    co = M(0, 15)
    s.checkout(co, "A")
    s.refund(M(0, 16), "A", None, desc="9/16 登记退款：全额")
    rent_p, el = pr(1000, 15, 30), D("1.5") * 40
    s.x_bill("A", "rent", P(0), 1000 + el, 0, "voided", voided=True, f="9/1 整月单（9/12 抄表后同步为 1060.00）退租时作废", lines={"rent": 1000, "electric": el})
    s.x_bill("A", "rent", P(0), rent_p + el, rent_p + el, "paid", f="结算单：租金 1000×15÷30 = 500.00 + 电费 40度×1.5 = 60.00 = 560.00（回退已录读数）",
             lines={"rent": rent_p, "electric": el}, due_date=co, pays=[(rent_p + el, "in", "deposit")])
    s.x_bill("A", "deposit_refund", P(0), D(1000) - rent_p - el, D(1000) - rent_p - el, "paid", f="押金 1000 − 欠缴 560 = 440.00")
    s.x_checkout("A", deposit=1000, electric_deposit=0, unpaid_total=rent_p + el, compensation=0, overpaid=0, refund=D(1000) - rent_p - el, prorated_rent=rent_p, occupied_days=15)
    s.x_dep("A", 1000)
    s.x_rents("A", [P(-2), P(-1)], 1150, lines={"rent": 1000, "electric": 150}, f="1000 + 100度×1.5 = 1150.00")

    s = Scenario("SC-44", "退租水费按人数录入", "F", "9/20 退租带 2 大 1 小：水费 35.00；结算 666.67+35.00 = 701.67，应退 298.33", room_end="vacant")
    s.room(1000)
    s.rule("退租账期水费可当场按人数录入（写水费记录并计入结算）")
    s.bb("DEPOSIT-019")
    st = M(-2, 1)
    s.sign("A", st, st, year_end(st), 1000, deposit=1000, e_dep=0, adults=2, children=1)
    s.pay(st, "A", 1000, type="deposit", desc="收押金 1000")
    for m in (-2, -1):
        s.pay(M(m, 3), "A", 1000, type="rent", period=P(m), desc=f"收 {P(m)} 租金 1000")
    co = M(0, 20)
    s.checkout(co, "A", water_adults=2, water_children=1)
    s.refund(M(0, 22), "A", None, desc="9/22 登记退款：全额")
    rent_p = pr(1000, 20, 30)
    s.x_bill("A", "rent", P(0), rent_p + 35, rent_p + 35, "paid", f="结算单：租金 666.67 + 水费 (2×15+1×5) = 35.00 = 701.67", lines={"rent": rent_p, "water": 35}, due_date=co,
             pays=[(rent_p + 35, "in", "deposit")])
    s.x_bill("A", "deposit_refund", P(0), D(1000) - rent_p - 35, D(1000) - rent_p - 35, "paid", f="押金 1000 − 欠缴 701.67 = 298.33")
    s.x_water(P(0), "A", adults=2, children=1, adult_price=15, child_price=5, amount=35, f="退租录入：2×15 + 1×5 = 35.00")
    s.x_checkout("A", deposit=1000, electric_deposit=0, unpaid_total=rent_p + 35, compensation=0, overpaid=0, refund=D(1000) - rent_p - 35, prorated_rent=rent_p, occupied_days=20)
    s.x_dep("A", 1000)
    s.x_rents("A", [P(-2), P(-1)], 1000)
    s.x_bill("A", "rent", P(0), 1000, 0, "voided", voided=True, f="9/1 整月单，退租时作废", lines={"rent": 1000})

    s = Scenario("SC-45", "退租水费直接填金额", "F", "9/20 退租水费直接填 7.50：结算 666.67+7.50 = 674.17，应退 325.83", room_end="vacant")
    s.room(1000)
    s.rule("退租水费也可直接填金额（人数与金额二选一）")
    s.bb("DEPOSIT-019")
    st = M(-2, 1)
    s.sign("A", st, st, year_end(st), 1000, deposit=1000, e_dep=0)
    s.pay(st, "A", 1000, type="deposit", desc="收押金 1000")
    for m in (-2, -1):
        s.pay(M(m, 3), "A", 1000, type="rent", period=P(m), desc=f"收 {P(m)} 租金 1000")
    co = M(0, 20)
    s.checkout(co, "A", water_amount="7.50")
    s.refund(M(0, 22), "A", None, desc="9/22 登记退款：全额")
    rent_p = pr(1000, 20, 30)
    s.x_bill("A", "rent", P(0), rent_p + D("7.5"), rent_p + D("7.5"), "paid", f="结算单：租金 666.67 + 水费 7.50 = 674.17", lines={"rent": rent_p, "water": "7.50"}, due_date=co,
             pays=[(rent_p + D("7.5"), "in", "deposit")])
    s.x_bill("A", "deposit_refund", P(0), D(1000) - rent_p - D("7.5"), D(1000) - rent_p - D("7.5"), "paid", f="押金 1000 − 欠缴 674.17 = 325.83")
    s.x_water(P(0), "A", adults=None, children=None, adult_price=None, child_price=None, amount="7.50", f="退租录入：直接填金额 7.50")
    s.x_checkout("A", deposit=1000, electric_deposit=0, unpaid_total=rent_p + D("7.5"), compensation=0, overpaid=0, refund=D(1000) - rent_p - D("7.5"), prorated_rent=rent_p, occupied_days=20)
    s.x_dep("A", 1000)
    s.x_rents("A", [P(-2), P(-1)], 1000)
    s.x_bill("A", "rent", P(0), 1000, 0, "voided", voided=True, f="9/1 整月单，退租时作废", lines={"rent": 1000})

    s = Scenario("SC-46", "同日换租：A 9/10 退租、C 9/10 当天入住，两段读数各收各的", "F",
                 "A 9/10 退租（终读 1180）、C 9/10 起租（试签 9/9 起被拒）；A 结算 333.33+90 = 423.33；C 9 月 900×21÷30 = 630.00 + 电费 75.00 = 705.00")
    s.room(1000)
    s.tenants("A", "C")
    s.rule("同日换租允许（D5）：新合同起租日 = 上一任退租日可以签，当天两边都按住满计（A 住 9/1~9/10 共 10 天、C 住 9/10~9/30 共 21 天）",
           "新合同起租日早于上一任退租日 → 400 lease_overlap（U-08：已退租合同占用到退租日当天）",
           "读数按「段」归属合同：A 的终读归 A 的结算单，C 月底读数归 C，上次读数取链上紧邻的一条（A 的终读 1180）",
           "A 的结算单不因 C 的读数改变")
    s.bb("UTILITY-017", "COMBO-003", "COMBO-004")
    s.note("房间里有两份合同：key A（租客 A）与 key C（租客 C）。C 的签约与出账都安排在 A 退租之后（同一天 P_AFTER 次序）。")
    st = M(-2, 1)
    s.sign("A", st, st, year_end(st), 1000, deposit=1000, e_dep=0, tenant="A")
    s.pay(st, "A", 1000, type="deposit", desc="收 A 的押金 1000")
    s.reading(M(-3, 30), 1000, desc="6/30 抄基准读数 1000")
    s.reading(M(-2, 30), 1060)
    s.reading(M(-1, 30), 1120)
    s.pay(M(-1, 2), "A", 1090, type="rent", period=P(-2), desc="收 A 7 月账单 1090.00")
    s.pay(M(0, 2), "A", 1090, type="rent", period=P(-1), desc="收 A 8 月账单 1090.00")
    co = M(0, 10)
    s.checkout(co, "A", electric_reading=1180)
    c_st = co
    s.reject_sign(co, M(0, 9), year_end(M(0, 9)), 900, tenant="C", expect=400, code="lease_overlap",
                  desc="9/10 A 退租后，试给 C 签 9/9 起租（早于 A 的退租日 9/10）")
    s.sign("C", c_st, c_st, year_end(c_st), 900, deposit=900, e_dep=0, tenant="C", phase=P_AFTER,
           desc=f"9/10 A 退租后签约 C（租客 {s.tenant_name('C')}）：{iso(c_st)} ~ {iso(year_end(c_st))}，月租 900，押金 900，电费押金 0（起租日 = A 的退租日）")
    s.pay(c_st, "C", 900, type="deposit", desc="收 C 的押金 900")
    s.gen(c_st, P(0), desc=f"出账 {P(0)}（C 入住当天手工出账）", phase=P_AFTER)
    s.refund(M(0, 12), "A", None, desc="9/12 登记退款：A 全额")
    s.reading(M(0, 28), 1230, desc="9/28 抄表 1230（归属 C，上次读数是 A 的终读 1180）")
    a_rent, a_el = pr(1000, 10, 30), D("1.5") * 60
    c_rent, c_el = pr(900, 21, 30), D("1.5") * 50
    s.x_bill("A", "rent", P(0), a_rent + a_el, a_rent + a_el, "paid", f="A 结算单：租金 1000×10÷30 = 333.33 + 电费 (1180−1120)=60度×1.5 = 90.00 = 423.33",
             lines={"rent": a_rent, "electric": a_el}, due_date=co, pays=[(a_rent + a_el, "in", "deposit")])
    s.x_bill("A", "deposit_refund", P(0), D(1000) - a_rent - a_el, D(1000) - a_rent - a_el, "paid", f="押金 1000 − 欠缴 423.33 = 576.67")
    s.x_bill("C", "rent", P(0), c_rent + c_el, 0, "unpaid", f="C：租金 900×21÷30 = 630.00（9/10~9/30 共 21 天）+ 电费 (1230−1180)=50度×1.5 = 75.00 = 705.00",
             lines={"rent": c_rent, "electric": c_el}, due_date=c_st, eff="overdue", note="应缴日 9/10，逾期 19 天")
    s.x_meter(P(0), lease="A", reading=1180, prev=1120, usage=60, price="1.50", amount=a_el, f="A 终读：1180 − 1120 = 60 度 ×1.50 = 90.00")
    s.x_meter(P(0), lease="C", reading=1230, prev=1180, usage=50, price="1.50", amount=c_el, f="C 月底读数：1230 − A 的终读 1180 = 50 度 ×1.50 = 75.00")
    s.x_checkout("A", deposit=1000, electric_deposit=0, unpaid_total=a_rent + a_el, compensation=0, overpaid=0, refund=D(1000) - a_rent - a_el,
                 prorated_rent=a_rent, occupied_days=10, manual=[])
    s.x_lease("C", status="active", deposit_paid=900)
    s.x_dep("A", 1000)
    s.x_rents("A", [P(-2), P(-1)], 1090, lines={"rent": 1000, "electric": 90}, f="1000 + 60度×1.5=90.00 = 1090.00")
    s.x_bill("A", "rent", P(0), 1000, 0, "voided", voided=True, f="9/1 整月单 1000，退租时作废", lines={"rent": 1000})
    s.x_dep("C", 900)

    s = Scenario("SC-47", "续约链退租：押金沿接续链继承并合并退还", "F", "A 1/1~6/30（押 1000+电押 300）→ 续约 B 7/1~次年 6/30（不再收押金）；9/20 退租 B：继承 1300，欠缴 666.67，应退 633.33", room_end="vacant")
    s.room(1000)
    s.rule("续约不重复收押金，退租按链上实收（房屋 + 电费）合并抵扣、合并退还", "前驱的押金账单结转到接续合同名下（备注「接续结转」）")
    s.bb("COMBO-001", "DEPOSIT-005", "DEPOSIT-016")
    st = M(-8, 1)
    a_end = M(-3, 31)  # 月末（钳位）
    s.sign("A", st, st, a_end, 1000, deposit=1000, e_dep=300)
    s.pay(st, "A", 1000, type="deposit", line="deposit", desc="收房屋押金 1000")
    s.pay(st, "A", 300, type="deposit", line="electric_deposit", desc="收电费押金 300")
    for m in (-8, -7, -6, -5, -4, -3):
        s.pay(M(m, 2), "A", 1000, type="rent", period=P(m), desc=f"收 A 的 {P(m)} 租金 1000")
    b_end = shift_year(a_end, 1)
    s.renew(M(-3, 20), "A", "B", b_end, desc=f"6/20 续约 A → B（{iso(M(-2, 1))} ~ {iso(b_end)}），租金、押金、电费押金都不变")
    for m in (-2, -1):
        s.pay(M(m, 3), "B", 1000, type="rent", period=P(m), desc=f"收 B 的 {P(m)} 租金 1000")
    co = M(0, 20)
    s.checkout(co, "B")
    s.refund(M(0, 22), "B", None, desc="9/22 登记退款：全额")
    sep = pr(1000, 20, 30)
    s.x_bill("B", "deposit", None, 1000, 1000, "paid", line="deposit", f="A 的房屋押金单，结转到 B 名下")
    s.x_bill("B", "deposit", None, 300, 300, "paid", line="electric_deposit", f="A 的电费押金单，结转到 B 名下")
    s.x_bill("B", "rent", P(0), sep, sep, "paid", f="B 的 9 月结算单：1000×20÷30 = 666.67，押金抵扣", due_date=co, pays=[(sep, "in", "deposit")])
    s.x_bill("B", "deposit_refund", P(0), D(1300) - sep, D(1300) - sep, "paid", f="押金 1300（含电费押金 300）− 欠缴 666.67 = 633.33")
    s.x_checkout("B", deposit=1300, electric_deposit=300, unpaid_total=sep, compensation=0, overpaid=0, refund=D(1300) - sep, prorated_rent=sep, occupied_days=20)
    s.x_lease("A", status="terminated", checkout_date=a_end.isoformat())
    s.x_lease("B", status="terminated", checkout_date=co.isoformat())
    s.x_rents("A", [P(m) for m in range(-8, -2)], 1000)
    s.x_rents("B", [P(-2), P(-1)], 1000)
    s.x_bill("B", "rent", P(0), 1000, 0, "voided", voided=True, f="9/1 整月单，退租时作废", lines={"rent": 1000})

    s = Scenario("SC-48", "取消待生效合同：已收押金与租金全部退回，分次退款", "F", "明天起租的待生效合同，已收房屋押金 800/1200、电费押金 300、9 月租金 25；取消后应退 800+300+25 = 1125，先退 1000 余 125", room_end="vacant")
    s.room(1200)
    s.rule("取消：未收账单作废；押金账单应收调到已收；已收的租金等作为多缴并入押金退还单；退租日 = 起租日前一天", "退款单金额 = 实收押金 + 多缴；退款可分次")
    s.bb("DEPOSIT-011", "DEPOSIT-017", "REFUND-002")
    st = T + timedelta(days=1)
    st_period = f"{st.year:04d}-{st.month:02d}"  # 起租日所在账期（today 为月末时 st 可能落到下个月）
    s.sign("A", M(0, 26), st, year_end(st), 1200, deposit=1200, e_dep=300)
    s.pay(M(0, 26), "A", 800, type="deposit", line="deposit", desc="9/26 收房屋押金 800（部分）")
    s.pay(M(0, 26), "A", 300, type="deposit", line="electric_deposit", desc="9/26 收电费押金 300")
    s.gen(M(0, 26), st_period, desc=f"9/26 出账 {st_period}（只含起租日一天）")
    s.pay(M(0, 27), "A", 25, type="rent", period=st_period, desc="9/27 预收租金 25.00（部分）")
    s.cancel(M(0, 28), "A", desc="9/28 取消合同（尚未起租）")
    s.refund(M(0, 28), "A", 1000, desc="9/28 登记退款 1000.00（部分，余 125.00）")
    s.x_bill("A", "rent", P(0), 0, 25, "paid", f="起租 1 天 1200×1÷30 = 40.00；已收 25.00 → 取消后应收调到 0，已收 25 作为多缴退回",
             lines=None)
    s.x_bill("A", "deposit", None, 800, 800, "paid", line="deposit", f="押金单应收 1200 → 按实收调到 800（备注「合同取消」）")
    s.x_bill("A", "deposit", None, 300, 300, "paid", line="electric_deposit", f="电费押金 300 已收")
    s.x_bill("A", "deposit_refund", P(0), 1125, 1000, "partial", f="押金 800 + 电费押金 300 + 多缴 25 = 1125.00；已退 1000.00，待退 125.00",
             meta={"overpaid": 25.0}, pays=[(1000, "out", "cash")], due_date=M(0, 28))
    s.x_lease("A", status="terminated", checkout_date=(st - timedelta(days=1)).isoformat())


    s = Scenario("SC-50", "当月部分收款后退租：应收折算后仍高于已收，差额由押金抵扣", "F", "9 月租金只收了 400，9/15 退租折算 500：欠 100 由押金抵扣，应退 1000−100 = 900", room_end="vacant")
    s.room(1000)
    s.rule("当期租金单已部分收款：行项目改写成结算构成（租金折算 500，U-04 起不再用 discount 行吸收差额），原单不作废；"
           "未收部分是欠缴，由押金抵扣；已收低于折算值不产生多缴")
    s.bb("CHECKOUT-001", "CHECKOUT-022")
    st = M(-3, 1)
    s.sign("A", st, st, year_end(st), 1000, deposit=1000, e_dep=0)
    s.pay(st, "A", 1000, type="deposit", desc="收押金 1000")
    for m in (-3, -2, -1):
        s.pay(M(m, 3), "A", 1000, type="rent", period=P(m), desc=f"收 {P(m)} 租金 1000")
    s.pay(M(0, 5), "A", 400, type="rent", period=P(0), desc="9/5 收 9 月租金 400.00（部分）")
    co = M(0, 15)
    s.checkout(co, "A")
    s.refund(M(0, 16), "A", None, desc="9/16 登记退款：全额")
    s.x_dep("A", 1000)
    s.x_rents("A", [P(-3), P(-2), P(-1)], 1000)
    s.x_bill("A", "rent", P(0), pr(1000, 15, 30), pr(1000, 15, 30), "paid",
             f="整月 1000 改写为折算值 1000×15÷30 = 500.00（行项目 rent 500，无 discount）；已收 400 + 押金抵扣 100 = 500.00",
             lines={"rent": 500}, pays=[(400, "in", "cash"), (100, "in", "deposit")], note="没有另开结算单，原单被改写")
    s.x_count("A", "rent", 1, period=P(0), f="9 月只有这一张租金单（原单调整，不作废重开）")
    s.x_bill("A", "deposit_refund", P(0), 900, 900, "paid", f="押金 1000 − 欠缴 100 = 900.00")
    s.x_checkout("A", deposit=1000, electric_deposit=0, unpaid_total=100, compensation=0, overpaid=0, refund=900, prorated_rent=500, occupied_days=15)

    s = Scenario("SC-51", "月末最后一天退租：当月住满不折算", "F", "8/31 退租（8 月 31 天住满 31 天）：8 月租金 1000 不折算，已收，应退押金 1000", room_end="vacant")
    s.room(1000)
    s.rule("退租当月住满整月（退租日 = 月末）不折算，不产生多缴也不少收", "退租日是月末时，次月不再出账（已退租合同只补退租日及之前的账期）")
    s.bb("PRORATE-004")
    st = M(-3, 1)
    s.sign("A", st, st, year_end(st), 1000, deposit=1000, e_dep=0)
    s.pay(st, "A", 1000, type="deposit", desc="收押金 1000")
    for m in (-3, -2, -1):
        s.pay(M(m, 3), "A", 1000, type="rent", period=P(m), desc=f"收 {P(m)} 租金 1000")
    co = M(-1, 31)
    s.checkout(co, "A")
    s.refund(M(0, 2), "A", None, desc="9/2 登记退款：全额")
    s.x_dep("A", 1000)
    s.x_rents("A", [P(-3), P(-2), P(-1)], 1000)
    s.x_count("A", "rent", 0, period=P(0), f="退租日 8/31 之后，9 月不再出账")
    s.x_bill("A", "deposit_refund", P(-1), 1000, 1000, "paid", f="押金 1000 − 欠缴 0 = 1000.00（8 月租金住满整月、已收，无多缴）")
    s.x_checkout("A", deposit=1000, electric_deposit=0, unpaid_total=0, compensation=0, overpaid=0, refund=1000, prorated_rent=1000, occupied_days=31)

    s = Scenario("SC-52", "起租当天退租（住 1 天）", "F", "9/1 起租、9/1 退租：当月住 1 天 1000×1÷30 = 33.33，押金抵扣后应退 966.67", room_end="vacant")
    s.room(1000)
    s.rule("退租日 = 起租日合法，住 1 天按 1 天计；整月单作废重开为 1 天的结算单")
    s.bb("CHECKOUT-001")
    st = M(0, 1)
    s.sign("A", st, st, year_end(st), 1000, deposit=1000, e_dep=0)
    s.pay(st, "A", 1000, type="deposit", desc="收押金 1000")
    s.checkout(st, "A", desc="9/1 当天退租结算")
    s.refund(M(0, 2), "A", None, desc="9/2 登记退款：全额")
    one = pr(1000, 1, 30)
    s.x_dep("A", 1000)
    s.x_bill("A", "rent", P(0), 1000, 0, "voided", voided=True, f="9/1 出的整月单，退租时作废", lines={"rent": 1000})
    s.x_bill("A", "rent", P(0), one, one, "paid", f="结算单：1000×1÷30 = 33.333… → 33.33，押金抵扣", due_date=st, pays=[(one, "in", "deposit")], lines={"rent": one})
    s.x_bill("A", "deposit_refund", P(0), D(1000) - one, D(1000) - one, "paid", f="押金 1000 − 欠缴 33.33 = 966.67")
    s.x_checkout("A", deposit=1000, electric_deposit=0, unpaid_total=one, compensation=0, overpaid=0, refund=D(1000) - one, prorated_rent=one, occupied_days=1)

    s = Scenario("SC-53", "到期未退、超期居住后补办续约（U-03）：超期单改挂到新合同，同月只一张", "D",
                 "A 3/1~6/30 到期未退，7/8/9 月出超期单（7 月已收 1000）；9/10 补续约 B（7/1 起、月租 1100）：三张单改挂 B 并按 1100 重算，7 月变部分收款；再出账不重复")
    s.room(1000)
    s.rule("到期未退的合同补办续约：接续合同从原到期日 + 1 起算，原合同到期月之后已出的超期单（连同读数、水费）**改挂**到接续合同，"
           "租金行按接续合同条款重算；已收的钱跟着单据走，不丢、不用退了再收（CONTEXT.md「超期占用」）",
           "原合同收口为已退租（退租日 = 原到期日），名下不留未收的超期单，自检全绿",
           "接续合同出账按「同合同同账期已存在」幂等跳过：续约后再出 7~9 月账不新建单据，同月只有一张租金单",
           "押金沿接续链继承：B 名下没有押金单，deposit_paid = A 的 1000")
    s.bb("CYCLE-020", "CYCLE-013")
    st = M(-6, 1)
    a_end = M(-3, 31)  # 月末（钳位）
    s.sign("A", st, st, a_end, 1000, deposit=1000, e_dep=0)
    s.pay(st, "A", 1000, type="deposit", desc="收押金 1000")
    for m in (-6, -5, -4, -3):
        s.pay(M(m, 3), "A", 1000, type="rent", period=P(m), desc=f"收 {P(m)} 租金 1000")
    s.pay(M(-2, 5), "A", 1000, type="rent", period=P(-2), desc="收 7 月（超期占用）租金 1000")
    b_end = shift_year(a_end, 1)
    s.renew(M(0, 10), "A", "B", b_end, rent=1100,
            desc=f"9/10 补办续约：A → B（{iso(M(-2, 1))} ~ {iso(b_end)}），月租 1100，押金不变")

    def regen(c: Ctx, sc: Scenario):
        created = []
        for m in (-2, -1, 0):
            data = c.call("POST", "/bills/generate", json={"period": P(m)})
            created += [x for x in data.get("created", []) if x.get("room_id") == sc.room_id]
        if created:
            raise SeedError(f"{sc.no} 续约后再出 7~9 月账不该再给本房间建单，实际建了 {created}")

    s.custom(M(0, 12), P_AFTER, "9/12 再对 7、8、9 月各出一次账：本房间不新建任何单据（接续合同幂等跳过）", regen)
    s.pay(M(0, 15), "B", 1100, type="rent", period=P(-1), desc="9/15 收 B 的 8 月租金 1100")
    s.x_dep("A", 1000)
    s.x_rents("A", [P(m) for m in (-6, -5, -4, -3)], 1000)
    s.x_bill("B", "rent", P(-2), 1100, 1000, "partial", due_date=M(-2, 1), lines={"rent": 1100}, pays=[(1000, "in", "cash")], eff="overdue",
             f="原 A 的 7 月超期单（已收 1000）改挂 B，按新月租重算 1100 → 部分收款，余额 100", note="应缴日 7/1，逾期 90 天（61-90 天桶）")
    s.x_bill("B", "rent", P(-1), 1100, 1100, "paid", lines={"rent": 1100}, pays=[(1100, "in", "cash")],
             f="原 A 的 8 月超期单改挂 B，重算 1100；9/15 收清")
    s.x_bill("B", "rent", P(0), 1100, 0, "unpaid", lines={"rent": 1100}, eff="overdue",
             f="原 A 的 9 月超期单改挂 B，重算 1100，未收", note="应缴日 9/1，逾期 28 天")
    for m in (-2, -1, 0):
        s.x_count("A", "rent", 0, period=P(m), include_voided=True, f=f"A 名下不再有 {P(m)} 的租金单（含作废）")
        s.x_count("B", "rent", 1, period=P(m), include_voided=True, f=f"B 的 {P(m)} 只有 1 张租金单（含作废也只有这一张）")
    s.x_lease("A", status="terminated", checkout_date=a_end.isoformat())
    s.x_lease("B", status="active", deposit_paid=1000, f="B 没有押金单，继承 A 的 1000")

    s = Scenario("SC-55", "手工减免后退租：减免按折算比例带到结算单", "F", "9 月租金手工减到 800（discount −200），9/15 退租：折算 500 + 减免 −200×500÷1000 = −100 → 结算应收 400，应退 1000−400 = 600", room_end="vacant")
    s.room(1000)
    s.rule("退租折算时保留手工减免：减免 × 折算租金 ÷ 原租金（不是按原价折半的 500，也不丢掉减免）")
    s.bb("CHECKOUT-005b")
    st = M(-2, 1)
    s.sign("A", st, st, year_end(st), 1000, deposit=1000, e_dep=0)
    s.pay(st, "A", 1000, type="deposit", desc="收押金 1000")
    for m in (-2, -1):
        s.pay(M(m, 3), "A", 1000, type="rent", period=P(m), desc=f"收 {P(m)} 租金 1000")
    s.adjust_bill(M(0, 3), "A", 800, period=P(0), desc="9/3 把 9 月租金单手工调到 800.00（discount −200），未收")
    co = M(0, 15)
    s.checkout(co, "A")
    s.refund(M(0, 16), "A", None, desc="9/16 登记退款：全额")
    s.x_dep("A", 1000)
    s.x_rents("A", [P(-2), P(-1)], 1000)
    s.x_bill("A", "rent", P(0), 800, 0, "voided", voided=True, f="9/1 整月单 1000，手工调到 800 后未收，退租时作废", lines={"rent": 1000, "discount": -200})
    s.x_bill("A", "rent", P(0), 400, 400, "paid", f="结算单：租金 1000×15÷30 = 500.00 + 减免 (−200)×500÷1000 = −100.00 = 400.00；押金抵扣",
             due_date=co, lines={"rent": 500, "discount": -100}, pays=[(400, "in", "deposit")])
    s.x_bill("A", "deposit_refund", P(0), 600, 600, "paid", f="押金 1000 − 欠缴 400 = 600.00")
    s.x_checkout("A", deposit=1000, electric_deposit=0, unpaid_total=400, compensation=0, overpaid=0, refund=600, prorated_rent=500, occupied_days=15)

    s = Scenario("SC-56", "当月部分收款后带终读退租（U-04）：行项目改写成真实构成", "F",
                 "9 月综合单 1045（租金 1000 + 水费 15 + 9/12 抄表电费 30）已收 400；9/20 带终读 1260 退租：改写为 666.67+15+90 = 771.67，欠 371.67 押金抵扣，应退 628.33",
                 room_end="vacant")
    s.room(1000)
    s.rule("当月承载单已部分收款：不作废，把**行项目本身**改写成公平构成（租金折算 + 水费 + 终读电费），不再用 discount 行吸收差额（U-04）；"
           "公平值高于已收 → 回到部分已收，差额进欠缴、从押金扣",
           "同一合同同一账期只有一段读数：退租终读覆盖当月已录的 9/12 读数（终读不得小于它，U-09），上次读数取链上上一条",
           "收入分桶按真实构成：这张单收清后 租金 666.67 / 水电 105.00 / 其他 0")
    s.bb("CHECKOUT-022", "CHECKOUT-015", "CHECKOUT-019")
    st = M(-2, 1)
    s.sign("A", st, st, year_end(st), 1000, deposit=1000, e_dep=0)
    s.pay(st, "A", 1000, type="deposit", desc="收押金 1000")
    s.reading(M(-3, 30), 1000, desc="6/30 抄基准读数 1000")
    for m in (-2, -1, 0):
        s.water(M(m, 1), P(m), "A", adults=1)
    s.reading(M(-2, 30), 1100)
    s.reading(M(-1, 30), 1200)
    s.reading(M(0, 12), 1220, desc="9/12 抄表 1220（用量 20 度 = 30.00，同步进 9 月综合单）")
    s.pay(M(-1, 2), "A", 1165, type="rent", period=P(-2), desc="收 7 月账单 1165.00")
    s.pay(M(0, 2), "A", 1165, type="rent", period=P(-1), desc="收 8 月账单 1165.00")
    s.pay(M(0, 13), "A", 400, type="rent", period=P(0), desc="9/13 收 9 月账单 400.00（部分）")
    co = M(0, 20)
    s.checkout(co, "A", electric_reading=1260)
    s.refund(M(0, 22), "A", None, desc="9/22 登记退款：全额")
    rent_p, el = pr(1000, 20, 30), D("1.5") * 60
    fair = rent_p + 15 + el
    s.x_dep("A", 1000)
    for m in (-2, -1):
        s.x_bill("A", "rent", P(m), 1165, 1165, "paid", f="1000 + 水费 15 + 100度×1.5 = 150.00 = 1165.00", lines={"rent": 1000, "water": 15, "electric": 150})
    s.x_bill("A", "rent", P(0), fair, fair, "paid", lines={"rent": rent_p, "water": 15, "electric": el},
             pays=[(400, "in", "cash"), (fair - 400, "in", "deposit")],
             f="原单 1045 已收 400；退租改写为 租金 1000×20÷30 = 666.67 + 水费 15 + 电费 (1260−1200)=60度×1.5 = 90.00 = 771.67；"
               "已收 400 + 押金抵扣 371.67")
    s.x_bill("A", "deposit_refund", P(0), D(1000) - (fair - 400), D(1000) - (fair - 400), "paid", f="押金 1000 − 欠缴 371.67 = 628.33")
    s.x_meter(P(0), lease="A", reading=1260, prev=1200, usage=60, price="1.50", amount=el,
              f="退租终读 1260 覆盖 9/12 的 1220：用量 1260−1200 = 60 度 ×1.50 = 90.00")
    s.x_bucket("A", "rent", P(0), rent=rent_p, utility=D(15) + el, other=0,
               f="400 现金 + 371.67 押金抵扣，按真实构成分桶：租金 666.67、水电 105.00、其他 0（U-04 前是 水电 45 / 其他 60）")
    s.x_checkout("A", deposit=1000, electric_deposit=0, unpaid_total=fair - 400, compensation=0, overpaid=0, refund=D(1000) - (fair - 400),
                 prorated_rent=rent_p, occupied_days=20, manual=[])

    s = Scenario("SC-58", "押金不够抵：多缴也拿来抵欠（多缴挪抵不计新收入）", "F", "押金 300；8 月欠 1000，9 月已收整月（多缴 333.33）：押金先抵 300、多缴再抵 333.33，8 月仍欠 366.67；应退 −366.67", room_end="vacant")
    s.room(1000)
    s.rule("抵扣顺序：押金（先）→ 多缴（后），按账期从老到新；押金抵扣计入收入，多缴挪抵只是转账（那笔钱收进来时已计过收入）", "押金与多缴都用尽、仍有欠缴：应退为负，不开退款单，剩余欠缴继续追缴")
    s.rule("账期口径（E1）：挪去抵欠的多缴以 ovp-offset 流水记在被抵的 8 月单上、算 8 月账期实收；9 月来源单应收已是公平值 666.67，"
           "实收按 min(已收, 应收) = 666.67 计——两期合计 633.33 + 666.67 = 1300 = 现金，不重复计")
    s.bb("CHECKOUT-005", "REPORT-002", "REPORT-011")
    st = M(-3, 1)
    s.sign("A", st, st, year_end(st), 1000, deposit=300, e_dep=0)
    s.pay(st, "A", 300, type="deposit", desc="收押金 300")
    for m in (-3, -2):
        s.pay(M(m, 3), "A", 1000, type="rent", period=P(m), desc=f"收 {P(m)} 租金 1000")
    s.pay(M(0, 3), "A", 1000, type="rent", period=P(0), desc="9/3 收 9 月租金整月 1000")
    co = M(0, 20)
    s.checkout(co, "A")
    over = D(1000) - pr(1000, 20, 30)
    s.x_dep("A", 300)
    s.x_rents("A", [P(-3), P(-2)], 1000)
    s.x_bill("A", "rent", P(-1), 1000, 300 + over, "partial", f="8 月欠 1000：押金抵扣 300.00 + 多缴挪抵 333.33 = 已收 633.33，仍欠 366.67",
             due_date=M(-1, 1), eff="overdue", pays=[(300, "in", "deposit"), (over, "in", "deposit", "ovp")], note="余额 366.67，应缴日 8/1，逾期 59 天")
    s.x_bill("A", "rent", P(0), pr(1000, 20, 30), 1000, "paid", f="9 月已收整月 1000；折算 1000×20÷30 = 666.67（应收降到公平值），多缴 1000−666.67 = 333.33 全部挪去抵 8 月欠租",
             lines={"rent": pr(1000, 20, 30)}, meta={"overpaid_out": float(over)},
             note="overpaid_out 记来源单贡献的全部多缴（含挪去抵欠的部分）；账期实收 = min(1000, 666.67)")
    s.x_count("A", "deposit_refund", 0, f="不开退款单")
    s.x_checkout("A", deposit=300, electric_deposit=0, unpaid_total=1000, compensation=0, overpaid=over, refund=D(300) - 1000 + over,
                 prorated_rent=pr(1000, 20, 30), occupied_days=20, f="应退 = 300 − 欠缴 1000 + 多缴 333.33 = −366.67")

    s = Scenario("SC-59", "带赔偿退租且押金不够：赔偿单部分抵扣，剩余追缴", "F", "押金 800；9 月租金 666.67 未收、退租赔偿 300：押金先抵租金 666.67，再抵赔偿 133.33，赔偿单仍欠 166.67；应退 −166.67", room_end="vacant")
    s.room(1000)
    s.rule("赔偿落成赔偿单排在欠缴之后一起核销；押金不够时赔偿单部分抵扣，余额作为真实债务追缴（手工类单据不受「退租后不追缴」影响）")
    s.bb("CHECKOUT-004c", "CHECKOUT-005")
    st = M(-2, 1)
    s.sign("A", st, st, year_end(st), 1000, deposit=800, e_dep=0)
    s.pay(st, "A", 800, type="deposit", desc="收押金 800")
    for m in (-2, -1):
        s.pay(M(m, 3), "A", 1000, type="rent", period=P(m), desc=f"收 {P(m)} 租金 1000")
    co = M(0, 20)
    s.checkout(co, "A", compensation=300)
    sep = pr(1000, 20, 30)
    s.x_dep("A", 800)
    s.x_rents("A", [P(-2), P(-1)], 1000)
    s.x_bill("A", "rent", P(0), 1000, 0, "voided", voided=True, f="9/1 整月单，退租时作废", lines={"rent": 1000})
    s.x_bill("A", "rent", P(0), sep, sep, "paid", f="结算单 1000×20÷30 = 666.67，押金先抵扣", due_date=co, pays=[(sep, "in", "deposit")], lines={"rent": sep})
    s.x_bill("A", "compensation", P(0), 300, D(800) - sep, "partial", f="赔偿单 300：押金剩余 800−666.67 = 133.33 抵扣，仍欠 166.67", due_date=co, eff="overdue",
             pays=[(D(800) - sep, "in", "deposit")], lines={"compensation": 300}, note="余额 166.67，应缴日 9/20，逾期 9 天")
    s.x_count("A", "deposit_refund", 0, f="不开退款单")
    s.x_checkout("A", deposit=800, electric_deposit=0, unpaid_total=sep, compensation=300, overpaid=0, refund=D(800) - sep - 300,
                 prorated_rent=sep, occupied_days=20, f="应退 = 800 − 欠缴 666.67 − 赔偿 300 = −166.67")

    s = Scenario("SC-60", "续约涨租涨押金后退租：差额押金已收、电费押金差额未收（作废），合并结算", "F", "A 3/1~8/31 押 1000/电押 300；8/20 续约 B（租 1100、押 1500、电押 400），9/20 退租 B：押金 1500+300 = 1800，多缴 366.67，应退 2166.67", room_end="vacant")
    s.room(1000)
    s.rule("续约上调押金开差额单；退租按链上实收（房屋 = A 1000 + 差额 500，电费 = A 300 + 差额单实收 0）合并结算", "没收到的电费押金差额单退租时作废、不追缴；当月已收整月租金高于折算值 → 多缴并入退还",
           "续约合同的折算按新月租 1100")
    s.bb("COMBO-001", "DEPOSIT-010", "DEPOSIT-015", "DEPOSIT-016")
    st = M(-6, 1)
    a_end = M(-1, 31)
    s.sign("A", st, st, a_end, 1000, deposit=1000, e_dep=300)
    s.pay(st, "A", 1000, type="deposit", line="deposit", desc="收房屋押金 1000")
    s.pay(st, "A", 300, type="deposit", line="electric_deposit", desc="收电费押金 300")
    for m in range(-6, 0):
        s.pay(M(m, 3), "A", 1000, type="rent", period=P(m), desc=f"收 A 的 {P(m)} 租金 1000")
    b_end = shift_year(a_end, 1)
    s.renew(M(-1, 20), "A", "B", b_end, rent=1100, deposit=1500, e_dep=400,
            desc=f"8/20 续约 A → B（{iso(M(0, 1))} ~ {iso(b_end)}）：月租 1100，押金 1500（+500），电费押金 400（+100）")
    s.pay(M(0, 2), "B", 1100, type="rent", period=P(0), desc="收 B 的 9 月租金 1100")
    s.pay(M(0, 3), "B", 500, type="deposit", line="deposit", desc="收 B 的押金差额 500（电费押金差额 100 不收）")
    co = M(0, 20)
    s.checkout(co, "B")
    s.refund(M(0, 22), "B", None, desc="9/22 登记退款：全额")
    fair = pr(1100, 20, 30)
    over = D(1100) - fair
    s.x_rents("A", [P(m) for m in range(-6, 0)], 1000)
    s.x_bill("B", "deposit", None, 1000, 1000, "paid", line="deposit", due_date=st, f="A 的房屋押金单（应缴日 3/1），结转到 B 名下")
    s.x_bill("B", "deposit", None, 300, 300, "paid", line="electric_deposit", due_date=st, f="A 的电费押金单，结转到 B 名下")
    s.x_bill("B", "deposit", None, 500, 500, "paid", line="deposit", due_date=M(0, 1), f="B 的押金差额单 1500−1000 = 500，已收")
    s.x_bill("B", "deposit", None, 100, 0, "voided", line="electric_deposit", voided=True, due_date=M(0, 1), f="B 的电费押金差额单 400−300 = 100，一分没收：退租作废")
    s.x_bill("B", "rent", P(0), fair, 1100, "paid", f="B 的 9 月租金 1100 已收整月；折算 1100×20÷30 = 733.33（应收降到公平值）；多缴 366.67",
             lines={"rent": fair}, meta={"overpaid_out": float(over)})
    s.x_bill("B", "deposit_refund", P(0), D(1800) + over, D(1800) + over, "paid", f="押金 1800（含电费押金 300）+ 多缴 366.67 = 2166.67", meta={"overpaid": float(over)})
    s.x_checkout("B", deposit=1800, electric_deposit=300, unpaid_total=0, compensation=0, overpaid=over, refund=D(1800) + over, prorated_rent=fair, occupied_days=20)
    s.x_lease("A", status="terminated", checkout_date=a_end.isoformat())
    s.x_lease("B", status="terminated", checkout_date=co.isoformat())

    s = Scenario("SC-54", "交租日 28 日：应缴日与逾期 1 天", "E", "交租日 28：8 月单应缴日 8/28 已收；9 月单应缴日 9/28 未收，今天 9/29 逾期 1 天")
    s.room(1000)
    s.rule("应缴日 = 账期月的交租日（取月内天数的较小值）；应缴日 < 今天才逾期，逾期 1 天落在 1-30 天桶")
    s.bb("CYCLE-008", "OVERDUE-002")
    st = M(-1, 1)
    s.sign("A", st, st, year_end(st), 1000, deposit=0, e_dep=0, payday=28)
    s.pay(M(-1, 28), "A", 1000, type="rent", period=P(-1), desc="8/28 收 8 月租金 1000")
    s.x_bill("A", "rent", P(-1), 1000, 1000, "paid", f="整月 1000，应缴日 8/28", due_date=M(-1, 28), lines={"rent": 1000})
    s.x_bill("A", "rent", P(0), 1000, 0, "unpaid", f="整月 1000，应缴日 9/28", due_date=M(0, 28), eff="overdue", lines={"rent": 1000}, note="今天 9/29，逾期 1 天")

    # ------------------------------------------------------------------ G 边界
    s = Scenario("SC-49", "金额上限：月租与押金 = 99999999.99，差 1 分未结清", "G", "月租、押金都取 MONEY_MAX；9 月账单 99999999.99 收 99999999.98，只欠 0.01")
    s.room("99999999.99", courtyard=3)
    s.rule("DECIMAL(10,2) 上限 99999999.99 可入库、可收款；不丢精度（不出现 1e8、99999999.98）", "差 1 分仍是 partial，逾期")
    s.bb("MONEY-010", "LIMIT-001", "DEPOSIT-009")
    st = M(0, 1)
    s.sign("A", st, st, year_end(st), "99999999.99", deposit="99999999.99", e_dep=0)
    s.pay(st, "A", "99999999.99", type="deposit", method="bank", desc="收押金 99999999.99")
    s.pay(M(0, 3), "A", "99999999.98", type="rent", period=P(0), method="bank", desc="9/3 收租金 99999999.98")
    s.x_bill("A", "deposit", None, "99999999.99", "99999999.99", "paid", line="deposit", f="押金 = MONEY_MAX，全额已收")
    s.x_bill("A", "rent", P(0), "99999999.99", "99999999.98", "partial", f="整月 99999999.99；已收 99999999.98；余额 0.01", lines={"rent": "99999999.99"},
             eff="overdue", note="余额 0.01，逾期 28 天")

    s = Scenario("SC-61", "应退超金额上限拆单（U-23）：押金与月租都是 99999999.99，月中退租", "G",
                 "9 月整月已收 99999999.99、9/15 退租折算 50000000.00：多缴 49999999.99，应退 149999999.98 → 拆成 99999999.99 + 49999999.99 两张退还单",
                 room_end="vacant")
    s.room("99999999.99", courtyard=3)
    s.rule("应退（押金 + 多缴）超过单张账单金额上限 99999999.99 时拆成几张押金退还单，多缴从最后一张往前记（detail.overpaid）",
           "折算中点：99999999.99×15÷30 = 49999999.995 → HALF_UP 50000000.00", "拆单后台账、自检按合同汇总，口径不变（自检全绿）")
    s.bb("CHECKOUT-021", "LIMIT-001")
    st = M(0, 1)
    s.sign("A", st, st, year_end(st), "99999999.99", deposit="99999999.99", e_dep=0)
    s.pay(st, "A", "99999999.99", type="deposit", method="bank", desc="收押金 99999999.99")
    s.pay(M(0, 3), "A", "99999999.99", type="rent", period=P(0), method="bank", desc="9/3 收 9 月租金 99999999.99（整月）")
    co = M(0, 15)
    s.checkout(co, "A")
    s.refund(M(0, 16), "A", None, method="bank", desc="9/16 登记退款：第一张退还单全额 99999999.99（第二张待退）")
    fair = pr("99999999.99", 15, 30)
    over = D("99999999.99") - fair
    total = D("99999999.99") + over
    s.x_dep("A", "99999999.99")
    s.x_bill("A", "rent", P(0), fair, "99999999.99", "paid", lines={"rent": fair}, meta={"overpaid_out": float(over)},
             f="已收整月 99999999.99；折算 49999999.995 → 50000000.00；多缴 49999999.99")
    s.x_bill("A", "deposit_refund", P(0), "99999999.99", "99999999.99", "paid", by_amount=True, pays=[("99999999.99", "out", "bank")],
             f="应退 99999999.99 + 49999999.99 = 149999999.98；第一张 = 上限 99999999.99（全是押金，无 overpaid），已退")
    s.x_bill("A", "deposit_refund", P(0), total - D("99999999.99"), 0, "unpaid", by_amount=True, due_date=co,
             meta={"overpaid": float(over)}, f="第二张 = 剩余 49999999.99，全部是多缴（detail.overpaid = 49999999.99），待退")
    s.x_count("A", "deposit_refund", 2, f="拆成 2 张")
    s.x_checkout("A", deposit="99999999.99", electric_deposit=0, unpaid_total=0, compensation=0, overpaid=over, refund=total,
                 prorated_rent=fair, occupied_days=15)

    s = Scenario("SC-62", "收款时间 paid_at：时区换算、微秒截断、范围校验（E2）", "E",
                 "8 月租金带 Z 时区的 8/31 16:30 收款 → 落 9/1 00:30（计 9 月到账）；早于起租日、晚于此刻被拒；9 月 23:59:59.7 收 500 → 截断为 23:59:59")
    s.room(1000)
    s.rule("客户端指定 paid_at：带时区的先换算成 Asia/Shanghai 再去掉时区；微秒截断（不四舍五入，否则 23:59:59.7 进位到次日）",
           "paid_at 早于合同起租日、晚于当前业务时间 → 400 paid_at_invalid", "到账月收入按换算后的 paid_at 归月")
    s.bb("PAY-017", "PAY-018", "PAY-019")
    st = M(-1, 1)
    s.sign("A", st, st, year_end(st), 1000, deposit=0, e_dep=0)
    s.pay(M(0, 2), "A", 1000, type="rent", period=P(-1), paid_at=f"{iso(M(-2, 31))}T10:00:00", expect_error="paid_at_invalid",
          desc=f"9/2 收 8 月租金，paid_at = {iso(M(-2, 31))} 10:00（早于起租日 {iso(st)}）。预期被拒：paid_at_invalid")
    s.pay(M(0, 2), "A", 1000, type="rent", period=P(-1), paid_at=f"{iso(M(0, 3))}T09:00:00", expect_error="paid_at_invalid",
          desc=f"9/2 收 8 月租金，paid_at = {iso(M(0, 3))} 09:00（晚于此刻 9/2 09:00）。预期被拒：paid_at_invalid")
    s.pay(M(0, 2), "A", 1000, type="rent", period=P(-1), paid_at=f"{iso(M(-1, 31))}T16:30:00Z", booked_on=M(0, 1),
          desc=f"9/2 收 8 月租金 1000，paid_at = {iso(M(-1, 31))}T16:30:00Z（UTC）→ 上海时间 {iso(M(0, 1))} 00:30")
    s.pay(M(0, 16), "A", 500, type="rent", period=P(0), paid_at=f"{iso(M(0, 15))}T23:59:59.700000",
          desc=f"9/16 收 9 月租金 500.00（部分），paid_at = {iso(M(0, 15))} 23:59:59.7")
    s.x_bill("A", "rent", P(-1), 1000, 1000, "paid", lines={"rent": 1000}, pays=[(1000, "in", "cash")], f="8 月整月 1000；两次被拒不入账，第三次收清")
    s.x_paid_at("A", "rent", P(-1), [f"{iso(M(0, 1))} 00:30:00"], f="16:30Z + 8 小时 = 次日 00:30（上海），到账月 = 9 月")
    s.x_bill("A", "rent", P(0), 1000, 500, "partial", lines={"rent": 1000}, eff="overdue", f="9 月整月 1000，已收 500",
             note="余额 500，应缴日 9/1，逾期 28 天")
    s.x_paid_at("A", "rent", P(0), [f"{iso(M(0, 15))} 23:59:59"], f="微秒截断：23:59:59.7 → 23:59:59，仍在 9/15")

    SCENARIOS.sort(key=lambda sc: (sc.group, sc.no))  # 文档与清单按「组 → 编号」排
    if MISSING_DUE:
        raise SeedError("这些未结清账单的期望缺 due_date（全局逾期/账龄汇总要用）：" + "；".join(MISSING_DUE))


# ======================================================================================
# 灌库
# ======================================================================================
SAFE_NAME_WORDS = ("test", "seed", "demo", "sandbox")


def check_database_target(args) -> str:
    url = engine.url
    db_name = url.database or ""
    print(f"目标库：{url.render_as_string(hide_password=True)}")
    if settings.is_prod:
        raise SeedError("生产模式（ENV=prod）下拒绝灌场景数据")
    return db_name


def database_has_data() -> bool:
    with SessionLocal() as db:
        return db.query(Courtyard).count() > 0


def reset_database(confirm: str | None) -> None:
    actual = engine.url.database
    if not confirm or confirm != actual:
        raise SeedError(f"--reset 必须同时给 --confirm-database，且值等于当前连接的库名 `{actual}`（实际给的是 {confirm!r}），已拒绝")
    # 额外一道闸（规格之外）：库名一眼看不出是测试/演示库就拒绝——清空的是整个库的业务数据，库名是唯一可靠的辨别依据
    if not any(w in actual.lower() for w in SAFE_NAME_WORDS) and os.getenv("SEED_SCENARIOS_ALLOW_ANY_DB") != "1":
        raise SeedError(
            f"库名 `{actual}` 不含 {'/'.join(SAFE_NAME_WORDS)} 之一，不像测试/演示库，拒绝清空。"
            f"确认就是要清空它的话，设 SEED_SCENARIOS_ALLOW_ANY_DB=1 再来"
        )
    init_db()  # 保证表存在（create_all 对已存在的表是空操作；迁移管理的库不受影响）
    tables = list(Base.metadata.sorted_tables)  # 外键依赖序：被引用的在前
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        # bill.refund_source_bill_id、receipt.replacement_id 是自引用外键，按表排序清不掉；
        # 整库清空时本连接临时关外键检查（只影响本会话）
        conn.execute(text("SET FOREIGN_KEY_CHECKS = 0"))
        for table in reversed(tables):  # 子表先清
            conn.execute(table.delete())
        conn.execute(text("SET FOREIGN_KEY_CHECKS = 1"))
        for table in tables:
            conn.execute(text(f"ALTER TABLE `{table.name}` AUTO_INCREMENT = 1"))
    print(f"已清空 {len(tables)} 张业务表（保留 alembic_version），自增 id 复位")
    init_db()  # 重建默认管理员与默认配置


def create_staff() -> None:
    password = os.getenv("SEED_STAFF_PASSWORD") or "staff123"
    with SessionLocal() as db:
        if db.query(SysUser).filter(SysUser.username == "xiaowang").first() is None:
            db.add(SysUser(
                username="xiaowang", password_hash=hash_password(password), real_name="房管员小王", phone="13900000002",
                role="staff", must_change_password=0,
            ))
            db.commit()
    print("房管员 xiaowang 已建（口令取自 SEED_STAFF_PASSWORD，未设置则用内置默认；不打印）；"
          "管理员 admin 口令取自 ADMIN_INIT_PASSWORD（未设置则为内置默认），首次登录强制改密")


def make_ctx() -> Ctx:
    with SessionLocal() as db:
        admin = db.query(SysUser).filter(SysUser.role == "admin").order_by(SysUser.id).first()
        if admin is None:
            raise SeedError("库里没有管理员账号（init_db 未执行？）")
        ns = types.SimpleNamespace(id=admin.id, role="admin", username=admin.username, real_name=admin.real_name, status=1)
    app.dependency_overrides[get_current_user] = lambda: ns  # 进程内直接以管理员身份调业务路由，不经登录
    ctx = Ctx(TestClient(app), ns)
    ctx.courtyard_ids = {}
    return ctx


def setup_master_data(c: Ctx) -> None:
    clock_module.use(FrozenClock(datetime.combine(M(-10, 1), time(8, 0))))
    cy = [
        c.call("POST", "/courtyards", json={"name": "场景一院", "address": "场景测试路 1 号", "water_price": "5.00", "electric_price": "1.50", "remark": "金额场景数据：电价 1.50"}),
        c.call("POST", "/courtyards", json={"name": "场景二院", "address": "场景测试路 2 号", "water_price": "4.50", "electric_price": "2.00", "remark": "金额场景数据：电价 2.00"}),
        c.call("POST", "/courtyards", json={"name": "场景三院（极值）", "address": "场景测试路 3 号", "water_price": "5.00", "electric_price": "1.50", "remark": "金额场景数据：只放 SC-49 / SC-61 极值场景，免得亿级金额淹没其他院落的汇总"}),
    ]
    c.courtyard_ids = {1: cy[0]["id"], 2: cy[1]["id"], 3: cy[2]["id"]}
    for i, sc in enumerate(SCENARIOS, start=1):
        spec = sc.room_spec
        body = {
            "courtyard_id": c.courtyard_ids[spec.get("courtyard", 1)], "room_no": sc.room_no,
            "rent_price": str(spec["rent"]), "area": "20", "facilities": [], "remark": f"{sc.title}",
        }
        if spec.get("electric_price") is not None:
            body["electric_price"] = str(spec["electric_price"])
        if spec.get("water_price") is not None:
            body["water_price"] = str(spec["water_price"])
        sc.room_id = c.call("POST", "/rooms", json=body)["id"]
        with SessionLocal() as db:
            # 建档日回拨到时间线起点：走接口建出来的 created_at 是真实当前时间，会让空置/入住率报表依赖「脚本运行日」
            db.execute(text("UPDATE room SET created_at = :t WHERE id = :i"), {"t": datetime.combine(M(-10, 1), time(8, 0)), "i": sc.room_id})
            db.commit()
        for key in sc.tenant_keys:
            sc.tenant_ids[key] = c.call("POST", "/tenants", json={
                "name": sc.tenant_name(key), "gender": 1, "phone": f"1390000{i:02d}{(ord(key) % 10) if key != 'T' else 0}0",
                "remark": f"[{sc.no}] 场景测试租客（无证件号）",
            })["id"]


def run_timeline(c: Ctx, quiet: bool = False) -> None:
    steps = sorted(STEPS, key=lambda s: (s.when, s.phase, s.seq))
    seen_keys: set = set()
    last_day, tick = None, 0
    for st in steps:
        if st.key is not None:
            if st.key in seen_keys:
                continue
            seen_keys.add(st.key)
        if st.when > Cal.today:
            raise SeedError(f"{st.sc.no if st.sc else '全局'} 的步骤日期 {st.when} 晚于 today {Cal.today}：{st.desc}")
        if st.when != last_day:
            last_day, tick = st.when, 0
        tick += 1
        clock_module.use(FrozenClock(datetime.combine(st.when, time(9, 0)) + timedelta(seconds=tick * 13)))
        try:
            st.fn(c, st.sc)
        except Exception as exc:
            raise SeedError(f"{st.sc.no if st.sc else '全局出账'} {st.when} 执行失败：{st.desc}\n  → {exc}") from exc
    # 收尾：时钟回到 today 傍晚，推进一次合同状态
    clock_module.use(FrozenClock(datetime.combine(Cal.today, time(18, 0))))
    c.call("GET", "/dashboard/stats")
    if not quiet:
        print(f"时间线回放完成：{len(steps)} 步，{len(SCENARIOS)} 个场景")


# ======================================================================================
# 核对（--verify）：把系统里的账与手算期望对一遍
# ======================================================================================
def _dec(x) -> Decimal | None:
    return None if x is None else q(x)


def expected_globals(grace: int = 0) -> dict:
    """全局汇总的期望：全部由各场景的手算账单期望加总得到（独立于系统的汇总口径）。

    口径取自文档：收入账单 = 非押金、非押金退还、未作废；实收每张单只计 min(已收, 应收)；
    逾期 = 未结清、非退款单、应缴日早于（today − 宽限天数，造数据时宽限 0）；
    押金台账：收取 = 未作废押金单已收；抵扣 = pay_method=deposit 流水；
    退款单里的多缴按「已退/待退」比例摊（部分退款时）。
    """
    today = Cal.today
    bills = [e.args for sc in SCENARIOS for e in sc.expects if e.kind == "bill"]
    live = [a for a in bills if not a["voided"]]
    income = [a for a in live if a["type"] not in ("deposit", "deposit_refund")]
    p0 = P(0)
    window = [P(m) for m in range(-11, 1)]
    out: dict = {"month": p0}
    out["month_due"] = sum((a["due"] for a in income if a["period"] == p0), ZERO)
    out["month_received"] = sum((min(a["recv"], a["due"]) for a in income if a["period"] == p0), ZERO)
    # 按到账月的实收 = 手工收款事件 + 押金抵扣流水（按退租日）− 退回的多缴（按退租账期）
    received_by_month: dict[str, Decimal] = {}
    income_types = ("rent", "utility", "compensation", "other", "water", "electric", "gas")  # 收入类 = 押金、押金退还以外的全部类型
    for on, btype, amount in PAY_EVENTS:
        if btype in income_types:
            key = f"{on.year:04d}-{on.month:02d}"
            received_by_month[key] = received_by_month.get(key, ZERO) + amount
    for sc in SCENARIOS:
        for e in sc.expects:
            if e.kind != "bill" or e.args["voided"] or e.args["type"] not in income_types:
                continue
            for amount, _direction, method, *tags in (e.args["pays"] or []):
                if method == "deposit" and "ovp" not in tags:
                    # 押金抵扣流水的日期：退租抵扣 = 退租日；退租后追加扣款 = 改额那天（标在 tags 里）
                    on = next((t for t in tags if isinstance(t, date)), None) or sc.checkout_dates[e.args["lease"]]
                    key = f"{on.year:04d}-{on.month:02d}"
                    received_by_month[key] = received_by_month.get(key, ZERO) + amount
    for a in live:
        if a["type"] == "deposit_refund" and (a["meta"] or {}).get("overpaid"):
            received_by_month[a["period"]] = received_by_month.get(a["period"], ZERO) - D(a["meta"]["overpaid"])
    out["received_by_month"] = {m: q(received_by_month.get(m, ZERO)) for m in window}
    out["income_by_period"] = {
        m: (sum((a["due"] for a in income if a["period"] == m), ZERO),
            sum((min(a["recv"], a["due"]) for a in income if a["period"] == m), ZERO))
        for m in window
    }
    overdue_bills = [a for a in live if a["status"] in ("unpaid", "partial") and a["type"] != "deposit_refund"
                     and a["due_date"] is not None and a["due_date"] < today - timedelta(days=grace)]
    out["overdue_count"] = len(overdue_bills)
    out["overdue_amount"] = sum((a["due"] - a["recv"] for a in overdue_bills), ZERO)
    buckets = [("1-30天", 1, 30), ("31-60天", 31, 60), ("61-90天", 61, 90), ("90天以上", 91, 10 ** 9)]
    aging = {}
    for label, lo, hi in buckets:
        rows = [a for a in overdue_bills if lo <= (today - a["due_date"]).days - grace <= hi]
        aging[label] = (len(rows), sum((a["due"] - a["recv"] for a in rows), ZERO))
    out["aging"] = aging
    # 押金台账
    deposit_bills = [a for a in live if a["type"] == "deposit"]
    refund_bills = [a for a in live if a["type"] == "deposit_refund"]
    collected = sum((a["recv"] for a in deposit_bills), ZERO)
    refunded_dep = refunded_over = pending_dep = pending_over = ZERO
    for a in refund_bills:
        due, recv = a["due"], a["recv"]
        over = D((a["meta"] or {}).get("overpaid", 0))
        unpaid = max(due - recv, ZERO)
        if recv > 0:
            over_recv = min(over * recv / due, over, recv) if due > 0 else ZERO
            refunded_dep += recv - over_recv
            refunded_over += over_recv
        if unpaid > 0:
            over_pend = min(over * unpaid / due, unpaid) if due > 0 else ZERO
            pending_over += over_pend
            pending_dep += unpaid - over_pend
    # 押金抵扣 = deposit 流水里来自押金的部分；标了 "ovp" 的是「多缴挪去抵欠」，不是押金，也不是新收入
    # 含作废单：撤销的追加扣款（作废）上一正一负两笔押金抵扣流水，净额 0
    applied = sum((x[0] for a in bills for x in (a["pays"] or []) if x[2] == "deposit" and "ovp" not in x[3:]), ZERO)
    out["ledger"] = {
        "collected": q(collected), "refunded": q(refunded_dep), "refunded_overpaid": q(refunded_over), "applied": q(applied),
        "holding": q(collected - q(refunded_dep) - applied), "pending_refund": q(pending_dep), "pending_overpaid": q(pending_over),
        "unpaid_deposit": q(sum((a["due"] - a["recv"] for a in deposit_bills if a["status"] in ("unpaid", "partial")), ZERO)),
    }
    rooms: dict = {}
    for sc in SCENARIOS:
        rooms[sc.room_end] = rooms.get(sc.room_end, 0) + 1
    out["room_status"] = rooms
    return out


def expected_occupancy() -> dict:
    """入住率与空置损失的期望：按各场景的占用区间逐日累加。

    规则（报表口径）：房间进入统计的第一天 = 建档日与最早起租日取早者（造数据时把建档日回拨到时间线起点
    M-10 月 1 日）；窗口末端收敛到今天；空置损失 = 房间标价 × 空置天数 ÷ 30，四舍五入到分。
    """
    today = Cal.today
    since = M(-10, 1)
    window = [P(m) for m in range(-11, 1)]
    w_start = date(int(window[0][:4]), int(window[0][5:]), 1)
    window_days = sum((today.day if m == P(0) else calendar.monthrange(int(m[:4]), int(m[5:]))[1]) for m in window)

    def overlap(sc, lo: date, hi: date) -> int:
        """房间在 [lo, hi] 里被占用的天数：各合同占用区间的**并集**（同日换租那天只算一天——
        一间房一天要么有人要么没人）。"""
        days: set[date] = set()
        for start, end in sc.intervals.values():
            e = min(end if end is not None else hi, hi)
            d = max(start, lo)
            while d <= e:
                days.add(d)
                d += timedelta(days=1)
        return len(days)

    rooms = []
    room_start = max(w_start, since)
    room_days = min(max((today - room_start).days + 1, 0), window_days)
    for sc in SCENARIOS:
        occupied = min(overlap(sc, room_start, today), room_days)
        vacant = room_days - occupied
        rooms.append((sc, occupied, vacant, q(D(sc.room_spec["rent"]) * vacant / 30)))
    months = {}
    for m in window:
        y, mm = int(m[:4]), int(m[5:])
        m_start = date(y, mm, 1)
        m_end = min(date(y, mm, calendar.monthrange(y, mm)[1]), today) if m == P(0) else date(y, mm, calendar.monthrange(y, mm)[1])
        lo = max(m_start, since)
        total = len(SCENARIOS) * max((m_end - lo).days + 1, 0)
        occupied = sum(min(overlap(sc, lo, m_end), max((m_end - lo).days + 1, 0)) for sc in SCENARIOS) if since <= m_end else 0
        months[m] = (occupied, total)
    return {"rooms": rooms, "window_days": window_days, "months": months}


def load_registry() -> None:
    """从库里按房间号 SC-xx 找回房间、租客、合同 id（合同 key 按起租日顺序：A、B……；换租场景按租客）。"""
    with SessionLocal() as db:
        for sc in SCENARIOS:
            room = db.query(Room).filter(Room.room_no == sc.room_no).first()
            if room is None:
                continue
            sc.room_id = room.id
            tenants = {t.name: t.id for t in db.query(Tenant).filter(Tenant.name.like(f"{sc.no}租客%")).all()}
            for key in sc.tenant_keys:
                sc.tenant_ids[key] = tenants.get(sc.tenant_name(key))
            leases = db.query(Lease).filter(Lease.room_id == room.id).order_by(Lease.start_date, Lease.id).all()
            if sc.no == "SC-46":
                for lease in leases:
                    sc.leases["A" if lease.tenant_id == sc.tenant_ids["A"] else "C"] = lease.id
            else:
                for key, lease in zip("ABCDEF", leases):
                    sc.leases[key] = lease.id


def verify(c: Ctx) -> int:
    load_registry()
    clock_module.use(FrozenClock(datetime.combine(Cal.today, time(18, 0))))
    fails = passes = xfails = 0
    xpasses: list[str] = []

    def report(sc, ok, what, detail="", known=None):
        nonlocal fails, passes, xfails
        if known:
            if ok:
                passes += 1
                xpasses.append(f"{sc.no} {what}（标了已知缺陷 {known}，但这次核对通过：系统可能已修，请去掉标记）")
            else:
                xfails += 1
                print(f"  ~ {sc.no} {what}  [已知疑似缺陷 {known}] {detail}")
            return
        if ok:
            passes += 1
        else:
            fails += 1
            print(f"  ✗ {sc.no} {what}  {detail}")

    with SessionLocal() as db:
        for sc in SCENARIOS:
            if sc.room_id is None:
                report(sc, False, "场景房间不存在", "（库里没有灌这个场景？）")
                continue
            for e in sc.expects:
                a = e.args
                try:
                    if e.kind == "bill":
                        found = find_bills(db, sc.lid(a["lease"]), type=a["type"], period=a["period"], line=a["line"],
                                           due_date=a["due_date"], voided=a["voided"], amount=a["amount"])
                        tag = f"账单[{a['lease']} {a['type']} {a['period'] or '-'}{'/' + a['line'] if a['line'] else ''}{' 作废' if a['voided'] else ''}{' 应缴日' + iso(a['due_date']) if a['due_date'] else ''}{' 应收' + _fmt(a['amount']) if a['amount'] is not None else ''}]"
                        if len(found) != 1:
                            report(sc, False, tag, f"应恰好 1 张，实际 {len(found)} 张", e.known)
                            continue
                        b = found[0]
                        got = (q(b.amount_due), q(b.amount_received), b.status)
                        want = (a["due"], a["recv"], a["status"])
                        report(sc, got == want, tag, f"期望 应收/已收/状态 = {want}，实际 {got}", e.known)
                        if a["lines"] is not None:
                            detail = b.detail if isinstance(b.detail, dict) else {}
                            lines = {k: q(v) for k, v in detail.items() if k in AMOUNT_KEYS}
                            report(sc, lines == a["lines"], tag + " 费用行项目", f"期望 {a['lines']}，实际 {lines}", e.known)
                        if a["meta"]:
                            detail = b.detail if isinstance(b.detail, dict) else {}
                            want_meta = dict(a["meta"])
                            for k, v in want_meta.items():
                                if v == REFUND_BILL:
                                    refunds = find_bills(db, sc.lid(a["lease"]), type="deposit_refund")
                                    want_meta[k] = refunds[0].id if len(refunds) == 1 else f"（该合同退还单 {len(refunds)} 张）"
                            ok_meta = all(
                                (abs(Decimal(str(detail.get(k, 0))) - Decimal(str(v))) < Decimal("0.005")) if isinstance(v, float)
                                else str(detail.get(k)) == str(v)
                                for k, v in want_meta.items()
                            )
                            report(sc, ok_meta, tag + " detail 元信息", f"期望 {want_meta}，实际 { {k: detail.get(k) for k in want_meta} }", e.known)
                        if a["pays"] is not None:
                            recs = db.query(PaymentRecord).filter(PaymentRecord.bill_id == b.id).order_by(PaymentRecord.id).all()
                            got_p = [(q(r.amount), r.direction, r.pay_method) for r in recs]
                            want_p = [tuple(x[:3]) for x in a["pays"]]  # 第 4 项起（"ovp"、日期）只是给汇总期望的标记
                            report(sc, got_p == want_p, tag + " 流水", f"期望 {want_p}，实际 {got_p}", e.known)
                        if a["eff"] is not None:
                            data = c.call("GET", f"/bills/{b.id}")
                            report(sc, data["effective_status"] == a["eff"], tag + " 展示状态", f"期望 {a['eff']}，实际 {data['effective_status']}", e.known)
                    elif e.kind == "bucket":
                        found = find_bills(db, sc.lid(a["lease"]), type=a["type"], period=a["period"], due_date=a["due_date"])
                        tag = f"收入分桶[{a['lease']} {a['type']} {a['period'] or '-'}]"
                        if len(found) != 1:
                            report(sc, False, tag, f"应恰好 1 张，实际 {len(found)} 张", e.known)
                            continue
                        b = found[0]
                        recs = [r for r in db.query(PaymentRecord).filter(PaymentRecord.bill_id == b.id).all()
                                if r.direction == "in" and not (r.idempotency_key or "").startswith("ovp-offset:")]
                        got_b = [ZERO, ZERO, ZERO]
                        for r in recs:
                            for i, v in enumerate(split_payment(b.type, b.detail, b.amount_due, r.amount)):
                                got_b[i] += D(v)
                        got_b[0] -= a["returned"]
                        tol = Decimal("0.01") * max(len(recs), 1)
                        ok_b = all(abs(g - w) <= tol for g, w in zip(got_b, a["want"]))
                        report(sc, ok_b, tag + "（租金, 水电, 其他）", f"期望 {a['want']}，实际 {tuple(q(x) for x in got_b)}（容差 {tol}）", e.known)
                    elif e.kind == "water_none":
                        n = db.query(WaterCharge).filter(WaterCharge.lease_id == sc.lid(a["lease"]), WaterCharge.billing_month == a["period"]).count()
                        report(sc, n == 0, f"水费[{a['period']}] 应已删除", f"实际还有 {n} 条")
                    elif e.kind == "paid_at":
                        found = find_bills(db, sc.lid(a["lease"]), type=a["type"], period=a["period"])
                        recs = db.query(PaymentRecord).filter(PaymentRecord.bill_id == found[0].id).order_by(PaymentRecord.id).all() if len(found) == 1 else []
                        got_t = [r.paid_at.strftime("%Y-%m-%d %H:%M:%S") for r in recs]
                        report(sc, got_t == a["times"], f"流水 paid_at[{a['lease']} {a['type']} {a['period']}]", f"期望 {a['times']}，实际 {got_t}")
                    elif e.kind == "preview":
                        pv, fm = sc.vars.get("preview", {}).get(a["lease"]), sc.vars.get("checkout", {}).get(a["lease"])
                        if pv is None or fm is None:
                            print(f"  · {sc.no} 退租预览一致性只在灌库的同一进程里核对（单独 --verify 时跳过）")
                            continue
                        keys = ("deposit", "electric_deposit", "unpaid_total", "compensation", "overpaid", "refund",
                                "occupied_days", "prorated_rent", "bills_created", "refund_bill_pending")
                        diff = {k: (pv.get(k), fm.get(k)) for k in keys if pv.get(k) != fm.get(k)}
                        norm = lambda rows: [(r.get("type"), r.get("period"), r.get("amount"), r.get("bill_id") if not r.get("new") else "新") for r in rows]
                        if norm(pv.get("offset_bills", [])) != norm(fm.get("offset_bills", [])):
                            diff["offset_bills"] = (pv.get("offset_bills"), fm.get("offset_bills"))
                        if pv.get("manual_offset_bills") != fm.get("manual_offset_bills"):
                            diff["manual_offset_bills"] = (pv.get("manual_offset_bills"), fm.get("manual_offset_bills"))
                        report(sc, not diff and pv.get("dry_run") is True and fm.get("dry_run") is False,
                               f"退租预览 == 正式退租[{a['lease']}]", f"不一致：{diff}；dry_run 标记 {pv.get('dry_run')}/{fm.get('dry_run')}")
                    elif e.kind == "count":
                        query = db.query(Bill).filter(Bill.lease_id == sc.lid(a["lease"]), Bill.type == a["type"])
                        if a["period"]:
                            query = query.filter(Bill.period == a["period"])
                        if not a["include_voided"]:
                            query = query.filter(Bill.status != "voided")
                        rows = query.all()
                        if a["line"]:
                            rows = [b for b in rows if bill_kind.deposit_line(b.detail) == a["line"]]
                        report(sc, len(rows) == a["n"], f"数量[{a['lease']} {a['type']} {a['period'] or '-'}]", f"期望 {a['n']} 张，实际 {len(rows)} 张")
                    elif e.kind == "lease":
                        data = c.call("GET", f"/leases/{sc.lid(a['lease'])}")
                        for k, v in a["fields"].items():
                            got_v = data.get(k)
                            if isinstance(v, (int, float, Decimal)) and not isinstance(v, bool) and got_v is not None:
                                ok_v = q(got_v) == q(v)
                            else:
                                ok_v = got_v == v
                            report(sc, ok_v, f"合同[{a['lease']}].{k}", f"期望 {v}，实际 {got_v}")
                    elif e.kind == "meter":
                        query = db.query(MeterReading).filter(MeterReading.room_id == sc.room_id, MeterReading.meter_type == a["meter"],
                                                              MeterReading.billing_month == a["period"])
                        if a["lease"]:
                            query = query.filter(MeterReading.lease_id == sc.lid(a["lease"]))
                        rows = query.all()
                        if len(rows) != 1:
                            report(sc, False, f"读数[{a['meter']} {a['period']} {a['lease'] or '空置期'}]", f"应恰好 1 条，实际 {len(rows)} 条")
                            continue
                        r = rows[0]
                        got_m = (_dec(r.reading), _dec(r.previous_reading), _dec(r.usage_amount), _dec(r.unit_price), _dec(r.amount))
                        want_m = (_dec(a["reading"]), _dec(a["prev"]), _dec(a["usage"]), a["price"], _dec(a["amount"]))
                        report(sc, got_m == want_m, f"读数[{a['meter']} {a['period']} {a['lease'] or '空置期'}]", f"期望 (读数,上次,用量,单价,金额)={want_m}，实际 {got_m}")
                    elif e.kind == "water":
                        r = db.query(WaterCharge).filter(WaterCharge.lease_id == sc.lid(a["lease"]), WaterCharge.billing_month == a["period"]).first()
                        if r is None:
                            report(sc, False, f"水费[{a['period']}]", "没有水费记录")
                            continue
                        got_w = (r.adults, r.children, _dec(r.adult_price), _dec(r.child_price), _dec(r.amount))
                        want_w = (a["adults"], a["children"], a["adult_price"], a["child_price"], a["amount"])
                        report(sc, got_w == want_w, f"水费[{a['period']}]", f"期望 (大人,小孩,大人价,小孩价,金额)={want_w}，实际 {got_w}")
                    elif e.kind == "checkout":
                        lease = db.get(Lease, sc.lid(a["lease"]))
                        log = (db.query(OperationLog).filter(OperationLog.module == "合同", OperationLog.action == "退租结算")
                               .order_by(OperationLog.id).all())
                        mine = [x for x in log if isinstance(x.detail, dict) and x.detail.get("lease_no") == lease.lease_no]
                        if len(mine) != 1:
                            report(sc, False, f"退租结算[{a['lease']}]", f"操作日志里应有 1 条，实际 {len(mine)} 条")
                            continue
                        d = mine[0].detail
                        for k, v in a["fields"].items():
                            got_v = d.get(k)
                            ok_v = (got_v == v) if isinstance(v, int) else (q(got_v) == v)
                            report(sc, ok_v, f"退租结算[{a['lease']}].{k}", f"期望 {v}，实际 {got_v}")
                        for key, want_rows in (("manual_offset_bills", a["manual"]), ("offset_bills", a["offsets"])):
                            if want_rows is None:
                                continue
                            got_rows = [(r.get("type"), q(r.get("amount"))) for r in (d.get(key) or [])]
                            report(sc, got_rows == want_rows, f"退租结算[{a['lease']}].{key}", f"期望 {want_rows}，实际 {got_rows}")
                    elif e.kind == "room":
                        room = db.get(Room, sc.room_id)
                        db.refresh(room)
                        report(sc, room.status == a["status"], "房态", f"期望 {a['status']}，实际 {room.status}")
                    elif e.kind == "room_price":
                        room = db.get(Room, sc.room_id)
                        db.refresh(room)
                        report(sc, q(room.electric_price) == a["electric_price"], "房间电价", f"期望 {a['electric_price']}，实际 {room.electric_price}")
                    elif e.kind == "backfill":
                        data = c.call("POST", "/system/electric-deposit-backfill", params={"dry_run": "true"})
                        ids = [x["lease_id"] for x in data["leases"]]
                        report(sc, ids == [sc.lid(a["lease"])] and data["amount"] == "300.00" and data["count"] == 1, "补开预览",
                               f"期望只列出本合同、金额 300.00，实际 {data}")
                except SeedError as exc:
                    report(sc, False, f"{e.kind} 期望无法执行", str(exc))
    # 覆盖：每个场景名下的每一张账单都必须有手算期望（作废的也要）
    with SessionLocal() as db:
        for sc in SCENARIOS:
            if sc.room_id is None:
                continue
            covered: set[int] = set()
            for e in sc.expects:
                if e.kind == "bill":
                    a = e.args
                    for b in find_bills(db, sc.lid(a["lease"]), type=a["type"], period=a["period"], line=a["line"],
                                        due_date=a["due_date"], voided=a["voided"], amount=a["amount"]):
                        covered.add(b.id)
            for b in db.query(Bill).filter(Bill.lease_id.in_(list(sc.leases.values()))).order_by(Bill.id).all():
                report(sc, b.id in covered, f"账单覆盖 #{b.id} {b.type} {b.period} 应收{b.amount_due} 已收{b.amount_received} {b.status}",
                       "没有对应的手算期望")
    # 全局汇总：由手算期望加总，对比工作台/押金台账/收入报表
    class _G:
        no = "全局"

    exp = expected_globals()
    dash = c.call("GET", "/dashboard/stats")
    kpi = dash["kpi"]

    def near(a, b):
        return abs(Decimal(str(a)) - Decimal(str(b))) < Decimal("0.005")

    for key, want in (("month_due", exp["month_due"]), ("month_received", exp["month_received"]), ("overdue_amount", exp["overdue_amount"])):
        report(_G, near(kpi[key], want), f"工作台 KPI {key}", f"期望 {want}，实际 {kpi[key]}")
    report(_G, kpi["overdue_count"] == exp["overdue_count"], "工作台 KPI overdue_count", f"期望 {exp['overdue_count']}，实际 {kpi['overdue_count']}")
    report(_G, near(kpi["deposit_refund_pending"], exp["ledger"]["pending_refund"]), "工作台 deposit_refund_pending",
           f"期望 {exp['ledger']['pending_refund']}，实际 {kpi['deposit_refund_pending']}")
    report(_G, near(kpi["deposit_overpaid_pending"], exp["ledger"]["pending_overpaid"]), "工作台 deposit_overpaid_pending",
           f"期望 {exp['ledger']['pending_overpaid']}，实际 {kpi['deposit_overpaid_pending']}")
    for row in dash["aging"]:
        n, amt = exp["aging"][row["label"]]
        report(_G, row["count"] == n and near(row["amount"], amt), f"账龄桶 {row['label']}", f"期望 {n} 张/{amt}，实际 {row['count']} 张/{row['amount']}")
    report(_G, dash["room_status"] == exp["room_status"], "工作台 room_status", f"期望 {exp['room_status']}，实际 {dash['room_status']}")
    rep = c.call("GET", "/reports/deposit")["summary"]
    for key, want in exp["ledger"].items():
        report(_G, near(rep[key], want), f"押金台账 {key}", f"期望 {want}，实际 {rep[key]}")
    inc = c.call("GET", "/reports/income", params={"months": 12})
    for row in inc["rows"]:
        report(_G, near(row["received"], exp["received_by_month"][row["month"]]), f"收入报表 {row['month']} 到账月实收（三桶合计，已冲回多缴）",
               f"期望 {exp['received_by_month'][row['month']]}，实际 {row['received']}")
        due_w, rec_w = exp["income_by_period"][row["month"]]
        report(_G, near(row["due"], due_w) and near(row["period_received"], rec_w), f"收入报表 {row['month']} 应收/账期实收",
               f"期望 {due_w}/{rec_w}，实际 {row['due']}/{row['period_received']}")
    # 各院落本账期应收/实收（工作台 courtyard_collection）：按场景所在院落归集
    by_cy: dict[int, list] = {}
    for sc in SCENARIOS:
        cy = sc.room_spec.get("courtyard", 1)
        for e in sc.expects:
            a = e.args
            if e.kind == "bill" and not a["voided"] and a["type"] not in ("deposit", "deposit_refund") and a["period"] == P(0):
                by_cy.setdefault(cy, []).append(a)
    names = {1: "场景一院", 2: "场景二院", 3: "场景三院（极值）"}
    got_cy = {r["name"]: r for r in dash["courtyard_collection"]}
    for cy, name in names.items():
        due_w = sum((a["due"] for a in by_cy.get(cy, [])), ZERO)
        rec_w = sum((min(a["recv"], a["due"]) for a in by_cy.get(cy, [])), ZERO)
        r = got_cy.get(name)
        report(_G, r is not None and near(r["amount_due"], due_w) and near(r["amount_received"], rec_w), f"院落收款汇总 {name}",
               f"期望 应收/实收 = {due_w}/{rec_w}，实际 {None if r is None else (r['amount_due'], r['amount_received'])}")
    # 宽限天数改成 3 再核对一遍工作台逾期与账龄（核对完立刻还原）
    c.call("PUT", "/config", json={"items": {"overdue_grace_days": "3"}})
    try:
        exp3 = expected_globals(grace=3)
        dash3 = c.call("GET", "/dashboard/stats")
        k3 = dash3["kpi"]
        report(_G, k3["overdue_count"] == exp3["overdue_count"] and near(k3["overdue_amount"], exp3["overdue_amount"]),
               "宽限 3 天：工作台逾期张数/金额", f"期望 {exp3['overdue_count']}/{exp3['overdue_amount']}，实际 {k3['overdue_count']}/{k3['overdue_amount']}")
        for row in dash3["aging"]:
            n, amt = exp3["aging"][row["label"]]
            report(_G, row["count"] == n and near(row["amount"], amt), f"宽限 3 天：账龄桶 {row['label']}", f"期望 {n} 张/{amt}，实际 {row['count']} 张/{row['amount']}")
        sc32 = next(x for x in SCENARIOS if x.no == "SC-32")
        with SessionLocal() as db:
            for days in (1, 30, 31, 60, 61, 90, 91):
                b = find_bills(db, sc32.lid("A"), type="other", due_date=Cal.today - timedelta(days=days))[0]
                eff = c.call("GET", f"/bills/{b.id}")["effective_status"]
                want = "overdue" if days - 3 > 0 else "unpaid"
                report(sc32, eff == want, f"宽限 3 天：逾期 {days} 天的单展示状态", f"期望 {want}，实际 {eff}")
    finally:
        c.call("PUT", "/config", json={"items": {"overdue_grace_days": "0"}})
    # 入住率与空置损失
    occ = expected_occupancy()
    vac = c.call("GET", "/reports/vacancy", params={"months": 12})
    report(_G, vac["window_days"] == occ["window_days"], "空置报表 window_days", f"期望 {occ['window_days']}，实际 {vac['window_days']}")
    by_room = {r["room_no"]: r for r in vac["rows"]}
    for sc, occupied, vacant, loss in occ["rooms"]:
        r = by_room.get(sc.room_no)
        if r is None:
            report(sc, False, "空置报表", "没有这间房")
            continue
        got_v = (r["occupied_days"], r["vacant_days"], q(r["estimated_loss"]))
        report(sc, got_v == (occupied, vacant, loss), "空置报表 (在住天数, 空置天数, 估算损失)", f"期望 {(occupied, vacant, loss)}，实际 {got_v}",
               KNOWN_VACANCY.get(sc.no))
    orows = {r["month"]: r for r in c.call("GET", "/reports/occupancy", params={"months": 12})["rows"]}
    for month, (occupied, total) in occ["months"].items():
        r = orows[month]
        report(_G, (r["occupied_room_days"], r["total_room_days"]) == (occupied, total), f"入住率 {month} (在住房日, 总房日)",
               f"期望 {(occupied, total)}，实际 {(r['occupied_room_days'], r['total_room_days'])}")
    # 全局：自检
    inv = c.call("GET", "/system/invariants")
    bad = [(x["key"], x["violations"], x["samples"]) for x in inv["checks"] if not x["ok"]]

    report(_G, not bad, "不变量自检 /system/invariants", f"违规项 {bad}")
    for x in xpasses:
        print(f"  ! XPASS {x}")
    print(f"核对完成：通过 {passes} 项，失败 {fails} 项，已知疑似缺陷 xfail {xfails} 项（期望按 --today 2026-09-29 推演"
          + ("" if Cal.today == EXPECT_TODAY else f"；当前 today={Cal.today}，数字不适用！") + "）")
    return fails


# ======================================================================================
# 清单与文档
# ======================================================================================
def print_list() -> None:
    load_registry()
    with SessionLocal() as db:
        print(f"{'编号':<7}{'房间':<8}{'租客':<14}{'合同(id:合同号)':<44}一句话")
        for sc in SCENARIOS:
            if sc.room_id is None:
                print(f"{sc.no:<7}（未灌库）")
                continue
            leases = ", ".join(f"{k}={sc.leases[k]}:{db.get(Lease, sc.leases[k]).lease_no}" for k in sc.leases)
            tn = "/".join(sc.tenant_name(k) for k in sc.tenant_keys)
            print(f"{sc.no:<7}{sc.room_no:<8}{tn:<14}{leases:<44}{sc.title}")


def print_scenario_table() -> None:
    print("\n场景清单（编号 / 房间 / 租客 / 一句话）：")
    for sc in SCENARIOS:
        tn = "/".join(sc.tenant_name(k) for k in sc.tenant_keys)
        print(f"  {sc.no}  房间 {sc.room_no:<6} 租客 {tn:<18} {sc.title}：{sc.one}")


def _fmt(v) -> str:
    if isinstance(v, Decimal):
        return f"{v:.2f}"
    return str(v)


def _tbl(rows: list[list], header: list[str], align: list[str] | None = None) -> list[str]:
    align = align or ["---"] * len(header)
    return ["| " + " | ".join(header) + " |", "|" + "|".join(align) + "|"] + ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]


def _ledger_sources() -> dict[str, str]:
    """押金台账各栏的「来源」说明：逐张退还单 / 押金单 / 抵扣流水列出场景与金额（与 expected_globals 同一算法）。"""
    refunded_over, pending, applied, unpaid_dep = [], [], [], []
    for sc in SCENARIOS:
        app_sum = ZERO
        for e in sc.expects:
            if e.kind != "bill":
                continue
            a = e.args
            app_sum += sum((x[0] for x in (a["pays"] or []) if x[2] == "deposit" and "ovp" not in x[3:]), ZERO)
            if a["voided"]:
                continue
            if a["type"] == "deposit_refund":
                due, recv = a["due"], a["recv"]
                over = D((a["meta"] or {}).get("overpaid", 0))
                unpaid = max(due - recv, ZERO)
                if recv > 0 and over > 0:
                    refunded_over.append(f"{sc.no} {_fmt(q(min(over * recv / due, over, recv)))}")
                if unpaid > 0:
                    op = q(min(over * unpaid / due, unpaid)) if over > 0 else ZERO
                    pending.append(f"{sc.no} 待退 {_fmt(unpaid)}" + (f"（其中多缴 {_fmt(over)}×{_fmt(unpaid)}÷{_fmt(due)} = {_fmt(op)}）" if over > 0 else ""))
            elif a["type"] == "deposit" and a["status"] in ("unpaid", "partial"):
                unpaid_dep.append(f"{sc.no} {_fmt(a['due'] - a['recv'])}")
        if app_sum:
            applied.append(f"{sc.no} {_fmt(app_sum)}")
    return {"refunded_overpaid": " + ".join(refunded_over), "pending": "；".join(pending),
            "applied": " + ".join(applied), "unpaid_deposit": " + ".join(unpaid_dep)}


def global_doc() -> list[str]:
    """文档里的「全局汇总期望」：由各场景的手算账单期望加总，不是从系统读出来的。"""
    g = expected_globals()
    occ = expected_occupancy()
    src = _ledger_sources()
    big = [sc.no for sc in SCENARIOS if sc.room_spec.get("courtyard") == 3]
    out = [
        "## 0. 全局汇总期望（today = 2026-09-29，全部由各场景的手算期望加总）\n",
        "这一节回答「全库汇总数字应该是多少」：工作台、押金台账、收入报表、入住率与空置报表。每个数字都是下面各场景期望账单的加总，"
        f"`--verify` 逐项核对。**{'、'.join(big)} 单独放在「场景三院（极值）」，它们的亿级金额只影响全库汇总（工作台总数、台账、报表），不影响其他两个院落的汇总。**\n",
        "### 0.1 工作台 `GET /dashboard/stats`（账期 2026-09）\n",
        "- `kpi.month_due`（本账期应收）= 2026-09 账期全部未作废的收入类账单（非押金、非退款）应收之和 = **" + _fmt(g["month_due"]) + "**，"
        "其中 SC-49 的 99999999.99 与 SC-61 的 50000000.00；退租多缴来源单按公平应收计（E1，不 floor）",
        "- `kpi.month_received`（本账期实收）= 每张单取 min(已收, 应收) 之和 = **" + _fmt(g["month_received"]) + "**（多缴来源单只计到公平应收，退还 / 挪抵的多缴不重复计）",
        f"- `kpi.overdue_count` = **{g['overdue_count']}** 张，`kpi.overdue_amount` = **{_fmt(g['overdue_amount'])}**（未结清、非退款单、应缴日 < 今天；宽限 0 天）",
        f"- `kpi.deposit_refund_pending` = **{_fmt(g['ledger']['pending_refund'])}**，`kpi.deposit_overpaid_pending` = **{_fmt(g['ledger']['pending_overpaid'])}**（{src['pending']}）",
        f"- `room_status` = {g['room_status']}（在租 = 仍有生效合同的场景数；空置 = 已全部退租/取消；已预订 = SC-06 的 2028 年待生效合同）",
        "",
        "**账龄分桶 `aging`**（宽限 0 天，逾期天数 = 今天 − 应缴日）\n",
    ]
    out += _tbl([[k, v[0], _fmt(v[1])] for k, v in g["aging"].items()], ["桶", "张数", "金额"], ["---", "---:", "---:"])
    g3 = expected_globals(grace=3)
    out += ["", f"> 宽限天数（系统参数 `overdue_grace_days`）改成 3 之后：`overdue_count` = **{g3['overdue_count']}**，`overdue_amount` = **{_fmt(g3['overdue_amount'])}**；账龄桶："
            + "；".join(f"{k} {v[0]} 张/{_fmt(v[1])}" for k, v in g3["aging"].items())
            + "。逾期天数 = 今天 − 应缴日 − 宽限；应缴日 ≥ 今天 − 宽限 的不算逾期。`--verify` 会临时改成 3 核对后还原。"]
    L = g["ledger"]
    out += [
        "",
        "### 0.2 押金台账 `GET /reports/deposit`\n",
        "收取 = 未作废押金类账单（房屋押金 + 电费押金）已收之和；已退 = 退款单已退部分里的押金部分，多缴按「已退÷应退」比例从中拆出；"
        "抵扣 = 幂等键 `dep-offset:` 前缀的押金抵扣流水之和（含退租后追加扣款；撤销追加扣款记负数流水，净额自动减回）；在手 = 收取 − 已退(押金部分) − 抵扣。\n",
    ]
    out += _tbl([
        ["collected 累计收取", _fmt(L["collected"]), "含 SC-49、SC-61 各 99999999.99"],
        ["refunded 已退（押金部分）", _fmt(L["refunded"]), ""],
        ["refunded_overpaid 已退（多缴部分）", _fmt(L["refunded_overpaid"]), src["refunded_overpaid"]],
        ["applied 押金抵扣欠缴", _fmt(L["applied"]), src["applied"] + "；不含 SC-58 的「多缴挪抵」333.33、SC-15 撤销前 K1/K2 动到的多缴（那些钱不是押金）"],
        ["holding 在手押金", _fmt(L["holding"]), "= collected − refunded − applied"],
        ["pending_refund 待退（押金部分）", _fmt(L["pending_refund"]), "各待退退还单的未退额减去其中按比例拆出的多缴（见下一行）"],
        ["pending_overpaid 待退（多缴部分）", _fmt(L["pending_overpaid"]), src["pending"]],
        ["unpaid_deposit 未收押金", _fmt(L["unpaid_deposit"]), src["unpaid_deposit"]],
    ], ["字段", "期望", "来源"], ["---", "---:", "---"])
    out += ["", "### 0.3 收入报表 `GET /reports/income?months=12`\n",
            "`due` / `period_received` 按**账期**加总（`period_received` 每张单取 min(已收, 应收)；退租多缴来源单的应收已是公平值，"
            "所以「将随押金退还的多缴」与「挪去抵欠的多缴」都自动不计入，E1）；`received` 按**到账月**（流水 paid_at 所在月）"
            "加总收入类流水（含退租押金抵扣流水、退租后追加扣款的押金抵扣流水，不含「多缴挪去抵欠」流水、不含作废单上的流水），"
            "再减去该月退租账期退回给租客的多缴（退还单 `detail.overpaid`，`overpaid_returned`）。\n"]
    rows = []
    for m, (due, per) in g["income_by_period"].items():
        rows.append([m, _fmt(due), _fmt(per), _fmt(g["received_by_month"][m])])
    out += _tbl(rows, ["月份", "due 应收", "period_received 账期实收", "received 到账月实收（已冲回多缴）"], ["---", "---:", "---:", "---:"])
    out += ["", "### 0.4 入住率 `GET /reports/occupancy` 与空置损失 `GET /reports/vacancy`\n",
            "各房间「进入统计」的第一天 = 建档日与最早起租日取早者；灌库时把房间建档时间回拨到时间线起点（2025-11-01），所以每间房统计窗口 "
            f"= 2025-11-01 ~ 2026-09-29 共 {occ['window_days'] and (Cal.today - M(-10, 1)).days + 1} 天（窗口总长 {occ['window_days']} 天里这间房存在的部分）。"
            "占用天数 = 各合同占用区间（起租日 ~ 退租日 / 取消则 0 / 仍在住算到今天）与窗口的交集，**多份合同取并集**"
            "（同日换租那天只算一天：一间房一天要么有人要么没人）；空置损失 = 房间标价 × 空置天数 ÷ 30，四舍五入到分。"
            "SC-46 那一行（同日换租）在住 91 天：以前系统把 9/10 算了两次（「疑似缺陷」D-03），已在修复轮 G1 修掉。\n"]
    orows = [[m, o, t, ("—" if not t else f"{round(o / t * 100, 1)}%")] for m, (o, t) in occ["months"].items()]
    out += _tbl(orows, ["月份", "在住房日", "总房日", "入住率"], ["---", "---:", "---:", "---:"])
    out += ["", "**各房空置报表期望**（`rows[].occupied_days / vacant_days / estimated_loss`）\n"]
    vrows = [[sc.room_no, _fmt(D(sc.room_spec["rent"])), occupied, vacant, _fmt(loss)] for sc, occupied, vacant, loss in occ["rooms"]]
    out += _tbl(vrows, ["房间", "标价", "在住天数", "空置天数", "估算损失"], ["---", "---:", "---:", "---:", "---:"])
    out.append("")
    return out


def index_doc() -> list[str]:
    out = ["## 场景索引\n"]
    rows = []
    for sc in SCENARIOS:
        tn = "/".join(sc.tenant_name(k) for k in sc.tenant_keys)
        rows.append([sc.no, sc.room_no, tn, sc.title, sc.one])
    out += _tbl(rows, ["编号", "房间", "租客", "标题", "一句话"])
    out.append("")
    return out


def blackbox_doc() -> list[str]:
    mapping: dict[str, list[str]] = {}
    for sc in SCENARIOS:
        for case in sc.blackbox:
            mapping.setdefault(case, []).append(sc.no)
    out = ["## 附：黑盒用例 → 场景对照\n",
           "黑盒文档 `docs/testing/金额逻辑黑盒测试用例.md` 里的编号与本清单场景的对应（场景只覆盖「造得出静态数据」的用例；"
           "纯入参校验、权限、并发、导入类用例不在此列）。\n"]
    out += _tbl([[k, "、".join(v)] for k, v in sorted(mapping.items())], ["黑盒用例", "场景"])
    out.append("")
    return out


def emit_doc(path: str, with_ids: bool = False) -> None:
    out: list[str] = index_doc() + global_doc()
    cur_group = None
    ids: dict = {}
    if with_ids:
        load_registry()
        with SessionLocal() as db:
            for sc in SCENARIOS:
                if sc.room_id is not None:
                    ids[sc.no] = (sc.room_id, {k: (v, db.get(Lease, v).lease_no) for k, v in sc.leases.items()})
    for sc in SCENARIOS:
        if sc.group != cur_group:
            cur_group = sc.group
            out.append(f"\n## {GROUPS[sc.group]}\n")
        tn = "、".join(f"`{sc.tenant_name(k)}`" for k in sc.tenant_keys)
        out.append(f"### {sc.no} {sc.title}\n")
        out.append(f"- **一句话**：{sc.one}")
        idtxt = ""
        if sc.no in ids:
            room_id, lmap = ids[sc.no]
            idtxt = f" 本次灌库：房间 id={room_id}；合同 " + "、".join(f"{k}=id {v[0]}（{v[1]}）" for k, v in lmap.items()) + "。"
        out.append(f"- **怎么找**：房间号 `{sc.room_no}`，租客 {tn}；合同 `GET /api/v1/leases?keyword={sc.no}`，"
                   f"备注以 `[{sc.no}]` 开头；账单 `GET /api/v1/bills?lease_id=<合同id>`。" + idtxt)
        if sc.room_spec:
            rs = sc.room_spec
            extra = []
            if rs.get("electric_price") is not None:
                extra.append(f"房间电价 {rs['electric_price']}（覆盖院落价）")
            if rs.get("water_price") is not None:
                extra.append(f"房间水价 {rs['water_price']}（历史字段）")
            out.append(f"- **房间**：标价 {rs['rent']}，{'场景一院（电价 1.50）' if rs.get('courtyard', 1) == 1 else '场景二院（电价 2.00）' if rs.get('courtyard') == 2 else '场景三院·极值（电价 1.50）'}" + ("，" + "，".join(extra) if extra else ""))
        if sc.blackbox:
            out.append(f"- **对应黑盒用例**：{'、'.join(sc.blackbox)}")
        else:
            out.append("- **对应黑盒用例**：无（黑盒文档没有对应编号）")
        if sc.rules:
            out.append("- **想验证的规则**：")
            out += [f"  - {r}" for r in sc.rules]
        for n in sc.notes:
            out.append(f"- **注意**：{n}")
        out.append("\n**造数据步骤（时间线，回放顺序）**\n")
        out.append("| 日期 | 动作 |")
        out.append("|---|---|")
        uniq = []
        for when, phase, desc in sorted(sc.doc_steps, key=lambda x: (x[0], x[1])):
            row = f"| {when.isoformat()} | {desc} |"
            if row not in uniq:
                uniq.append(row)
        out += uniq
        bills = [e for e in sc.expects if e.kind == "bill"]
        if bills:
            out.append("\n**期望：账单**\n")
            out.append("| 合同 | 类型 | 账期 | 应缴日 | 计算 | 应收 | 已收 | 状态 | 备注 |")
            out.append("|---|---|---|---|---|---:|---:|---|---|")
            for e in bills:
                a = e.args
                tlabel = a["type"] + (f"/{a['line']}" if a["line"] else "") + (" (作废)" if a["voided"] else "")
                eff = f"（展示：{a['eff']}）" if a["eff"] and a["eff"] != a["status"] else ""
                extra = []
                if a["lines"]:
                    extra.append("行项目 " + " + ".join(f"{k} {_fmt(v)}" for k, v in a["lines"].items()))
                if a["meta"]:
                    extra.append("meta " + "，".join(f"{k}={v if v != REFUND_BILL else '退还单 id'}" for k, v in a["meta"].items()))
                if a["pays"]:
                    extra.append("流水 " + "、".join(f"{_fmt(x[0])} {x[2]}" + ("(多缴挪抵)" if "ovp" in x[3:] else "") for x in a["pays"]))
                note = "；".join(([e.note] if e.note else []) + extra)
                out.append(f"| {a['lease']} | {tlabel} | {a['period'] or '-'} | {iso(a['due_date']) if a['due_date'] else '-'} | {e.formula} | "
                           f"{_fmt(a['due'])} | {_fmt(a['recv'])} | {a['status']}{eff} | {note} |")
        counts = [e for e in sc.expects if e.kind == "count"]
        if counts:
            out.append("\n**期望：账单数量**\n")
            for e in counts:
                a = e.args
                out.append(f"- 合同 {a['lease']} 的 `{a['type']}` 账单{('（账期 ' + a['period'] + '）') if a['period'] else ''}：**{a['n']} 张**。{e.formula}")
        meters = [e for e in sc.expects if e.kind == "meter"]
        if meters:
            out.append("\n**期望：电表/水表读数**\n")
            out.append("| 账期 | 归属 | 本次读数 | 上次读数 | 用量 | 单价 | 金额 | 计算 |")
            out.append("|---|---|---:|---:|---:|---:|---:|---|")
            for e in meters:
                a = e.args
                out.append(f"| {a['period']} | {a['lease'] or '空置期'} | {_fmt(a['reading'])} | {_fmt(a['prev']) if a['prev'] is not None else '—'} | "
                           f"{_fmt(a['usage']) if a['usage'] is not None else '—'} | {_fmt(a['price'])} | {_fmt(a['amount']) if a['amount'] is not None else '—'} | {e.formula} |")
        waters = [e for e in sc.expects if e.kind == "water"]
        if waters:
            out.append("\n**期望：水费记录**\n")
            out.append("| 账期 | 合同 | 大人 | 小孩 | 大人单价 | 小孩单价 | 金额 | 计算 |")
            out.append("|---|---|---:|---:|---:|---:|---:|---|")
            for e in waters:
                a = e.args
                out.append(f"| {a['period']} | {a['lease']} | {a['adults'] if a['adults'] is not None else '—'} | {a['children'] if a['children'] is not None else '—'} | "
                           f"{_fmt(a['adult_price']) if a['adult_price'] is not None else '—'} | {_fmt(a['child_price']) if a['child_price'] is not None else '—'} | {_fmt(a['amount'])} | {e.formula} |")
        nones = [e for e in sc.expects if e.kind == "water_none"]
        for e in nones:
            out.append(f"\n- 合同 {e.args['lease']} 的 {e.args['period']} 水费记录：**不存在**。{e.formula}")
        cks = [e for e in sc.expects if e.kind == "checkout"]
        for e in cks:
            a = e.args
            out.append(f"\n**期望：退租结算响应（合同 {a['lease']}，操作日志 模块「合同」/动作「退租结算」里也有）**：" + "，".join(f"`{k}`={_fmt(v)}" for k, v in a["fields"].items()))
            if a["offsets"] is not None:
                out.append("\n- `offset_bills`（押金/多缴抵扣的全部账单，按抵扣顺序）：" + ("、".join(f"{t} {_fmt(v)}" for t, v in a["offsets"]) or "空"))
            if a["manual"] is not None:
                out.append("- `manual_offset_bills`（其中退租前手工开的单）：" + ("、".join(f"{t} {_fmt(v)}" for t, v in a["manual"]) or "空"))
            if e.formula:
                out.append(f"\n> {e.formula}")
        for e in sc.expects:
            if e.kind == "preview":
                out.append(f"\n**期望：退租预览**：{e.formula}（核对只在灌库的同一进程里做：脚本先调 `?dry_run=true` 再正式退租，两次结果逐项比较）")
        buckets = [e for e in sc.expects if e.kind == "bucket"]
        if buckets:
            out.append("\n**期望：收入报表分桶（这张单的收款计入 租金 / 水电 / 其他）**\n")
            out.append("| 合同 | 类型 | 账期 | 租金 | 水电 | 其他 | 说明 |")
            out.append("|---|---|---|---:|---:|---:|---|")
            for e in buckets:
                a = e.args
                k = f"（已知疑似缺陷 {e.known}）" if e.known else ""
                ret = f"；退回的多缴 {_fmt(a['returned'])} 从租金桶冲回" if a["returned"] else ""
                out.append(f"| {a['lease']} | {a['type']} | {a['period'] or '-'} | {_fmt(a['want'][0])} | {_fmt(a['want'][1])} | {_fmt(a['want'][2])} | {e.formula}{ret}{k} |")
        pats = [e for e in sc.expects if e.kind == "paid_at"]
        for e in pats:
            a = e.args
            out.append(f"\n- 合同 {a['lease']} 的 {a['type']} {a['period']} 收款流水 `paid_at`：" + "、".join(f"`{t}`" for t in a["times"]) + f"。{e.formula}")
        leases = [e for e in sc.expects if e.kind == "lease"]
        if leases:
            out.append("\n**期望：合同详情 `GET /leases/{id}`**\n")
            for e in leases:
                a = e.args
                out.append(f"- 合同 {a['lease']}：" + "，".join(f"`{k}`={_fmt(v) if isinstance(v, Decimal) else v}" for k, v in a["fields"].items()) + (f"。{e.formula}" if e.formula else ""))
        for e in sc.expects:
            if e.kind == "room":
                out.append(f"- 房态：`{e.args['status']}`")
            elif e.kind == "room_price":
                out.append(f"- 房间电价（调价后）：`{_fmt(e.args['electric_price'])}`")
            elif e.kind == "backfill":
                out.append(f"- 补开电费押金预览：{e.formula}")
        out.append("")
    out += blackbox_doc()
    Path(path).write_text("\n".join(out), encoding="utf-8")
    print(f"已写入 {path}（{len(SCENARIOS)} 个场景）")


# ======================================================================================
# 入口
# ======================================================================================
def pick_today(arg: str | None) -> date:
    if arg:
        d = date.fromisoformat(arg)
        if d.day < 28:
            raise SeedError(f"--today 必须是当月 28 日及以后（实际 {d}）：场景里的月中退租/收款日不能晚于 today")
        return d
    d = datetime.now().date()
    if d.day >= 28:
        return d
    prev_last = d.replace(day=1) - timedelta(days=1)  # 上月最后一天
    chosen = prev_last.replace(day=min(29, prev_last.day))
    print(f"系统日期 {d} 不满足「当月 28 日及以后」，自动取 {chosen} 作为场景的 today（可用 --today 覆盖）")
    return chosen


def main() -> int:
    ap = argparse.ArgumentParser(description="金额场景数据脚本（见模块 docstring）")
    ap.add_argument("--today", help="业务今天 YYYY-MM-DD（须当月 28 日及以后）；文档数字按 2026-09-29")
    ap.add_argument("--reset", action="store_true", help="先清空所有业务表再灌（需同时给 --confirm-database）")
    ap.add_argument("--confirm-database", help="必须等于当前连接的库名，--reset 才放行")
    ap.add_argument("--verify", action="store_true", help="不写库，只把库里的账与手算期望对一遍")
    ap.add_argument("--list", action="store_true", help="不写库，打印场景与合同 id 清单")
    ap.add_argument("--emit-doc", metavar="PATH", help="把场景/时间线/期望金额写成 Markdown（默认不碰库）")
    ap.add_argument("--with-ids", action="store_true", help="配合 --emit-doc：从已灌的库里读出房间/合同 id 写进文档")
    args = ap.parse_args()

    Cal.today = pick_today(args.today)
    build_scenarios()

    if args.emit_doc:
        emit_doc(args.emit_doc, with_ids=args.with_ids)
        return 0

    db_name = check_database_target(args)

    try:
        if args.list or args.verify:
            ctx = make_ctx()
            if args.list:
                print_list()
                return 0
            return 1 if verify(ctx) else 0

        if args.reset:
            reset_database(args.confirm_database)
        elif database_has_data():
            raise SeedError(f"库 `{db_name}` 已有院落数据，拒绝叠加。要重灌请加 --reset --confirm-database {db_name}")
        else:
            init_db()
        create_staff()
        ctx = make_ctx()  # reset 之后管理员 id 可能变了，所以在这里才建
        setup_master_data(ctx)
        run_timeline(ctx)
        if Cal.today == EXPECT_TODAY:
            fails = verify(ctx)
        else:
            fails = 0
            print(f"today={Cal.today} 不是文档推演用的 {EXPECT_TODAY}：造出了同形态数据，但手算期望的数字不适用，已跳过自动核对")
        print_scenario_table()
        return 1 if fails else 0
    finally:
        app.dependency_overrides.pop(get_current_user, None)
        clock_module.reset()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SeedError as exc:
        print(f"拒绝/失败：{exc}", file=sys.stderr)
        sys.exit(2)
