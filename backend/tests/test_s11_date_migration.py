"""S11 证书有效期迁移：纯规则单测 + 迁移/轮换核对的进程内场景测试。

端到端 HTTP（含杀进程重启）由 scripts/s11_http_check.py 覆盖；
本文件保证 ``pytest`` 下核心行为与不变量可重复验证，且全部使用临时数据库。
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from app import expiry
from app.expiry import RULE_VERSION, interpret_expiry, reproduce_interpretation
from app.migration import CertificateMigrationEngine, pending_certificates
from app import rotation_review
from app.store import Store


PIN_NOW = "2026-12-06T12:00:00+08:00"


# ---------------- 纯日期解释规则 ----------------
class TestExpiryRules:
    def test_plain_date_roundtrip_and_comparison(self):
        interp = interpret_expiry("2026-12-31", now=PIN_NOW)
        assert interp["status"] == "interpreted"
        assert interp["expiry_date"] == "2026-12-31"
        assert interp["rule_version"] == RULE_VERSION
        assert expiry.round_trip_same_date("2026-12-31")
        cmp = interp["comparison"]
        assert cmp["comparable"] is True
        assert cmp["state"] == "valid"
        assert cmp["days_remaining"] == 25

    def test_plain_date_forms_equivalent(self):
        for raw in ("2026-12-31", "2026/12/31", "2026.12.31", "2026年12月31日"):
            interp = interpret_expiry(raw, now=PIN_NOW)
            assert interp["expiry_date"] == "2026-12-31", raw
            assert interp["expires_at"] == "2026-12-31T23:59:59+08:00", raw

    def test_empty_is_missing_with_reason_and_no_basis(self):
        for raw in ("", "   ", None):
            interp = interpret_expiry(raw)
            assert interp["status"] == "missing"
            assert interp["parseable"] is False
            assert interp["expiry_date"] is None and interp["expires_at"] is None
            assert interp["reason"]
            assert interp["comparison"]["comparable"] is False

    def test_free_text_is_unparseable_and_never_fabricates_date(self):
        interp = interpret_expiry("证书管理样例1")
        assert interp["status"] == "unparseable"
        assert interp["parseable"] is False
        assert interp["expiry_date"] is None
        assert "证书管理样例1" in interp["reason"]
        assert interp["comparison"]["state"] == "unknown"

    def test_timezone_date_preserves_instant_and_projects_zone(self):
        interp = interpret_expiry("2026-12-31T16:00:00+00:00", now=PIN_NOW)
        assert interp["kind"] == "datetime"
        assert interp["expiry_date"] == "2026-12-31"  # 文本偏移所在日历日，往返不变
        assert interp["instant_utc"] == "2026-12-31T16:00:00Z"
        assert interp["zone_date"] == "2027-01-01"  # 投影到 Asia/Shanghai
        again = interpret_expiry(interp["raw"])
        assert (again["expiry_date"], again["expires_at"], again["instant_utc"]) == (
            interp["expiry_date"], interp["expires_at"], interp["instant_utc"]
        )

    def test_reproduce_matches_snapshot(self):
        interp = interpret_expiry("2027-06-30")
        result = reproduce_interpretation("2027-06-30", interp)
        assert result["reproducible"] is True and result["diffs"] == []
        drifted = reproduce_interpretation("2028-01-31", interp)
        assert drifted["reproducible"] is False and drifted["diffs"]


# ---------------- 迁移 + 轮换场景（临时库） ----------------
@pytest.fixture()
def store(tmp_path: Path) -> Store:
    db = Store(tmp_path / "s11-pytest.sqlite3")
    return db


@pytest.fixture()
def engine(store: Store) -> CertificateMigrationEngine:
    return CertificateMigrationEngine(store)


def _rotation_row(rid: int = 901, code: str = "C2") -> dict:
    return {
        "id": rid,
        "status": "待确认",
        "pending": True,
        "abnormal": False,
        "轮换编号": f"ROTA-TEST-{rid}",
        "旧证书号": code,
        "新证书号": "C2-NEW-TEST",
        "切换时间": "2026-12-20",
        "负责人": "轮换人",
        "附注": "pytest 场景",
    }


class TestMigrationRotationScenario:
    def test_seed_scenario_fixtures(self, store: Store):
        codes = {r["证书编号"]: r for r in store.rows("certificate")}
        assert codes["C1"]["有效期至"] == "2026-12-31"
        assert codes["C2"]["有效期至"] == ""
        assert "T" in codes["C3"]["有效期至"] and "+" in codes["C3"]["有效期至"]

    def test_interrupt_resume_supplement_and_rotation_adoption(self, store: Store, engine: CertificateMigrationEngine):
        c2 = next(r for r in store.rows("certificate") if r["证书编号"] == "C2")
        c1 = next(r for r in store.rows("certificate") if r["证书编号"] == "C1")
        c3 = next(r for r in store.rows("certificate") if r["证书编号"] == "C3")

        # 轮换申请先于补报提交：冻结空日期依据
        rotation = _rotation_row()
        with store.edit("rotate"):
            rows = store.rows("rotate")
            rows.append(rotation)
            rotation_ref = next(r for r in rows if r["id"] == 901)
            rotation_review.handle_rotation_action(store, rotation_ref, "提交确认")
        submitted = store.find("rotate", 901)
        assert submitted["date_basis"]["raw"] == ""
        assert submitted["date_basis"]["cert_version"] == 1
        assert submitted["date_basis"]["rule_version"] == RULE_VERSION

        # 迁移中断在 C1 之后
        r1 = engine.run(codes=["C1", "C2", "C3"], interrupt_after=1)
        assert r1["status"] == "interrupted"
        assert engine.state()["migrate_status"] == "interrupted"
        c1_after = store.find("certificate", c1["id"])
        assert c1_after["expiry_migration"]["status"] == "interpreted"
        assert c1_after["expiry_migration"]["expiry_date"] == "2026-12-31"

        # 待审清单：C2 仍待补、不可接续
        review0 = rotation_review.reconcile_rotation(store, store.find("rotate", 901))
        assert review0["pending_supplement"] is True
        assert review0["continuable"] is False
        assert any(c["证书编号"] == "C2" for c in review0["pending_certificates"])

        # 管理员补报 C2 v2
        updated, msg = engine.report_date(c2["id"], "2027-06-30", reporter="管理员")
        assert updated is not None and "v2" in msg
        assert [v["version"] for v in updated["date_versions"]] == [1, 2]

        # 复跑续跑完成，且不覆盖补报块
        r2 = engine.run(codes=["C1", "C2", "C3"])
        assert r2["status"] == "completed"
        c2_after = store.find("certificate", c2["id"])
        assert c2_after["expiry_migration"]["version"] == 2
        assert c2_after["expiry_migration"]["raw"] == "2027-06-30"

        # C3 前后对照一致
        c3_before = interpret_expiry(c3["有效期至"])
        c3_after = store.find("certificate", c3["id"])
        m3 = c3_after["expiry_migration"]["interpretation"]
        assert (m3["expiry_date"], m3["expires_at"], m3["instant_utc"]) == (
            c3_before["expiry_date"], c3_before["expires_at"], c3_before["instant_utc"]
        )

        # 核对通过后确认轮换，落采用快照
        with store.edit("rotate"):
            rot = store.find("rotate", 901)
            rot["status"] = "已确认"
            rotation_review.handle_rotation_action(store, rot, "轮换确认")
        done = store.find("rotate", 901)
        adoption = done["date_adoption"]
        assert adoption["cert_version"] == 2
        assert adoption["original_raw"] == ""
        assert adoption["adopted_raw"] == "2027-06-30"
        assert adoption["rule_version"] == RULE_VERSION
        assert adoption["continuable"] is True

        # 回查可复现、无冲突
        recheck = rotation_review.recheck_rotation(store, done)
        assert recheck["reproduced"] is True and recheck["conflict"] is False

        # C2 再改期 v3 → 回查冲突，但采用快照不变
        engine.report_date(c2["id"], "2028-01-31")
        recheck2 = rotation_review.recheck_rotation(store, store.find("rotate", 901))
        assert recheck2["conflict"] is True
        assert {c["type"] for c in recheck2["conflicts"]} >= {"version_changed", "raw_changed"}
        assert recheck2["adopted_raw"] == "2027-06-30"
        assert recheck2["adopted_version"] == 2

        # 切换中断 + 复跑
        s1 = engine.switch(interrupt_after=1)
        assert s1["status"] == "interrupted" and engine.state()["compatibility_mode"] == "dual"
        s2 = engine.switch()
        assert s2["status"] == "completed" and engine.state()["compatibility_mode"] == "switched"

        # 待审清单结构
        board = rotation_review.pending_review_list(store)
        assert board["pending_count"] >= 1  # 种子 ROTA-0002 仍待确认
        assert any(r["rotation_id"] == 901 for r in board["resolved"])

    def test_unparseable_legacy_certs_keep_raw_and_stay_pending(self, store: Store, engine: CertificateMigrationEngine):
        engine.run()  # 全量迁移（含占位样例文本）
        pending = pending_certificates(store)
        codes = {p["证书编号"] for p in pending}
        assert {"CERT-0001", "CERT-0002", "CERT-0003", "C2"} <= codes
        # 占位旧值原样保留在证书行
        c1sample = next(r for r in store.rows("certificate") if r["证书编号"] == "CERT-0001")
        assert c1sample["有效期至"] == "证书管理样例1"
        assert c1sample["expiry_migration"]["status"] == "unparseable"

    def test_report_rejects_unparseable_value(self, store: Store, engine: CertificateMigrationEngine):
        c2 = next(r for r in store.rows("certificate") if r["证书编号"] == "C2")
        row, msg = engine.report_date(c2["id"], "还没想好日期")
        assert row is None and "无法" in msg


def test_openapi_exposes_compatibility_routes():
    """新路由必须挂到应用上（防止路由顺序/注册回退）。"""
    os.environ.setdefault("WORKBENCH_DB", "/tmp/s11-pytest-openapi.sqlite3")
    from app.main import app

    paths = set(app.openapi()["paths"].keys())
    for expected in (
        "/api/certificate/migration/status",
        "/api/certificate/migration/run",
        "/api/certificate/migration/switch",
        "/api/certificate/expiry/interpret",
        "/api/certificate/{cert_id}/expiry",
        "/api/certificate/{cert_id}/date-report",
        "/api/rotate/pending-review",
        "/api/rotate/date-reproduce",
        "/api/rotate/{rotation_id}/date-check",
        "/api/rotate/{rotation_id}/date-recheck",
    ):
        assert expected in paths, expected
