"""流水业务类型：系统流水在写入时就带 `flow_kind`，查询只认这一列。

普通收退款的 `flow_kind` 为空；押金抵扣、多缴挪抵、多缴扣款、结算占用释放、普通退款
各有自己的类型。幂等键前缀只负责防重和防撞（`domain/ledger_keys`），不决定分类。
哪些类型不算新收入归 `income.TRANSFER_FLOWS`。
"""
from ..domain import ledger_keys

DEPOSIT = "deposit_offset"
OVERPAID = "overpaid_offset"
CARRY = "overpaid_carry"
DEDUCTION = "overpaid_deduction"
RELEASE = "settlement_release"
ORDINARY_REFUND = "ordinary_refund"

_PREFIXES = {
    DEPOSIT: ledger_keys.DEPOSIT_OFFSET_PREFIX,
    OVERPAID: ledger_keys.OVERPAID_OFFSET_PREFIX,
    CARRY: ledger_keys.OVERPAID_OFFSET_PREFIX,
    DEDUCTION: ledger_keys.OVERPAID_DEDUCT_PREFIX,
}


def kind_for_prefix(prefix: str) -> str:
    """写系统流水时，由幂等键前缀选流水类型（挪抵转结 CARRY 由调用方直接指定）。"""
    return next(kind for kind, value in _PREFIXES.items() if value == prefix)
