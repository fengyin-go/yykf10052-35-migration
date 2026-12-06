"""轮换策略领域服务：字段、状态和动作来自业务配置，日期兼容核对委托给 review 层。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService


class RotateService(BaseModuleService):
    MODULE = "rotate"
    ENTITY = "轮换"
    OPERATION_TERM = "轮换确认"
    ACTION_HOLD = None
    LIST_FIELDS = ["轮换编号", "旧证书号", "新证书号", "切换时间", "负责人", "附注"]
    REQUIRED_FIELDS = ["轮换编号", "旧证书号", "新证书号"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"轮换确认": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def after_action(self, entry: dict[str, Any], action: str) -> None:
        # 提交确认时冻结旧证书日期依据；轮换确认时落实际采用快照。
        # 延迟导入避免服务注册表与核对层之间的循环导入。
        from app import rotation_review
        from app import store as store_module

        rotation_review.handle_rotation_action(store_module.store, entry, action)

    # ---- 日期兼容入口（供专用路由调用，业务判断在 rotation_review） ----
    def pending_review(self) -> dict[str, Any]:
        from app import rotation_review
        from app.store import store

        return rotation_review.pending_review_list(store)

    def date_check(self, entry_id: int) -> dict[str, Any] | None:
        from app import rotation_review
        from app.store import store

        entry = self.get_entry(entry_id)
        if entry is None:
            return None
        return rotation_review.reconcile_rotation(store, entry)

    def date_recheck(self, entry_id: int) -> dict[str, Any] | None:
        from app import rotation_review
        from app.store import store

        entry = self.get_entry(entry_id)
        if entry is None:
            return None
        return rotation_review.recheck_rotation(store, entry)

    def reproduce(self, payload: dict[str, Any]) -> dict[str, Any]:
        from app import rotation_review

        return rotation_review.reproduce_payload(payload)
