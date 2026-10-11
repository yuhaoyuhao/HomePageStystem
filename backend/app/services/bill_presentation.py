"""账单对外展示字段的唯一组装入口。

账单金额构成归 ``domain.charges``，账单类型的标签和收付方向归
``domain.bill_kind``。路由只负责取数和权限，不再各自复制这些口径。
"""

from datetime import date

from ..domain import bill_kind, enums, overdue
from ..domain.charges import AMOUNT_KEYS, LABELS, Charges, q2
from ..utils.timez import today


def charge_lines(bill) -> list[dict]:
    """返回账单完整的费用行项目，金额保留正负号。

    新账单从 ``detail`` 读取所有 ``Charges`` 行，包括负数 discount。历史数据或
    手工账单可能没有可识别的明细，这时按账单类型输出一条兜底行，确保展示金额仍
    等于 ``amount_due``，且不把 ``utility`` / ``network`` 错标成 ``other``。
    """

    detail = bill.detail if isinstance(bill.detail, dict) else None
    charges = Charges.of(bill)
    items = charges.items()
    has_amount_detail = bool(detail and any(code in detail for code in AMOUNT_KEYS))
    if has_amount_detail and items:
        return [
            {
                "code": code,
                "label": LABELS.get(code, code),
                "amount": float(q2(items[code])),
            }
            for code in AMOUNT_KEYS
            if code in items
        ]

    # Charges.of() 的历史兜底会把不属于费用行项目的账单类型归到 other，
    # 展示层需要保留原账单类型，方便前端解释「水电杂费/网费」等手工单。
    return [{
        "code": bill.type,
        "label": bill_kind.label_of(bill),
        "amount": float(q2(bill.amount_due)),
    }]


def serialize_bill(bill, limit: date | None = None) -> dict:
    """组装账单列表、详情、合同详情和房间详情共用的展示字段。"""

    limit = limit or today()
    room = bill.room
    courtyard = room.courtyard if room else None
    lease = bill.lease
    tenant = lease.tenant if lease else None
    kind = bill_kind.of(bill.type)
    return {
        "id": bill.id,
        "bill_no": bill.bill_no,
        "lease_id": bill.lease_id,
        "room_id": bill.room_id,
        "type": bill.type,
        "type_label": bill_kind.label_of(bill),
        "detail": bill.detail if isinstance(bill.detail, dict) else None,
        "charge_lines": charge_lines(bill),
        "direction": kind.direction,
        "is_refund": bill_kind.is_refund(bill.type),
        "counts_as_income": kind.counts_as_income,
        "period": bill.period,
        "amount_due": float(bill.amount_due),
        "amount_received": float(bill.amount_received),
        "due_date": str(bill.due_date),
        "paid_at": str(bill.paid_at) if bill.paid_at else None,
        "status": bill.status,
        "status_label": status_label(bill),
        "effective_status": effective_status(bill, limit),
        "effective_status_label": status_label(bill, effective_status(bill, limit)),
        "remark": bill.remark,
        "created_at": str(bill.created_at or ""),
        "room_no": room.room_no if room else None,
        "courtyard_id": room.courtyard_id if room else None,
        "courtyard_name": courtyard.name if courtyard else None,
        "tenant_id": lease.tenant_id if lease else None,
        "tenant_name": tenant.name if tenant else None,
        "tenant_phone": tenant.phone if tenant else None,
        "lease_no": lease.lease_no if lease else None,
    }


def effective_status(bill, limit: date, lease=None) -> str:
    """按当前逾期分界日计算展示状态。

    与逾期 Tab / 计数 / 工作台（SQL 侧 `overdue_filter`）同一个谓词：已退租合同退租账期
    之后保留的预收单不显示「逾期」。lease 不传就用 `bill.lease`（列表查询已 joinedload）。
    """

    return "overdue" if overdue.is_overdue(bill, limit, lease) else bill.status


def status_label(bill, status: str | None = None) -> str:
    labels = enums.REFUND_STATUS if bill_kind.is_refund(bill.type) else enums.BILL_STATUS
    return enums.label(labels, status or bill.status)
