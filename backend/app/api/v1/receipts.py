"""电子收据路由：鉴权、参数、commit 与排版。

收据生命周期（签发 / 撤销 / 重签 / 公开读取 / 快照）的规则只在
`services/receipt_service.py`。收据页走 /receipt/{code}(前端路由)，
数据走 /api/v1/public/receipts/{code}。
"""
from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ...core.database import get_db
from ...core.deps import get_current_user, require_admin
from ...core.response import ok
from ...services import receipt_service
from ...services.audit import client_ip

router = APIRouter(tags=["收据"])


class ReceiptCreateIn(BaseModel):
    payment_id: int | None = None


class ReceiptRevokeIn(BaseModel):
    reason: str | None = None


class ReceiptReissueIn(BaseModel):
    code: str | None = None
    payment_id: int | None = None
    reason: str | None = None


@router.post("/bills/{bill_id}/receipt")
def create_receipt(bill_id: int, request: Request, body: ReceiptCreateIn | None = None, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """为账单(可指定某笔收款)生成/获取分享短码;重复请求返回同一短码。"""
    receipt = receipt_service.issue(
        db, bill_id, body.payment_id if body else None,
        operator_id=user.id, ip=client_ip(request),
    )
    db.commit()
    return ok({"code": receipt.code})


@router.post("/receipts/{code}/revoke")
def revoke_receipt(
    code: str,
    body: ReceiptRevokeIn | None = None,
    request: Request = None,
    db: Session = Depends(get_db),
    user=Depends(require_admin),
):
    """管理员撤销收据分享码；已撤销重复请求幂等返回。"""
    receipt = receipt_service.revoke(
        db, code, body.reason if body else None,
        operator_id=user.id, ip=client_ip(request),
    )
    db.commit()
    return ok({"code": receipt.code, "revoked": True, "replacement_id": receipt.replacement_id})


@router.post("/bills/{bill_id}/receipt/reissue")
def reissue_receipt(
    bill_id: int,
    body: ReceiptReissueIn | None = None,
    request: Request = None,
    db: Session = Depends(get_db),
    user=Depends(require_admin),
):
    """管理员撤销当前整单收据并签发新码。"""
    body = body or ReceiptReissueIn()
    old, replacement = receipt_service.reissue(
        db, bill_id, code=body.code, payment_id=body.payment_id, reason=body.reason,
        operator_id=user.id, ip=client_ip(request),
    )
    db.commit()
    return ok({"old_code": old.code, "code": replacement.code, "revoked": True})


@router.post("/receipts/{code}/reissue")
def reissue_receipt_by_code(
    code: str,
    body: ReceiptReissueIn | None = None,
    request: Request = None,
    db: Session = Depends(get_db),
    user=Depends(require_admin),
):
    """用旧收据码重签；重复调用返回同一替代码，不重新生成链接。"""
    old, replacement = receipt_service.reissue_by_code(
        db, code,
        payment_id=body.payment_id if body else None,
        reason=body.reason if body else None,
        operator_id=user.id, ip=client_ip(request),
    )
    db.commit()
    return ok({"old_code": old.code, "code": replacement.code, "revoked": True})


@router.get("/bills/{bill_id}/receipts")
def list_receipts(
    bill_id: int,
    payment_id: int | None = Query(default=None),
    db: Session = Depends(get_db),
    user=Depends(get_current_user),
):
    """认证查询收据状态，不签发、不刷新、不产生公开链接副作用。

    `stale`：整单收据签发后账单金额又变了（口径在 receipt_service.is_stale），
    管理员端据此自动重签，房管员端提示找管理员——别把一张写着「部分收讫」的旧凭证再发一遍。
    """
    return ok([
        {
            "id": receipt.id,
            "code": receipt.code,
            "payment_id": receipt.payment_id,
            "active": receipt.revoked_at is None,
            "revoked_at": str(receipt.revoked_at) if receipt.revoked_at else None,
            "replacement_id": receipt.replacement_id,
            "snapshot_status": receipt.snapshot.get("snapshot_status"),
            "stale": stale,
        }
        for receipt, stale in receipt_service.list_for_bill(db, bill_id, payment_id)
    ])


@router.get("/public/receipts/{code}")
def public_receipt(code: str, response: Response, db: Session = Depends(get_db)):
    """免登录只读收据数据(已脱敏:不含电话/证件号)。"""
    response.headers["Cache-Control"] = "no-store"
    return ok(receipt_service.public_snapshot(db, code))
