"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。"""
from __future__ import annotations

from app.routers import business, resource, sampling

# sampling 的固定路径（/api/sampling/... 与 /api/quality/sampling/...）必须先于
# resource 的 /api/{module} 注册，否则会被动态路径当作模块名抢走。
ROUTERS = [sampling, resource, business]
