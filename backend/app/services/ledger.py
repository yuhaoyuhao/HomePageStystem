"""流水业务类型：系统流水在写入时就带 `flow_kind`，查询只认这一列。

普通收退款的 `flow_kind` 为空；押金抵扣、多缴挪抵、多缴扣款、结算占用释放、普通退款
各有自己的类型。幂等键前缀只负责防重和防撞（`domain/ledger_keys`），不决定分类：
写流水的代码手里拿的是类型，要拼幂等键时用 `key_prefix(类型)` 取前缀，方向只有这一个。
（多缴挪抵与多缴转结共用一个前缀，所以反过来由前缀推类型是推不出来的。）
哪些类型不算新收入归 `income.TRANSFER_FLOWS`。
"""
from ..domain import ledger_keys

DEPOSIT = "deposit_offset"
OVERPAID = "overpaid_offset"
CARRY = "overpaid_carry"
DEDUCTION = "overpaid_deduction"
RELEASE = "settlement_release"
ORDINARY_REFUND = "ordinary_refund"

_KEY_PREFIXES = {
    DEPOSIT: ledger_keys.DEPOSIT_OFFSET_PREFIX,
    OVERPAID: ledger_keys.OVERPAID_OFFSET_PREFIX,
    CARRY: ledger_keys.OVERPAID_OFFSET_PREFIX,
    DEDUCTION: ledger_keys.OVERPAID_DEDUCT_PREFIX,
}


def key_prefix(kind: str) -> str:
    """这种系统流水的幂等键前缀。只有抵扣类流水有（`_KEY_PREFIXES`），其余类型不走保留前缀。"""
    return _KEY_PREFIXES[kind]
