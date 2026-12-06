"""证书管理领域服务：字段、状态和动作来自业务配置，日期迁移用例委托迁移引擎。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService


class CertificateService(BaseModuleService):
    def after_action(self, entry, action):
        if action == "吊销确认":
            from app.store import store
            cid = entry.get("证书编号", "")
            for row in store.rows("result"):
                if cid in row.get("签名值", ""):
                    row["验签状态"] = "已失效"; row["abnormal"] = True
    MODULE = "certificate"
    ENTITY = "证书"
    OPERATION_TERM = "证书确认"
    ACTION_HOLD = None
    LIST_FIELDS = ["证书编号", "证书类型", "颁发机构", "有效期至", "负责人", "附注"]
    REQUIRED_FIELDS = ["证书编号", "证书类型", "颁发机构"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"证书确认": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    # ---- 有效期迁移与兼容入口（业务编排在 app.migration / app.expiry） ----
    def migration_status(self) -> dict[str, Any]:
        from app.migration import engine

        return engine.status()

    def run_migration(
        self,
        *,
        codes: list[str] | None = None,
        interrupt_after: int | None = None,
    ) -> dict[str, Any]:
        from app.migration import engine

        return engine.run(codes=codes, interrupt_after=interrupt_after)

    def switch_deployment(self, *, interrupt_after: int | None = None) -> dict[str, Any]:
        from app.migration import engine

        return engine.switch(interrupt_after=interrupt_after)

    def report_expiry(
        self,
        entry_id: int,
        value: str,
        *,
        reporter: str | None = None,
        note: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        from app.migration import engine

        return engine.report_date(entry_id, value, reporter=reporter, note=note)

    def expiry_view(self, entry_id: int) -> dict[str, Any] | None:
        from app.migration import engine

        return engine.expiry_view(entry_id)

    def pending_expiry(self) -> list[dict[str, Any]]:
        from app.migration import pending_certificates
        from app.store import store

        return pending_certificates(store)

    @staticmethod
    def interpret_expiry(
        raw: Any,
        *,
        now: str | None = None,
        tz: str | None = None,
        rule_version: str | None = None,
    ) -> dict[str, Any]:
        from app.expiry import RULE_VERSION, interpret_expiry

        return interpret_expiry(
            raw, now=now, tz_name=tz, rule_version=rule_version or RULE_VERSION
        )
