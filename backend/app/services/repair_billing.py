"""报修工单的维修费账单：什么时候开单、什么时候作废、改费用怎么改账单。

所有者：工单与它的维修费账单之间的联动规则只在这里（ADR-0008）。路由 api/v1/repairs.py
只负责把请求翻译成工单字段，然后调 sync_bill。

角色例外（显式写在这里，不是漏网）：账单页的作废只给管理员，但工单改成「房东承担」或
「已取消」时，房管员会触发作废这张工单自己开出的维修费单。只限未收款的单，作废本身走
bill_service.void_bill，护栏与账单页同一份。
"""
from sqlalchemy.orm import Session

from ..core.errors import AMOUNT_INVALID, LEASE_NOT_FOUND, REPAIR_BILL_HAS_PAYMENTS, REPAIR_NO_ACTIVE_LEASE, AppError
from ..domain.charges import Charges, q2
from ..models.models import Bill, Lease, RepairOrder
from ..utils.timez import today
from .audit import log_op
from .bill_service import create_bill, void_bill
from .payment_service import lock_bill


def billing_state(order: RepairOrder) -> tuple:
    """决定要不要出单的三个字段；编辑前后各取一次，比较是否动了计费。"""
    return order.status, order.cost_bearer, q2(order.cost or 0)


def _should_charge(order: RepairOrder) -> bool:
    return order.status != "cancelled" and order.cost_bearer == "tenant" and (order.cost or 0) > 0


def _reconcile(db: Session, order: RepairOrder, operator_id: int, ip: str | None) -> None:
    """工单已挂了租客账单时，让账单跟随工单的「承担方 / 费用 / 取消」。

    以前只在首次「完成 + 租客承担」时生成账单，之后改成房东承担、改费用、取消工单，
    账单都纹丝不动：房东成本记了 300，租客 100 元的账单仍待收。

    - 不再该向租客收费（改为房东承担 / 费用改为 0 / 取消工单）→ 作废账单
    - 费用变了 → 经 Charges 改账单的维修费行项目（amount_due 唯一写入口，ADR-0002）
    - 账单已有收款 → 拒绝，提示先退款：已收的钱不能被一张工单的编辑悄悄改掉
    """
    if not order.bill_id:
        return
    # 与收款同一把账单行锁，避免「刚判定未收款 → 并发收款 → 这里作废」
    bill = lock_bill(db, order.bill_id)
    if bill.status == "voided":
        return
    should_charge = _should_charge(order)
    charges = Charges.of(bill)
    cost = q2(order.cost or 0)
    if should_charge and charges.get("compensation") == cost:
        return
    if bill.amount_received > 0:
        raise AppError(
            400,
            f"该工单的维修费账单 {bill.bill_no} 已收款 {q2(bill.amount_received)} 元，"
            "不能改承担方、费用或取消工单。系统里没有收入类账单的退款入口，需要退款请联系管理员线下处理",
            REPAIR_BILL_HAS_PAYMENTS,
        )
    if not should_charge:
        reason = "工单已取消" if order.status == "cancelled" else "维修费改为房东承担"
        void_bill(db, bill.id, operator_id=operator_id, ip=ip, reason=f"{reason}（工单 {order.order_no}）")
        return
    before = float(bill.amount_due)
    charges.set("compensation", cost)
    if charges.total() <= 0:
        # 账单上另有手工减免行，改费用后应收不为正：不替用户决定怎么处理减免
        raise AppError(400, f"维修费账单 {bill.bill_no} 有手工减免，改费用后应收不为正，请先在账单中调整", AMOUNT_INVALID)
    charges.apply_to(bill)
    log_op(db, operator_id, "账单", "修改", {"bill_no": bill.bill_no, "before": {"amount_due": before},
                                              "after": {"amount_due": float(bill.amount_due)},
                                              "reason": f"工单 {order.order_no} 维修费变更"}, ip=ip)


def sync_bill(db: Session, order: RepairOrder, *, before: tuple, operator_id: int, ip: str | None) -> None:
    """工单编辑落地后调用：先让已挂账单跟随，再按需开新单。before 是编辑前的 billing_state。"""
    _reconcile(db, order, operator_id, ip)

    # 完成且约定由租客承担时，自动挂一张维修费账单（幂等：已有有效账单就不重复）。
    # 关联账单已作废（改过房东承担 / 被手工作废）时，只有这次编辑真的动了
    # 状态、承担方或费用才重新出单——否则改个处理结果文字都会冒出一张新账单
    linked = db.get(Bill, order.bill_id) if order.bill_id else None
    needs_bill = linked is None or (linked.status == "voided" and before != billing_state(order))
    if order.status != "done" or not _should_charge(order) or not needs_bill:
        return
    if not order.lease_id:
        raise AppError(400, "该房间报修时没有在租合同，无法向租客收费", REPAIR_NO_ACTIVE_LEASE)
    lease = db.get(Lease, order.lease_id)
    if lease is None:
        raise AppError(400, "关联合同不存在，无法向租客收费", LEASE_NOT_FOUND)
    bill = create_bill(
        db,
        lease,
        "compensation",
        today().strftime("%Y-%m"),
        Charges.single("compensation", order.cost),
        today(),
        remark=f"维修费用（工单 {order.order_no}：{order.title}）",
    )
    order.bill_id = bill.id
