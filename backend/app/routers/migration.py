"""证书有效期迁移 + 轮换日期兼容的专用接口。

路由在通用资源路由之前注册：``/api/rotate/pending-review`` 等两段式路径
需要优先于 ``/api/{module}/{entry_id}`` 的整数 id 分派。

兼容入口约定（部署切换后持续保留）：

* 存量显示：``GET /api/certificate`` 行内 ``有效期至`` 仍是旧库原始文本；
* 轮换调用：``GET /api/rotate/{id}/date-check`` 走同一套时区解释规则；
* 新日期入口：``GET /api/certificate/{id}/expiry`` 与
  ``GET /api/certificate/expiry/interpret``。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.expiry import RULE_VERSION
from app.services import service_for

router = APIRouter(prefix="/api", tags=["日期迁移与轮换兼容"])


class MigrationRunPayload(BaseModel):
    codes: list[str] | None = Field(default=None, description="只迁移指定证书编号；缺省为全部证书")
    interrupt_after: int | None = Field(default=None, ge=0, description="新处理满 N 条后注入中断")


class SwitchPayload(BaseModel):
    interrupt_after: int | None = Field(default=None, ge=0, description="在第 N 个切换步骤后注入中断")


class DateReportPayload(BaseModel):
    value: str = Field(..., description="管理员补报的有效期，YYYY-MM-DD 或带时区偏移的 ISO 日期时间")
    reporter: str | None = None
    note: str | None = None


class InterpretPayload(BaseModel):
    raw: str = ""
    now: str | None = None
    tz: str | None = None
    rule_version: str = RULE_VERSION


class ReproducePayload(BaseModel):
    original_raw: str | None = None
    adopted_raw: str | None = None
    rule_version: str = RULE_VERSION
    now: str | None = None


def _certificate_service():
    service = service_for("certificate")
    assert service is not None
    return service


def _rotate_service():
    service = service_for("rotate")
    assert service is not None
    return service


# ---------------- 迁移作业 ----------------
@router.get("/certificate/migration/status")
def migration_status() -> dict[str, Any]:
    """迁移作业状态、规则版本、分状态计数、待补证书与兼容入口说明。"""
    return _certificate_service().migration_status()


@router.post("/certificate/migration/run")
def run_migration(payload: MigrationRunPayload) -> dict[str, Any]:
    """执行（或断点续跑）证书有效期迁移；支持注入中断以验证恢复。"""
    return _certificate_service().run_migration(
        codes=payload.codes, interrupt_after=payload.interrupt_after
    )


@router.post("/certificate/migration/switch")
def switch_deployment(payload: SwitchPayload) -> dict[str, Any]:
    """部署切换（dual → switched）；幂等，可中断复跑，兼容入口不关闭。"""
    return _certificate_service().switch_deployment(interrupt_after=payload.interrupt_after)


# ---------------- 日期解释兼容入口 ----------------
@router.get("/certificate/expiry/interpret")
def interpret_expiry_get(
    raw: str = Query(default="", description="旧库有效期原文"),
    now: str | None = Query(default=None, description="比较基准时间（ISO/日期），便于固定场景复现"),
    tz: str | None = Query(default=None, description="解释时区，缺省 Asia/Shanghai"),
    rule_version: str = Query(default=RULE_VERSION),
) -> dict[str, Any]:
    """纯解释入口：旧显示与轮换策略共用，前后对照必须返回同一到期日。"""
    return _certificate_service().interpret_expiry(
        raw, now=now, tz=tz, rule_version=rule_version
    )


@router.post("/certificate/expiry/interpret")
def interpret_expiry_post(payload: InterpretPayload) -> dict[str, Any]:
    return _certificate_service().interpret_expiry(
        payload.raw, now=payload.now, tz=payload.tz, rule_version=payload.rule_version
    )


@router.get("/certificate/date-pending")
def pending_dates() -> dict[str, Any]:
    """仍待补报/待核日期的证书清单（保留原值与待核原因）。"""
    items = _certificate_service().pending_expiry()
    return {"items": items, "total": len(items)}


@router.get("/certificate/{cert_id}/expiry")
def certificate_expiry(cert_id: int) -> dict[str, Any]:
    """单张证书的旧值、日期版本链与迁移解释视图。"""
    view = _certificate_service().expiry_view(cert_id)
    if view is None:
        raise HTTPException(status_code=404, detail=f"证书 {cert_id} 不存在或已归档")
    return view


@router.post("/certificate/{cert_id}/date-report")
def report_certificate_date(cert_id: int, payload: DateReportPayload) -> dict[str, Any]:
    """管理员在迁移期间补报证书日期：追加日期版本并刷新迁移解释块。"""
    entry, message = _certificate_service().report_expiry(
        cert_id, payload.value, reporter=payload.reporter, note=payload.note
    )
    if entry is None:
        # 业务校验失败沿用通用动作回执的 ok=False 契约，HTTP 仍为 200 便于前端展示。
        return {"ok": False, "message": message, "entry": None}
    return {
        "ok": True,
        "message": message,
        "entry": {
            "id": entry.get("id"),
            "证书编号": entry.get("证书编号"),
            "有效期至": entry.get("有效期至"),
            "date_versions": entry.get("date_versions", []),
            "expiry_migration": entry.get("expiry_migration"),
            "date_report": entry.get("date_report"),
        },
    }


# ---------------- 轮换日期兼容 / 待审清单 / 回查 ----------------
@router.get("/rotate/pending-review")
def rotation_pending_review() -> dict[str, Any]:
    """轮换待审清单：待确认申请的原日期/解释后日期/待补证书/可接续核对 + 已办采用结果。"""
    return _rotate_service().pending_review()


@router.post("/rotate/date-reproduce")
def rotation_date_reproduce(payload: ReproducePayload) -> dict[str, Any]:
    """输入原值、采用值与解释规则，纯函数复现两边解释与到期日一致性。"""
    return _rotate_service().reproduce(payload.model_dump())


@router.get("/rotate/{rotation_id}/date-check")
def rotation_date_check(rotation_id: int) -> dict[str, Any]:
    """单条轮换的日期兼容核对（原日期、解释后日期、仍待补证书、可接续资格）。"""
    review = _rotate_service().date_check(rotation_id)
    if review is None:
        raise HTTPException(status_code=404, detail=f"轮换 {rotation_id} 不存在或已归档")
    return review


@router.get("/rotate/{rotation_id}/date-recheck")
def rotation_date_recheck(rotation_id: int) -> dict[str, Any]:
    """已办轮换按实际采用值重查：可复现性 + 与证书当前版本的回查冲突。"""
    result = _rotate_service().date_recheck(rotation_id)
    if result is None:
        raise HTTPException(status_code=404, detail=f"轮换 {rotation_id} 不存在或已归档")
    return result
