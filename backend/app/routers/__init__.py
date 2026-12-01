"""业务路由汇总：仲裁名册专用路由优先于通用资源路由注册。"""
from __future__ import annotations

from app.routers import arbitration, resource

ROUTERS = [arbitration, resource]
