from decimal import Decimal

import pytest
from pydantic import ValidationError


def test_ordinary_refund_requires_an_explicit_effect_and_retry_key():
    from app.schemas.schemas import OrdinaryRefundIn

    valid = {"amount": "30.00", "pay_method": "cash", "effect": "restore_due", "idempotency_key": "retry-1"}
    assert OrdinaryRefundIn(**valid).amount == Decimal("30.00")
    for missing in ("effect", "idempotency_key"):
        with pytest.raises(ValidationError):
            OrdinaryRefundIn(**{key: value for key, value in valid.items() if key != missing})


@pytest.mark.parametrize("effect", ["restore_due", "discount"])
def test_ordinary_refund_normalizes_valid_values(effect):
    from app.schemas.schemas import OrdinaryRefundIn

    body = OrdinaryRefundIn(amount="0.005", pay_method="cash", effect=effect, idempotency_key="  retry-1  ")
    assert body.amount == Decimal("0.01")
    assert body.idempotency_key == "retry-1"
    assert OrdinaryRefundIn(amount="99999999.99", pay_method="cash", effect=effect,
                            idempotency_key="k" * 64).amount == Decimal("99999999.99")


@pytest.mark.parametrize("overrides", [
    {"amount": "0"},
    {"amount": "-1"},
    {"amount": "0.004"},
    {"amount": "100000000"},
    {"effect": "unknown"},
    {"pay_method": "deposit"},
    {"idempotency_key": "   "},
    {"idempotency_key": "k" * 65},
])
def test_ordinary_refund_rejects_invalid_payment_intent(overrides):
    from app.schemas.schemas import OrdinaryRefundIn

    valid = {"amount": "30.00", "pay_method": "cash", "effect": "restore_due", "idempotency_key": "retry-1"}
    with pytest.raises(ValidationError):
        OrdinaryRefundIn(**{**valid, **overrides})
