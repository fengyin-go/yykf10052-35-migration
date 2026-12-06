"""业务路由汇总：迁移兼容路由优先注册，通用资源路由按模块 key 分派。"""
from __future__ import annotations

from app.routers import migration, resource

# 顺序重要：migration 中 /api/rotate/pending-review 等两段式字面路径
# 必须先于 resource 的 /api/{module}/{entry_id}（int 校验）匹配。
ROUTERS = [migration, resource]
