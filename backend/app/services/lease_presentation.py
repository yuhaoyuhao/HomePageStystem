"""合同对外展示字段的唯一组装入口。

合同列表、详情和合同写入接口返回同一份展示契约。路由只负责筛选、
权限和事务边界，不在每个入口重新编排合同读模型或复制展示口径。
金额、押金、房态和接续规则仍分别归它们的领域服务所有，这里负责把
这些服务的结果预取并转换成 API 需要的字典。
"""

from datetime import date
from decimal import Decimal

from sqlalchemy.orm import Session

from ..domain import enums, occupancy, periods
from ..domain.charges import q2
from ..models.models import Lease
from . import deposit_settlement, succession
from .bill_service import lease_unpaid_totals
from .overdue import lease_overdue_totals
from .utility_billing import unit_price


def lease_summary(lease: Lease) -> dict:
    """返回合同摘要的四个基础字段。

    这是非空入口。调用方若拿到可选合同，必须先明确处理 ``None``，
    避免把「没有接续合同」和一个缺字段的摘要混在一起。
    """

    return {
        "id": lease.id,
        "lease_no": lease.lease_no,
        "start_date": str(lease.start_date),
        "end_date": str(lease.end_date),
    }


def room_current_lease(lease: Lease) -> dict:
    """房间读模型里的当前合同摘要。

    这个键集是房间卡片和房间详情的稳定契约，保留房间页需要的租客与金额字段，
    不把合同列表的完整字段泄漏到房源读模型。
    """

    tenant = lease.tenant
    return {
        **lease_summary(lease),
        "tenant_id": lease.tenant_id,
        "tenant_name": tenant.name if tenant else None,
        "tenant_phone": tenant.phone if tenant else None,
        "rent_price": float(lease.rent_price),
        "deposit": float(lease.deposit),
        "status": lease.status,
        "expired": lease.status == "expired",
    }


def tenant_current_lease(lease: Lease) -> dict:
    """租客读模型里的当前合同摘要。

    租客档案只需要定位房间与合同期限，保持与房间读模型不同的精确键集。
    """

    room = lease.room
    return {
        **lease_summary(lease),
        "room_no": room.room_no if room else None,
        "courtyard_name": room.courtyard.name if room and room.courtyard else None,
        "status": lease.status,
    }


def serialize_lease(
    lease: Lease,
    unpaid: float | None = None,
    deposits: dict | None = None,
    *,
    overdue: float | None = None,
    successor: Lease | None = None,
) -> dict:
    """组装合同列表、详情和合同写入响应共用的展示字段。

    ``deposits`` 是 ``deposit_settlement`` 的分栏实收（含接续继承）。
    ``overdue`` 由逾期服务计算，``successor`` 由接续服务查询，展示层不
    重新推导这些业务规则。
    """

    room = lease.room
    house_paid = electric_paid = None
    if deposits is not None:
        house_paid = float(deposits[deposit_settlement.HOUSE_LINE])
        electric_paid = float(deposits[deposit_settlement.ELECTRIC_LINE])
    courtyard = room.courtyard if room else None
    tenant = lease.tenant
    successor_summary = lease_summary(successor) if successor is not None else None
    return {
        **lease_summary(lease),
        "room_id": lease.room_id,
        "tenant_id": lease.tenant_id,
        "room_no": room.room_no if room else None,
        "courtyard_id": room.courtyard_id if room else None,
        "courtyard_name": courtyard.name if courtyard else None,
        "tenant_name": tenant.name if tenant else None,
        "tenant_phone": tenant.phone if tenant else None,
        "rent_price": float(lease.rent_price),
        "water_price": float(unit_price(room, "water")) if room else None,
        "electric_price": float(unit_price(room, "electric")) if room else None,
        "deposit": float(lease.deposit),
        "deposit_paid": house_paid,
        # null = 功能上线前的老合同、尚未约定电费押金（补开候选）
        "electric_deposit": float(lease.electric_deposit) if lease.electric_deposit is not None else None,
        "electric_deposit_paid": electric_paid,
        "deposit_total_paid": (
            float(q2(Decimal(str(house_paid)) + Decimal(str(electric_paid)))) if deposits is not None else None
        ),
        "adults": lease.adults,
        "children": lease.children,
        # D1：合同一律月付，表里不存付款周期（迁移 0020），这里只按规则展示
        "payment_cycle": periods.SIGNABLE_CYCLES[0],
        "payment_cycle_label": enums.PAY_CYCLE[periods.SIGNABLE_CYCLES[0]],
        "payment_day": lease.payment_day,
        "status": lease.status,
        "sign_date": str(lease.sign_date or ""),
        "checkout_date": str(lease.checkout_date or ""),
        "contract_files": lease.contract_files or [],
        "remark": lease.remark,
        "created_at": str(lease.created_at or ""),
        "unpaid_amount": unpaid,
        "overdue_amount": overdue,
        "successor": successor_summary,
        "end_reason": (reason := succession.end_reason(lease, successor)),
        "end_reason_label": enums.LEASE_END_REASON.get(reason) if reason else None,
        # 页面放出哪些操作入口（can_renew / can_checkout / can_cancel），口径归 domain/occupancy
        **occupancy.lease_actions(lease.status, has_successor=successor is not None),
    }


def enrich_leases(db: Session, leases: list[Lease], overdue_cutoff: date) -> list[dict]:
    """批量预取合同读模型所需数据，并序列化成完整合同展示项。

    单合同详情也走这个入口，传入长度为 1 的列表。批量和单条因此共用同一组
    欠缴、逾期、接续和押金口径，同时保留批量聚合和押金索引的查询优化。空列表
    直接返回空结果，不建立无意义的押金索引。
    """

    if not leases:
        return []
    lease_ids = [lease.id for lease in leases]
    unpaid = lease_unpaid_totals(db, lease_ids)
    overdue = lease_overdue_totals(db, lease_ids, overdue_cutoff)
    successors = succession.successors_of(db, leases)
    deposits = deposit_settlement.index(db, leases)
    return [
        serialize_lease(
            lease,
            float(unpaid.get(lease.id, 0)),
            deposits.breakdown(lease),
            overdue=float(overdue.get(lease.id, 0)),
            successor=successors.get(lease.id),
        )
        for lease in leases
    ]
