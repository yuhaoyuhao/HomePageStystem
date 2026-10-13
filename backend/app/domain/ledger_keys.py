"""收付流水的系统幂等键：前缀、拼法、解析。纯规则，不查库。

退租结算与退租后追加扣款会以系统身份记流水（押金抵扣、多缴挪抵、多缴扣款），用幂等键前缀
区分来源。押金台账、收入口径、撤销逻辑都靠前缀认出这些流水；客户端收款 / 退款不得使用
这些前缀（U-22），否则会被当成「已幂等执行」静默跳过，或被台账认成押金抵扣。

以前前缀定义在 `deposit_settlement`，而 `payment_service` 要用它校验客户端的键，
`deposit_settlement` 又要调 `payment_service.register_payment` 记流水——两个资金 module
因为一个常量互相 import。前缀是纯数据，放在 domain 层，两边都只依赖这里。
"""

# 键 = 前缀:合同id:账单id，确定且唯一：同一份合同同一张单同一来源只会有一笔，
# 重复结算（理论上已被合同行锁挡住）撞唯一约束而不是重复入账。
DEPOSIT_OFFSET_PREFIX = "dep-offset"
OVERPAID_OFFSET_PREFIX = "ovp-offset"
# 退租后追加扣款（D4）动用的多缴：决定 C（G3）起它在改单当天计「其他」收入，所以与「退租时
# 多缴挪去抵欠」（ovp-offset，已计过收入、不重复计）分开前缀。功能上线前的扣款单上仍是 ovp-offset
OVERPAID_DEDUCT_PREFIX = "ovp-deduct"
# 系统保留的幂等键前缀：客户端收款/退款不得使用（U-22，校验在 payment_service）。
RESERVED_KEY_PREFIXES: tuple[str, ...] = (DEPOSIT_OFFSET_PREFIX, OVERPAID_OFFSET_PREFIX, OVERPAID_DEDUCT_PREFIX)


def offset_key(prefix: str, lease_id: int, bill_id: int) -> str:
    return f"{prefix}:{lease_id}:{bill_id}"


def offset_key_lease(key: str | None) -> int | None:
    """抵扣流水键里的结算合同 id（`前缀:合同:账单[:undo]`）；解析不了返回 None。"""
    parts = (key or "").split(":")
    try:
        return int(parts[1]) if len(parts) >= 3 else None
    except ValueError:
        return None
