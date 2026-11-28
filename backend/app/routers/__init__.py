"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。"""
from __future__ import annotations

from app.routers import resource, pipeline_routes, fuel_routes

# 固定前缀的处置路由要先于 /api/{module} 注册，否则 /api/fuel/pending
# 会被资源路由当成 entry_id 解析。
ROUTERS = [fuel_routes, pipeline_routes, resource]
