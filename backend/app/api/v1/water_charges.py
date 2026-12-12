"""水费（按人计，ADR-0010）：录入、修改、删除、查询。

规则（金额算法、占用期、锁定、写后同步承载账单）全在 services/water_fee.py，
这里只做鉴权、参数、事务边界与留痕。
"""
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy.orm import Session

from ...core.database import get_db
from ...core.deps import get_current_user
from ...core.errors import AppError, LEASE_NOT_FOUND, WATER_CHARGE_BATCH_DUPLICATE, WATER_CHARGE_NOT_FOUND
from ...core.response import ok
from ...models.models import Lease, WaterCharge
from ...schemas.schemas import PERIOD_PATTERN, WaterChargeBatchIn, WaterChargeIn
from ...services import locks, utility_billing, water_fee
from ...services.audit import client_ip, log_op
from ...services.lease_lifecycle import run_lease_write

router = APIRouter(prefix="/water-charges", tags=["水费"])
WATER_LIST_LIMIT = 1000


@router.get("")
def list_water_charges(
    response: Response,
    period: str | None = Query(default=None, pattern=PERIOD_PATTERN),
    lease_id: int | None = None,
    room_id: int | None = None,
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    query = db.query(WaterCharge)
    if period:
        query = query.filter(WaterCharge.billing_month == period)
    if lease_id:
        query = query.filter(WaterCharge.lease_id == lease_id)
    if room_id:
        query = query.filter(WaterCharge.room_id == room_id)
    # 最多返回 WATER_LIST_LIMIT 条，真实总数放进 X-Total-Count：以前截断了也没有任何信号（B-22）。
    # 调用方都按合同或账期查，远到不了上限；响应体保持列表，退租弹窗与功能测试不受影响
    total = query.order_by(None).count()
    rows = query.order_by(WaterCharge.billing_month.desc(), WaterCharge.id.desc()).limit(WATER_LIST_LIMIT).all()
    response.headers["X-Total-Count"] = str(total)
    locked = utility_billing.locked_keys(db, [r.lease_id for r in rows], [r.billing_month for r in rows])
    return ok([water_fee.serialize(r, (r.lease_id, r.billing_month) in locked) for r in rows])


@router.post("/batch")
def batch_save(body: WaterChargeBatchIn, request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    return run_lease_write(db, lambda: _batch_save(body, request, db, user))


def _batch_save(body: WaterChargeBatchIn, request: Request, db: Session, user):
    """批量录水费：每条人数与金额二选一；同合同同账期已有则更新（幂等）。

    涉及更新或账单联动时每条一个 savepoint：某条在写完记录之后才被拒（承载单应收低于已收等），回滚的只是这一条。
    """
    inserted = utility_billing.insert_new_water(db, body.period, body.items, user.id)
    saved, errors, seen = [], [], set()
    for item in body.items:
        if item.lease_id in seen:
            errors.append({"lease_id": item.lease_id, "message": "同一合同在本批中重复，已忽略后一条", "code": WATER_CHARGE_BATCH_DUPLICATE})
            continue
        seen.add(item.lease_id)
        if item.lease_id in inserted:
            saved.append(inserted[item.lease_id])
            continue
        lease = db.get(Lease, item.lease_id)
        if lease is None:
            errors.append({"lease_id": item.lease_id, "message": "合同不存在", "code": LEASE_NOT_FOUND})
            continue
        # 整批在合同写锁里（run_lease_write），每条各自按 房间 → 合同 → 账单 取锁
        locks.new_round(db)
        try:
            with db.begin_nested():
                record = utility_billing.save_water(
                    db, lease, body.period, adults=item.adults, children=item.children,
                    amount=item.amount, operator_id=user.id,
                )
            saved.append(record)
        except HTTPException as e:
            errors.append({"lease_id": item.lease_id, "message": e.detail, "code": getattr(e, "error", None)})
    log_op(db, user.id, "水费", "批量录入", {"period": body.period, "saved": len(saved), "errors": len(errors)}, ip=client_ip(request))
    # 提交后 ORM 对象会过期，提交前序列化，避免逐条重查。已锁定的记录不会保存成功。
    result = [water_fee.serialize(r, False) for r in saved]
    db.commit()
    return ok({"saved": result, "errors": errors})


def _get(db: Session, charge_id: int) -> WaterCharge:
    record = db.get(WaterCharge, charge_id)
    if record is None:
        raise AppError(404, "水费记录不存在", WATER_CHARGE_NOT_FOUND)
    return record


@router.put("/{charge_id}")
def update_water_charge(charge_id: int, body: WaterChargeIn, request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    return run_lease_write(db, lambda: _update_water_charge(charge_id, body, request, db, user))


def _update_water_charge(charge_id: int, body: WaterChargeIn, request: Request, db: Session, user):
    record = _get(db, charge_id)
    lease = db.get(Lease, record.lease_id)
    old = water_fee.serialize(record, False)
    try:
        record = utility_billing.save_water(
            db, lease, record.billing_month, adults=body.adults, children=body.children,
            amount=body.amount, operator_id=user.id,
        )
    except AppError:
        db.rollback()
        raise
    log_op(
        db, user.id, "水费", "修改",
        {"id": record.id, "lease_no": lease.lease_no, "period": record.billing_month,
         "old_amount": old["amount"], "new_amount": float(record.amount)},
        ip=client_ip(request),
    )
    db.commit()
    db.refresh(record)
    return ok(water_fee.serialize(record, utility_billing.is_locked(db, record.lease_id, record.billing_month)))


@router.delete("/{charge_id}")
def delete_water_charge(charge_id: int, request: Request, db: Session = Depends(get_db), user=Depends(get_current_user)):
    return run_lease_write(db, lambda: _delete_water_charge(charge_id, request, db, user))


def _delete_water_charge(charge_id: int, request: Request, db: Session, user):
    # 房管员也能删（产品决定，B-18）：删水费效果等同把金额改成 0，房管员本来就能改；
    # 已结清的承载单照样锁定（utility_billing.delete_water），删除写操作日志
    record = _get(db, charge_id)
    info = {"id": record.id, "lease_id": record.lease_id, "period": record.billing_month, "amount": float(record.amount)}
    try:
        utility_billing.delete_water(db, record)
    except AppError:
        db.rollback()
        raise
    log_op(db, user.id, "水费", "删除", info, ip=client_ip(request))
    db.commit()
    return ok()
