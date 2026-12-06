"""轮换策略与证书日期迁移之间的兼容核对层。

轮换申请提交时捕获当时的证书日期依据（``date_basis``，含原原值与解释规则版本）；
轮换确认时按*当前有效日期版本*形成不可变的采用快照（``date_adoption``）。
之后的待审清单核对、已办轮换按实际采用值回查、版本冲突检测与复现都在这里，
路由层只做参数收发，业务判断集中在本模块与 ``app.services.rotate``。
"""
from __future__ import annotations

from datetime import date
from typing import Any

from app import expiry
from app.expiry import DEFAULT_TIMEZONE, RULE_VERSION
from app.migration import (
    build_expiry_block,
    cert_code,
    current_date_version,
    find_certificate,
    now_ts,
    pending_certificates,
)
from app.store import Store


def _interpret_switch_date(rotation: dict[str, Any]) -> dict[str, Any]:
    return expiry.interpret_expiry(rotation.get("切换时间") or "")


def evaluate_eligibility(
    rotation: dict[str, Any],
    cert_row: dict[str, Any] | None,
    cert_interp: dict[str, Any],
) -> dict[str, Any]:
    """可接续资格：日期依据存在、切换日可解释、旧证在切换日仍有效、新证已指定。"""
    checks: list[dict[str, Any]] = []
    blockers: list[str] = []

    if cert_interp.get("parseable"):
        checks.append(
            {
                "code": "expiry_basis",
                "ok": True,
                "detail": f"旧证书有效期可按 {cert_interp.get('rule_version')} 解释为 {cert_interp.get('expiry_date')}",
            }
        )
    else:
        checks.append(
            {"code": "expiry_basis", "ok": False, "detail": cert_interp.get("reason") or "缺少有效期依据"}
        )
        blockers.append("旧证书缺少可确认的有效期依据，不能确认可接续资格")

    switch_interp = _interpret_switch_date(rotation)
    if switch_interp.get("parseable"):
        checks.append(
            {"code": "switch_date", "ok": True, "detail": f"轮换切换时间为 {switch_interp.get('expiry_date')}"}
        )
    else:
        checks.append({"code": "switch_date", "ok": False, "detail": "轮换切换时间缺失或无法识别"})
        blockers.append("轮换切换时间缺失或无法识别")

    if cert_interp.get("parseable") and switch_interp.get("parseable"):
        expiry_day = date.fromisoformat(
            cert_interp.get("zone_date") or cert_interp["expiry_date"]
        )
        switch_day = date.fromisoformat(switch_interp["expiry_date"])
        ok = expiry_day >= switch_day
        checks.append(
            {
                "code": "old_cert_valid_at_switch",
                "ok": ok,
                "detail": (
                    f"旧证到期日 {expiry_day.isoformat()} 不早于切换日 {switch_day.isoformat()}，切换时仍有效"
                    if ok
                    else f"旧证到期日 {expiry_day.isoformat()} 早于切换日 {switch_day.isoformat()}，切换时已到期"
                ),
            }
        )
        if not ok:
            blockers.append("旧证书在轮换切换日之前到期，不满足可接续资格")

    new_code = str(rotation.get("新证书号") or "").strip()
    if new_code:
        checks.append({"code": "new_cert_assigned", "ok": True, "detail": f"新证书号 {new_code} 已指定"})
    else:
        checks.append({"code": "new_cert_assigned", "ok": False, "detail": "未填写新证书号"})
        blockers.append("未指定新证书号")

    return {"continuable": not blockers, "checks": checks, "blockers": blockers}


def build_submission_basis(store: Store, rotation: dict[str, Any]) -> dict[str, Any]:
    """轮换申请（提交确认）时捕获的日期兼容依据：这是“原日期”的权威快照。"""
    code = str(rotation.get("旧证书号") or "").strip()
    cert = find_certificate(store, code)
    basis: dict[str, Any] = {
        "stage": "submitted",
        "at": now_ts(),
        "rule_version": RULE_VERSION,
        "tz": DEFAULT_TIMEZONE,
        "cert_code": code,
        "cert_found": cert is not None,
        "raw": None,
        "cert_version": None,
        "interpretation": None,
        "migration_status": None,
    }
    if cert is None:
        basis["reason"] = f"轮换引用的旧证书 {code} 不存在"
        return basis
    raw = str(cert.get("有效期至") or "")
    interp = expiry.interpret_expiry(raw)
    block = cert.get("expiry_migration")
    basis.update(
        {
            "cert_id": cert.get("id"),
            "raw": raw,
            "cert_version": current_date_version(cert),
            "interpretation": interp,
            "migration_status": block.get("status") if isinstance(block, dict) else interp["status"],
        }
    )
    return basis


def build_adoption(store: Store, rotation: dict[str, Any]) -> dict[str, Any]:
    """轮换确认时形成采用快照：记录实际采用的 C2 日期版本、值与解释规则。"""
    code = str(rotation.get("旧证书号") or "").strip()
    cert = find_certificate(store, code)
    basis = rotation.get("date_basis")
    if not isinstance(basis, dict):
        basis = build_submission_basis(store, rotation)

    if cert is None:
        interp = expiry.interpret_expiry("")
        version = None
        raw = ""
        eligibility = evaluate_eligibility(rotation, None, interp)
    else:
        raw = str(cert.get("有效期至") or "")
        # 以当前原值按快照规则重新解释，确保采用的是“确认那一刻”的日期版本。
        interp = expiry.interpret_expiry(raw, rule_version=RULE_VERSION)
        version = current_date_version(cert)
        eligibility = evaluate_eligibility(rotation, cert, interp)

    canonical = {
        "status": interp.get("status"),
        "parseable": interp.get("parseable"),
        "expiry_date": interp.get("expiry_date"),
        "zone_date": interp.get("zone_date"),
        "expires_at": interp.get("expires_at"),
        "instant_utc": interp.get("instant_utc"),
        "offset": interp.get("offset"),
        "reason": interp.get("reason"),
    }
    return {
        "adopted_at": now_ts(),
        "source_action": "轮换确认",
        "rule_version": RULE_VERSION,
        "tz": DEFAULT_TIMEZONE,
        "cert_code": code,
        "cert_id": cert.get("id") if cert else None,
        "cert_version": version,
        "original_raw": basis.get("raw") if isinstance(basis, dict) else None,
        "original_version": basis.get("cert_version") if isinstance(basis, dict) else None,
        "original_interpretation": (basis.get("interpretation") if isinstance(basis, dict) else None),
        "adopted_raw": raw,
        "adopted_interpretation": interp,
        "canonical": canonical,
        "continuable": eligibility["continuable"],
        "eligibility": eligibility,
    }


def handle_rotation_action(store: Store, entry: dict[str, Any], action: str) -> None:
    """RotateService.after_action 的业务钩子：提交留依据、确认留采用快照。"""
    if action == "提交确认":
        entry["date_basis"] = build_submission_basis(store, entry)
    elif action == "轮换确认":
        entry["date_adoption"] = build_adoption(store, entry)
        entry["date_reviewed_at"] = now_ts()


def _reproduction_block(raw: Any, snapshot_interp: dict[str, Any] | None, rule_version: str) -> dict[str, Any]:
    return expiry.reproduce_interpretation(
        raw if raw is not None else "",
        snapshot_interp,
        rule_version=rule_version or RULE_VERSION,
    )


def recheck_rotation(store: Store, rotation: dict[str, Any], adoption: dict[str, Any] | None = None) -> dict[str, Any]:
    """已办轮换按实际采用值回查：重算可复现性 + 与证书当前版本的冲突检测。"""
    adoption = adoption if adoption is not None else rotation.get("date_adoption")
    if not isinstance(adoption, dict):
        return {"has_adoption": False, "message": "该轮换尚无日期采用快照（可能是迁移前办结的旧记录）"}

    rule_version = adoption.get("rule_version") or RULE_VERSION
    adopted_raw = adoption.get("adopted_raw", "")
    adopted_repro = _reproduction_block(adopted_raw, adoption.get("adopted_interpretation"), rule_version)
    original_raw = adoption.get("original_raw")
    basis = rotation.get("date_basis") if isinstance(rotation.get("date_basis"), dict) else None
    original_snapshot = adoption.get("original_interpretation") or (basis or {}).get("interpretation")
    original_repro = _reproduction_block(original_raw, original_snapshot, rule_version)

    code = adoption.get("cert_code") or rotation.get("旧证书号")
    cert = find_certificate(store, str(code or ""))
    conflicts: list[dict[str, Any]] = []
    current: dict[str, Any] = {"cert_found": cert is not None}
    if cert is None:
        conflicts.append({"type": "cert_missing", "detail": f"旧证书 {code} 已不存在"})
    else:
        current_raw = str(cert.get("有效期至") or "")
        current_version = current_date_version(cert)
        current.update(
            {
                "cert_id": cert.get("id"),
                "raw": current_raw,
                "version": current_version,
                "migration_status": (cert.get("expiry_migration") or {}).get("status")
                if isinstance(cert.get("expiry_migration"), dict)
                else expiry.interpret_expiry(current_raw)["status"],
            }
        )
        if current_raw != adopted_raw:
            conflicts.append(
                {
                    "type": "raw_changed",
                    "detail": "证书当前有效期原值与轮换实际采用值不一致",
                    "adopted_raw": adopted_raw,
                    "current_raw": current_raw,
                }
            )
        if adoption.get("cert_version") is not None and current_version != adoption.get("cert_version"):
            conflicts.append(
                {
                    "type": "version_changed",
                    "detail": "证书日期版本在轮换办结后发生变化",
                    "adopted_version": adoption.get("cert_version"),
                    "current_version": current_version,
                }
            )

    return {
        "has_adoption": True,
        "rotation_id": rotation.get("id"),
        "轮换编号": rotation.get("轮换编号"),
        "cert_code": code,
        "adopted_version": adoption.get("cert_version"),
        "adopted_raw": adopted_raw,
        "rule_version": rule_version,
        "adopted_canonical": adoption.get("canonical"),
        "continuable_at_confirm": adoption.get("continuable"),
        "adopted_reproduction": adopted_repro,
        "original_reproduction": original_repro,
        "reproduced": bool(adopted_repro["reproducible"] and original_repro["reproducible"]),
        "current": current,
        "conflict": bool(conflicts),
        "conflicts": conflicts,
        "message": "回查一致：原值、采用值与解释规则均可复现"
        if not conflicts and adopted_repro["reproducible"]
        else "回查发现冲突或不可复现项，详见 conflicts/diffs",
    }


def reconcile_rotation(store: Store, rotation: dict[str, Any]) -> dict[str, Any]:
    """单条轮换的日期兼容核对：原日期 / 解释后日期 / 待补证书 / 可接续资格。"""
    code = str(rotation.get("旧证书号") or "").strip()
    cert = find_certificate(store, code)
    basis = rotation.get("date_basis") if isinstance(rotation.get("date_basis"), dict) else None

    if cert is not None:
        current_raw = str(cert.get("有效期至") or "")
        current_interp = expiry.interpret_expiry(current_raw)
        current_version = current_date_version(cert)
        block = cert.get("expiry_migration")
        migration_block = block if isinstance(block, dict) else build_expiry_block(cert)
    else:
        current_raw = ""
        current_interp = expiry.interpret_expiry("")
        current_version = None
        migration_block = None

    if basis is None:
        # 未经新动作捕获快照的旧轮换：用证书当前值补一个只读原日期依据。
        basis = build_submission_basis(store, rotation)

    eligibility = evaluate_eligibility(rotation, cert, current_interp)
    review: dict[str, Any] = {
        "rotation_id": rotation.get("id"),
        "轮换编号": rotation.get("轮换编号"),
        "status": rotation.get("status"),
        "旧证书号": code,
        "新证书号": rotation.get("新证书号"),
        "切换时间": rotation.get("切换时间"),
        "rule_version": RULE_VERSION,
        "submission_basis": basis,
        # 原日期：轮换申请提交时冻结的旧库原值（C2 未填时即为空）。
        "original_date": {
            "raw": basis.get("raw"),
            "version": basis.get("cert_version"),
            "interpretation": basis.get("interpretation"),
            "captured_at": basis.get("at"),
        },
        # 解释后日期：证书当前有效版本按时区规则解释的结果。
        "interpreted_date": current_interp,
        "current_date_version": current_version,
        "migration_block": migration_block,
        "pending_supplement": not current_interp.get("parseable"),
        "pending_reason": current_interp.get("reason"),
        "pending_certificates": pending_certificates(store),
        "eligibility": eligibility,
        "continuable": eligibility["continuable"],
        "date_adoption": rotation.get("date_adoption"),
    }
    if isinstance(rotation.get("date_adoption"), dict):
        review["recheck"] = recheck_rotation(store, rotation, rotation["date_adoption"])
    return review


def pending_review_list(store: Store) -> dict[str, Any]:
    """轮换待审清单：待确认申请的核对结果 + 已办轮换的采用与回查结果。"""
    rotations = list(store.rows("rotate"))
    # 统一清单：所有轮换的核对视图，确认结果以 date_adoption/recheck 内嵌，
    # 方便只认 items 契约的调用方一次性读取。
    items = [reconcile_rotation(store, r) for r in rotations]
    pending = [item for item in items if item["status"] == "待确认"]
    resolved: list[dict[str, Any]] = []
    for r in rotations:
        if isinstance(r.get("date_adoption"), dict):
            resolved.append(
                {
                    "rotation_id": r.get("id"),
                    "轮换编号": r.get("轮换编号"),
                    "status": r.get("status"),
                    "旧证书号": r.get("旧证书号"),
                    "adoption": r.get("date_adoption"),
                    "recheck": recheck_rotation(store, r, r["date_adoption"]),
                }
            )
    return {
        "title": "轮换日期兼容待审清单",
        "rule_version": RULE_VERSION,
        "items": items,
        "pending_count": len(pending),
        "pending": pending,
        "resolved_count": len(resolved),
        "resolved": resolved,
        "pending_certificates": pending_certificates(store),
    }


def reproduce_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """纯复现入口：输入原值、采用值与规则版本，返回两边的解释与一致性。"""
    rule_version = payload.get("rule_version") or RULE_VERSION
    now = payload.get("now")
    original_raw = payload.get("original_raw")
    adopted_raw = payload.get("adopted_raw")
    original = expiry.interpret_expiry(original_raw if original_raw is not None else "", now=now, rule_version=rule_version)
    adopted = expiry.interpret_expiry(adopted_raw if adopted_raw is not None else "", now=now, rule_version=rule_version)
    return {
        "rule_version": rule_version,
        "original": original,
        "adopted": adopted,
        "same_expiry_date": original.get("expiry_date") == adopted.get("expiry_date")
        if original.get("parseable") and adopted.get("parseable")
        else None,
        "reproducible": True,  # 纯函数对相同输入必然复现；快照比对由 date-recheck 完成
    }
