"""枚举清单：前端从这里取，不再自己维护第二份中文表。

改造前同一个枚举的中文标签在后端 3-5 处、前端 1-2 处各写一遍，加一个值最少要改
4 个文件 6 处，漏改任何一处都静默失败（正则不报错、字典查不到就显示原始 code）。
"""
from fastapi import APIRouter, Depends

from ...core.deps import get_current_user
from ...domain import bill_kind, charges, enums
from ...core.response import ok

router = APIRouter(prefix="/meta", tags=["元数据"])


@router.get("/enums")
def list_enums(user=Depends(get_current_user)):
    return ok(
        {
            "bill_kind": bill_kind.meta(),
            "bill_status": enums.BILL_STATUS,
            "room_status": enums.ROOM_STATUS,
            "lease_status": enums.LEASE_STATUS,
            # 「合同生效中」的状态集合：签约页据此标出不能再签的老租客（规则在 lease_creation）
            "live_lease_statuses": list(enums.LIVE_LEASE_STATUSES),
            "pay_method": enums.PAY_METHOD,
            # 收款/退款下拉只放这些：「押金抵扣」是退租结算内部流水，不能手工选
            "manual_pay_methods": enums.MANUAL_PAY_METHODS,
            "pay_cycle": enums.PAY_CYCLE,
            "repair_category": enums.REPAIR_CATEGORY,
            "repair_status": enums.REPAIR_STATUS,
            "repair_bearer": enums.REPAIR_BEARER,
            "gender": {**{str(k): v for k, v in enums.GENDER.items()}, "unknown": enums.GENDER_UNKNOWN_LABEL},
            # 前端用它决定「添加杂费」下拉里放哪些选项
            "manual_bill_kinds": bill_kind.MANUAL_CODES,
            # 费用行项目标签（含 electric_deposit: 电费押金，ADR-0010）。账单的 charge_lines
            # 已逐行带 label，这份全表给前端在没有账单时（如说明文字、筛选）用
            "charge_labels": charges.LABELS,
        }
    )
