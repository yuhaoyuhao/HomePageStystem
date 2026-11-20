"""路由层的依赖：要调 service 的放这里，`core/deps` 只放鉴权、时钟这类不依赖业务的。

`sync_state` 以前在 `core/deps`，为了不让 core 反过来 import services，只能在函数体里延迟导入。
"""
from fastapi import Depends
from sqlalchemy.orm import Session

from ..core.database import get_db
from ..core.deps import get_clock, get_current_user
from ..domain.clock import Clock
from ..services.lease_lifecycle import sync_lease_status


def sync_state(db: Session = Depends(get_db), clock: Clock = Depends(get_clock), _user=Depends(get_current_user)):
    """路由级依赖：进入业务接口前推进一次合同状态（内部按天收敛，不会每次都写库）。

    依赖 get_current_user：路由器级依赖排在端点依赖之前执行，不挂鉴权的话未登录请求
    也会先写库、抢合同写入锁，再拿到 401（B-08）。同一请求里 get_current_user 只算一次。
    """
    sync_lease_status(db, clock=clock)
