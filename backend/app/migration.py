"""证书有效期自由文本 → 时区日期的迁移引擎。

设计要点（对应验收场景）：

* 每条证书的旧值始终保留在 ``有效期至`` 字段（存量显示兼容入口原样读取）；
  迁移解释结果写入 ``expiry_migration`` 块，补报历史写入 ``date_versions``。
* 迁移进度逐条落库（``Store.save_module``），作业断点写入 ``app_meta``；
  注入中断后进程内状态为 ``interrupted``，重跑幂等续跑（已按当前规则迁移的跳过）。
* 部署切换分两个可持久化步骤（dual → switched），同样支持中断与复跑。
* 无法确认的日期只保留原值与待核原因，不产生任何日期依据。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from app import expiry
from app.expiry import DEFAULT_TIMEZONE, RULE_VERSION
from app.store import Store, store as default_store

META_KEY = "certificate_date_migration_v1"
BLOCK_SCHEMA = "cert-expiry-migration/v1"


def now_ts() -> str:
    return datetime.now(ZoneInfo(DEFAULT_TIMEZONE)).isoformat(timespec="seconds")


def cert_code(row: dict[str, Any]) -> str:
    return str(row.get("证书编号") or "").strip()


def find_certificate(store: Store, code: str | None) -> dict[str, Any] | None:
    """按证书编号精确查找，找不到再做大小写不敏感兜底。"""
    code = (code or "").strip()
    if not code:
        return None
    rows = store.rows("certificate")
    for row in rows:
        if cert_code(row) == code:
            return row
    folded = code.casefold()
    for row in rows:
        if cert_code(row).casefold() == folded:
            return row
    return None


def current_date_version(row: dict[str, Any]) -> int:
    versions = row.get("date_versions")
    if isinstance(versions, list) and versions:
        try:
            return max(int(v.get("version", 1)) for v in versions if isinstance(v, dict))
        except (TypeError, ValueError):
            return len(versions)
    return 1


def ensure_date_versions(row: dict[str, Any]) -> list[dict[str, Any]]:
    versions = row.get("date_versions")
    if not isinstance(versions, list) or not versions:
        row["date_versions"] = [
            {
                "version": 1,
                "source": "legacy",
                "raw": str(row.get("有效期至") or ""),
                "recorded_at": now_ts(),
                "note": "旧数据库原值",
            }
        ]
    return row["date_versions"]


def build_expiry_block(row: dict[str, Any], *, source: str | None = None) -> dict[str, Any]:
    """根据证书当前 ``有效期至`` 构造迁移块（解释结果内嵌，便于快照与回查）。"""
    raw = str(row.get("有效期至") or "")
    interpretation = expiry.interpret_expiry(raw)
    version = current_date_version(row)
    if source is None:
        versions = row.get("date_versions") if isinstance(row.get("date_versions"), list) else []
        source = "admin_supplement" if any(
            isinstance(v, dict) and v.get("source") == "admin_supplement" for v in versions
        ) else "legacy"
    return {
        "schema": BLOCK_SCHEMA,
        "rule_version": RULE_VERSION,
        "tz": DEFAULT_TIMEZONE,
        "migrated_at": now_ts(),
        "raw": raw,
        "version": version,
        "source": source,
        "status": interpretation["status"],
        "parseable": interpretation["parseable"],
        "expiry_date": interpretation["expiry_date"],
        "zone_date": interpretation["zone_date"],
        "expires_at": interpretation["expires_at"],
        "instant_utc": interpretation["instant_utc"],
        "offset": interpretation["offset"],
        "reason": interpretation["reason"],
        "round_trip_ok": (not interpretation["parseable"])
        or expiry.round_trip_same_date(raw),
        "interpretation": interpretation,
    }


def pending_certificates(store: Store, rows: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """仍待补/待核日期的证书：缺日期或旧文本无法按规则解析。"""
    rows = rows if rows is not None else store.rows("certificate")
    pending: list[dict[str, Any]] = []
    for row in rows:
        block = row.get("expiry_migration")
        if isinstance(block, dict) and block.get("schema") == BLOCK_SCHEMA:
            interp = block.get("interpretation") or expiry.interpret_expiry(block.get("raw"))
            raw = block.get("raw", row.get("有效期至", ""))
            version = block.get("version", current_date_version(row))
        else:
            raw = str(row.get("有效期至") or "")
            interp = expiry.interpret_expiry(raw)
            version = current_date_version(row)
        if not interp.get("parseable"):
            pending.append(
                {
                    "id": row.get("id"),
                    "证书编号": cert_code(row),
                    "有效期至": raw,
                    "status": interp.get("status"),
                    "pending_reason": interp.get("reason"),
                    "date_version": version,
                }
            )
    return pending


class CertificateMigrationEngine:
    """证书日期迁移的用例编排；所有进度都落在 SQLite，可跨进程恢复。"""

    def __init__(self, store: Store | None = None):
        self.store = store if store is not None else default_store

    # ---------- 作业状态 ----------
    def state(self) -> dict[str, Any]:
        doc = self.store.meta_get(META_KEY)
        if not isinstance(doc, dict):
            doc = {
                "rule_version": RULE_VERSION,
                "tz": DEFAULT_TIMEZONE,
                "migrate_status": "not_started",  # not_started|running|interrupted|completed
                "switch_status": "not_started",   # not_started|running|interrupted|completed
                "compatibility_mode": "legacy",   # legacy|dual|switched
                "processed_ids": [],
                "runs": [],
                "created_at": now_ts(),
                "updated_at": now_ts(),
            }
        doc.setdefault("rule_version", RULE_VERSION)
        doc.setdefault("runs", [])
        doc.setdefault("processed_ids", [])
        return doc

    def _save_state(self, doc: dict[str, Any]) -> None:
        doc["updated_at"] = now_ts()
        self.store.meta_set(META_KEY, doc)

    def summary(self, rows: list[dict[str, Any]] | None = None) -> dict[str, int]:
        rows = rows if rows is not None else self.store.rows("certificate")
        counts = {"total": len(rows), "interpreted": 0, "missing": 0, "unparseable": 0, "migrated": 0}
        for row in rows:
            block = row.get("expiry_migration")
            status = block.get("status") if isinstance(block, dict) else None
            if status not in ("interpreted", "missing", "unparseable"):
                status = expiry.interpret_expiry(row.get("有效期至")).get("status")
            counts[status] = counts.get(status, 0) + 1
            if isinstance(block, dict) and block.get("rule_version") == RULE_VERSION:
                counts["migrated"] += 1
        return counts

    def status(self) -> dict[str, Any]:
        doc = self.state()
        rows = list(self.store.rows("certificate"))
        return {
            **doc,
            "rule_version": RULE_VERSION,
            "tz": DEFAULT_TIMEZONE,
            "certificate_count": len(rows),
            "summary": self.summary(rows),
            "pending_certificates": pending_certificates(self.store, rows),
            "compatibility": {
                "legacy_display_entry": "GET /api/certificate（原样返回 有效期至）",
                "legacy_rotation_call": "GET /api/rotate/{id}/date-check",
                "timezone_date_entry": "GET /api/certificate/{id}/expiry",
                "interpret_rule_entry": "GET /api/certificate/expiry/interpret",
            },
        }

    # ---------- 迁移执行（可中断、可复跑） ----------
    def run(
        self,
        *,
        codes: list[str] | None = None,
        interrupt_after: int | None = None,
    ) -> dict[str, Any]:
        doc = self.state()
        doc["migrate_status"] = "running"
        wanted = {str(c).strip() for c in codes if str(c).strip()} if codes else None
        run_record: dict[str, Any] = {
            "run_id": f"migrate-run-{len(doc['runs']) + 1}",
            "kind": "migrate",
            "started_at": now_ts(),
            "codes": sorted(wanted) if wanted else "ALL",
            "interrupt_after": interrupt_after,
            "processed": [],
            "newly_processed": 0,
            "status": "running",
        }
        doc["runs"].append(run_record)
        self._save_state(doc)

        rows = list(self.store.rows("certificate"))
        targets = [r for r in rows if wanted is None or cert_code(r) in wanted]
        newly = 0
        interrupted = False
        for row in targets:
            rid = row.get("id")
            block = row.get("expiry_migration")
            if (
                isinstance(block, dict)
                and block.get("schema") == BLOCK_SCHEMA
                and block.get("rule_version") == RULE_VERSION
            ):
                # 已按当前规则迁移：幂等跳过，不覆盖管理员补报产生的版本。
                run_record["processed"].append(rid)
                continue
            ensure_date_versions(row)
            row["expiry_migration"] = build_expiry_block(row)
            self.store.save_module("certificate", rows)
            if rid not in doc["processed_ids"]:
                doc["processed_ids"].append(rid)
            run_record["processed"].append(rid)
            newly += 1
            run_record["newly_processed"] = newly
            self._save_state(doc)
            if interrupt_after is not None and newly >= int(interrupt_after):
                interrupted = True
                break

        run_record["finished_at"] = now_ts()
        if interrupted:
            doc["migrate_status"] = "interrupted"
            run_record["status"] = "interrupted"
            self._save_state(doc)
            return {
                "ok": True,
                "status": "interrupted",
                "message": f"迁移在新处理 {newly} 条证书后按注入中断点停止，进度与断点已持久化，复跑将幂等续跑",
                "run": run_record,
                "job": self.status(),
            }

        doc["migrate_status"] = "completed"
        run_record["status"] = "completed"
        self._save_state(doc)
        return {
            "ok": True,
            "status": "completed",
            "message": f"证书有效期迁移完成：本次新迁移 {newly} 条，已迁移记录幂等跳过",
            "run": run_record,
            "job": self.status(),
        }

    # ---------- 部署切换（两步、可中断复跑，兼容入口始终保留） ----------
    def switch(self, *, interrupt_after: int | None = None) -> dict[str, Any]:
        doc = self.state()
        doc["switch_status"] = "running"
        doc["switch_started_at"] = now_ts()
        doc["compatibility_mode"] = "dual"  # 第一步：新旧入口并存
        self._save_state(doc)

        if interrupt_after is not None and int(interrupt_after) >= 1:
            doc["switch_status"] = "interrupted"
            doc["switch_interrupted_at"] = now_ts()
            self._save_state(doc)
            return {
                "ok": True,
                "status": "interrupted",
                "message": "部署切换在“新旧入口并存”步骤后中断；兼容入口仍可用，复跑切换将完成 cutover",
                "mode": doc["compatibility_mode"],
                "job": self.status(),
            }

        doc["compatibility_mode"] = "switched"  # 第二步：切换完成，兼容入口按约定保留
        doc["switch_status"] = "completed"
        doc["switched_at"] = now_ts()
        self._save_state(doc)
        return {
            "ok": True,
            "status": "completed",
            "message": "部署切换完成：新日期入口生效，存量显示与轮换策略兼容入口继续可用",
            "mode": doc["compatibility_mode"],
            "job": self.status(),
        }

    # ---------- 管理员补报 ----------
    def report_date(
        self,
        cert_id: int,
        value: str,
        *,
        reporter: str | None = None,
        note: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        rows = list(self.store.rows("certificate"))
        row = next((r for r in rows if int(r.get("id", -1)) == int(cert_id)), None)
        if row is None:
            return None, f"证书 {cert_id} 不存在或已归档"
        text = str(value if value is not None else "").strip()
        if not text:
            return None, "补报的有效期不能为空"
        interp = expiry.interpret_expiry(text)
        if not interp["parseable"]:
            return None, f"补报值「{text}」无法按时区规则解析为日期，请使用 YYYY-MM-DD 或带时区偏移的 ISO 日期时间"

        versions = ensure_date_versions(row)
        new_version = max(int(v.get("version", 1)) for v in versions) + 1
        versions.append(
            {
                "version": new_version,
                "source": "admin_supplement",
                "raw": text,
                "reported_by": reporter or "管理员",
                "note": note or "",
                "reported_at": now_ts(),
            }
        )
        row["有效期至"] = text  # 存量显示列同步为补报值；历史版本在 date_versions 中留痕
        row["expiry_migration"] = build_expiry_block(row, source="admin_supplement")
        row["date_report"] = {
            "latest_version": new_version,
            "reported_by": reporter or "管理员",
            "reported_at": now_ts(),
            "note": note or "",
        }
        self.store.save_module("certificate", rows)
        return row, f"证书 {cert_code(row)} 已补报有效期 {text}（日期版本 v{new_version}）"

    def expiry_view(self, cert_id: int) -> dict[str, Any] | None:
        row = self.store.find("certificate", cert_id)
        if row is None:
            return None
        block = row.get("expiry_migration")
        if not (isinstance(block, dict) and block.get("schema") == BLOCK_SCHEMA):
            block = build_expiry_block(row)
        return {
            "id": row.get("id"),
            "证书编号": cert_code(row),
            "legacy_field": "有效期至",
            "legacy_value": str(row.get("有效期至") or ""),
            "versions": row.get("date_versions", []),
            "migration": block,
            "comparison": block.get("interpretation", {}).get("comparison")
            or expiry.compare_expiry(block.get("interpretation", {})),
        }


engine = CertificateMigrationEngine()
