"""枚举清单：前端从这里取，不再自己维护第二份中文表。

改造前同一个枚举的中文标签在后端 3-5 处、前端 1-2 处各写一遍，加一个值最少要改
4 个文件 6 处，漏改任何一处都静默失败（正则不报错、字典查不到就显示原始 code）。
"""
from fastapi import APIRouter, Depends

from ...core.deps import get_current_user
from ...domain import bill_kind, enums
from ...services.common import ok

router = APIRouter(prefix="/meta", tags=["元数据"])


@router.get("/enums")
def list_enums(user=Depends(get_current_user)):
    return ok(
        {
            "bill_kind": bill_kind.meta(),
            "bill_status": enums.BILL_STATUS,
            "room_status": enums.ROOM_STATUS,
            "lease_status": enums.LEASE_STATUS,
            "pay_method": enums.PAY_METHOD,
            "pay_cycle": enums.PAY_CYCLE,
            "repair_category": enums.REPAIR_CATEGORY,
            "repair_status": enums.REPAIR_STATUS,
            "repair_bearer": enums.REPAIR_BEARER,
            # 前端用它决定「添加杂费」下拉里放哪些选项
            "manual_bill_kinds": bill_kind.MANUAL_CODES,
        }
    )
