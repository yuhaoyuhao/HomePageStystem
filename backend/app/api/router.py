from fastapi import APIRouter, Depends

from ..core.deps import sync_state
from .v1 import (
    auth,
    imports,
    bills,
    courtyards,
    dashboard,
    leases,
    meta,
    meters,
    receipts,
    repairs,
    reports,
    rooms,
    system,
    tenants,
    water_charges,
)

api_router = APIRouter()

# 认证、收据分享、系统管理不需要推进合同状态
api_router.include_router(auth.router)
api_router.include_router(meta.router)
api_router.include_router(receipts.router)
api_router.include_router(system.user_router)
api_router.include_router(system.log_router)
api_router.include_router(system.config_router)
api_router.include_router(system.check_router)
api_router.include_router(system.upload_router)
api_router.include_router(bills.generate_router)

# 业务路由统一挂上状态机推进：以前只有 3 个接口调用它，直接打开房态看板会看到过期状态。
# sync_state 内部按天收敛，不会让每次翻页都写库。
business = [
    courtyards.router,
    rooms.router,
    tenants.router,
    leases.router,
    meters.router,
    water_charges.router,
    bills.router,
    dashboard.router,
    repairs.router,
    reports.router,
    imports.router,
]
for r in business:
    api_router.include_router(r, dependencies=[Depends(sync_state)])
