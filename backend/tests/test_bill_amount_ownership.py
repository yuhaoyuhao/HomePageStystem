"""ADR-0002/0007：账单两个金额列的直接 ORM 写入由各自的所有者负责。"""
import ast
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"
FIELDS = {"amount_due", "amount_received"}


def direct_writes(tree):
    bill_names = {"Bill"}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            bill_names.update(alias.asname or alias.name for alias in node.names if alias.name == "Bill")
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store) and node.attr in FIELDS:
            yield node, node.attr
        if isinstance(node, ast.Call):
            name = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", None)
            if name in bill_names:
                for keyword in node.keywords:
                    if keyword.arg in FIELDS:
                        yield keyword, keyword.arg


def test_direct_bill_amount_writes_are_owned():
    violations = []
    for path in APP.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        owners = set()
        if path == APP / "domain/charges.py":
            charges = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "Charges")
            apply_to = next(node for node in charges.body if isinstance(node, ast.FunctionDef) and node.name == "apply_to")
            owners = set(ast.walk(apply_to))
        for node, field in direct_writes(tree):
            if field == "amount_due" and node in owners:
                continue
            if field == "amount_received" and path == APP / "services/payment_service.py":
                continue
            violations.append(f"{path.relative_to(APP)}:{node.lineno} {field}")
    assert not violations, "\n".join(violations)
