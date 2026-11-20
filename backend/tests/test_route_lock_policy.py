"""写路由的锁策略：每条写路由要么进合同写锁（`lease_write_lock.run_lease_write`），要么在下面
的豁免表里写明为什么不用（ADR-0004 补充）。

以前「新增写路由要不要进锁」只靠人记得：39 条写路由里 16 条手工包了 run_lease_write，
没有测试枚举过。新增一条写路由而既没进锁、也没登记豁免，这里会失败——提醒作者做这个判断。
不碰数据库。
"""
import importlib
import inspect
import pkgutil

from fastapi import APIRouter
from fastapi.routing import APIRoute

import app.api.v1 as v1

WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

# 不进合同写锁的写路由：(模块, 端点函数名) → 理由
EXEMPT: dict[tuple[str, str], str] = {
    ("auth", "login"): "只改账号登录状态",
    ("auth", "refresh"): "只换发令牌",
    ("auth", "change_password"): "只改账号",
    ("auth", "logout"): "只改令牌",
    ("bills", "void_bill"): "只改单张账单，locks.lock_bill 行锁与收款互斥",
    ("bills", "pay"): "payment_service.receive：账单行锁 + 幂等键（ADR-0007）",
    ("bills", "refund"): "payment_service.refund：账单行锁 + 幂等键（ADR-0007）",
    ("courtyards", "create_courtyard"): "档案",
    ("courtyards", "update_courtyard"): "档案",
    ("courtyards", "delete_courtyard"): "档案，删除护栏（ADR-0006）",
    ("courtyards", "update_layout"): "档案：只改院落平面布局，不碰合同与账单",
    ("imports", "import_rooms"): "档案导入",
    ("imports", "import_tenants"): "档案导入",
    ("leases", "patch_lease"): "只改入住人数，合同行锁（locks.lock_lease）",
    ("receipts", "create_receipt"): "只生成收据分享链接",
    ("receipts", "revoke_receipt"): "账单行锁内撤销收据，不改合同或资金",
    ("receipts", "reissue_receipt"): "账单行锁内重签收据，不改合同或资金",
    ("receipts", "reissue_receipt_by_code"): "账单行锁内重签收据，不改合同或资金",
    ("repairs", "create_repair"): "新建工单不开单（维修费单在 PUT 里，已进锁）",
    ("repairs", "delete_repair"): "删除护栏：已开单的工单拒绝删除（ADR-0006）",
    ("rooms", "create_room"): "档案",
    ("rooms", "update_room"): "档案",
    ("rooms", "delete_room"): "档案，删除护栏（ADR-0006）",
    ("rooms", "update_room_status"): "房间行锁（locks.lock_room），与签约同一把房间锁",
    ("system", "create_user"): "系统管理",
    ("system", "update_user"): "系统管理",
    ("system", "reset_password"): "系统管理",
    ("system", "unlock_user"): "系统管理",
    ("system", "delete_user"): "系统管理",
    ("system", "update_config"): "系统参数",
    ("system", "upload_file"): "只存文件",
    ("system", "sign_upload_url"): "只签名链接",
    ("tenants", "create_tenant"): "档案",
    ("tenants", "update_tenant"): "档案",
    ("tenants", "delete_tenant"): "档案，删除护栏（ADR-0006）",
    ("tenants", "set_blacklist"): "租客写入使用行锁，签约在同一行锁内刷新并检查黑名单",
}


def _write_routes() -> dict[tuple[str, str], APIRoute]:
    routes = {}
    for info in pkgutil.iter_modules(v1.__path__):
        module = importlib.import_module(f"app.api.v1.{info.name}")
        for obj in vars(module).values():
            if not isinstance(obj, APIRouter):
                continue
            for route in obj.routes:
                if isinstance(route, APIRoute) and route.methods & WRITE_METHODS:
                    routes[(info.name, route.endpoint.__name__)] = route
    return routes


def test_every_write_route_takes_lease_lock_or_is_exempt():
    missing = [
        f"{module}.{name}  {sorted(route.methods)} {route.path}"
        for (module, name), route in sorted(_write_routes().items())
        if (module, name) not in EXEMPT and "run_lease_write" not in inspect.getsource(route.endpoint)
    ]
    assert not missing, (
        "这些写路由既没进 run_lease_write，也没在 EXEMPT 登记理由（ADR-0004 补充）：\n" + "\n".join(missing)
    )


def test_exempt_list_has_no_stale_entries():
    routes = _write_routes()
    stale = [key for key in EXEMPT if key not in routes]
    assert not stale, f"豁免表里的路由已不存在，请删掉：{stale}"
    wrapped = [key for key in EXEMPT if key in routes and "run_lease_write" in inspect.getsource(routes[key].endpoint)]
    assert not wrapped, f"这些路由已进 run_lease_write，不需要豁免：{wrapped}"
