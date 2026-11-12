"""流水业务类型的查询和旧记录兼容。幂等键不决定新流水的分类。"""
from sqlalchemy import and_, or_

from ..domain import ledger_keys
from ..models.models import PaymentRecord

DEPOSIT = "deposit_offset"
OVERPAID = "overpaid_offset"
CARRY = "overpaid_carry"
DEDUCTION = "overpaid_deduction"
RELEASE = "settlement_release"

_PREFIXES = {
    DEPOSIT: ledger_keys.DEPOSIT_OFFSET_PREFIX,
    OVERPAID: ledger_keys.OVERPAID_OFFSET_PREFIX,
    CARRY: ledger_keys.OVERPAID_OFFSET_PREFIX,
    DEDUCTION: ledger_keys.OVERPAID_DEDUCT_PREFIX,
}


def kind_for_prefix(prefix: str) -> str:
    return next(kind for kind, value in _PREFIXES.items() if value == prefix)


def flow_kind(record: PaymentRecord) -> str | None:
    if record.flow_kind is not None:
        return record.flow_kind
    if record.pay_method != "deposit" or not record.idempotency_key:
        return None
    prefix, _, _ = record.idempotency_key.partition(":")
    if prefix not in ledger_keys.RESERVED_KEY_PREFIXES:
        return None
    if prefix == ledger_keys.OVERPAID_OFFSET_PREFIX and ":carry-" in record.idempotency_key:
        return CARRY
    return kind_for_prefix(prefix)


def flow_clause(*kinds: str):
    legacy = []
    for kind in kinds:
        if kind not in _PREFIXES:
            continue
        clause = PaymentRecord.idempotency_key.like(f"{_PREFIXES[kind]}:%")
        if kind == CARRY:
            clause = and_(clause, PaymentRecord.idempotency_key.like("%:carry-%"))
        elif kind == OVERPAID:
            clause = and_(clause, ~PaymentRecord.idempotency_key.like("%:carry-%"))
        legacy.append(clause)
    typed = PaymentRecord.flow_kind.in_(kinds)
    if not legacy:
        return typed
    return or_(typed, and_(PaymentRecord.flow_kind.is_(None), PaymentRecord.pay_method == "deposit",
                          PaymentRecord.idempotency_key.isnot(None), or_(*legacy)))


def settlement_lease_id(record: PaymentRecord, fallback: int | None = None) -> int | None:
    return record.settlement_lease_id or ledger_keys.offset_key_lease(record.idempotency_key) or fallback
