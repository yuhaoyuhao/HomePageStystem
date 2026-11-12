"""账单页账期月柱的聚合端点：路由契约与口径归属。

这个端点是纯聚合，不写库。它的风险不在 SQL（口径由 services/income 统一管），
而在路由与契约：路径会不会被 /{bill_id} 抢走、月份参数有没有上限、
前端拿到的数是不是真的账期口径。

这里只做不碰数据库的检查，所以整份测试在没有测试库时也能跑。
"""
from app.api.v1.bills import router


def _routes():
    return [(r.path, sorted(r.methods)) for r in router.routes]


def test_period_summary_not_swallowed_by_bill_id():
    """/period-summary 必须排在 /{bill_id} 前面，否则 FastAPI 会拿 bill_id 去匹配它。"""
    paths = [r.path for r in router.routes]
    assert "/bills/period-summary" in paths
    assert "/bills/{bill_id}" in paths
    assert paths.index("/bills/period-summary") < paths.index("/bills/{bill_id}")


def test_period_summary_is_a_get_with_bounded_months():
    """月份数是前端可控的入参，不设上限就能被请求成一次全表聚合。"""
    route = next(r for r in router.routes if r.path == "/bills/period-summary")
    assert route.methods == {"GET"}

    params = {p.name: p for p in route.dependant.query_params}
    assert "months" in params
    months = params["months"]
    # 1..36：够画一屏柱，不够让一次请求把全部分组都拉出来
    assert months.default == 12
    # 约束在 field_info.metadata 里（Ge/Le 标记）
    metadata = list(months.field_info.metadata)
    assert any(getattr(m, "ge", None) == 1 for m in metadata)
    assert any(getattr(m, "le", None) == 36 for m in metadata)


def test_period_summary_uses_the_period_and_income_owners():
    """口径不能自己重推：账期窗口归 domain/periods，收入归 services/income。

    ADR-0008：每条规则只有一个所有者，其他地方 import，不重推。
    路由里自己写死账期列表或自己过滤押金，就是第二份规则。
    """
    import inspect

    from app.api.v1 import bills

    source = inspect.getsource(bills)
    body = source[source.index("def period_summary"):]
    body = body[:body.index("\n@router")]

    # 账期窗口来自 domain/periods
    assert "period_rules.last_months" in body
    # 收入聚合来自 services/income（唯一所有者）
    assert "income_rules.period_totals" in body
    # 路由里不该出现自己的收入过滤条件：押金口径由 domain/bill_kind 决定
    assert '"deposit"' not in body
    assert "'deposit'" not in body
    assert "amount_received" not in body
