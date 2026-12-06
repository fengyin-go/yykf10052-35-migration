#!/usr/bin/env python3
"""S11 证书有效期迁移场景的端到端验收脚本（仅用标准库）。

用法：
  # 自动拉起一个带全新临时数据库的后端，跑完整个叙述场景（含杀进程重启恢复）
  .venv/bin/python scripts/s11_http_check.py --spawn

  # 或对已经在跑的服务执行（库中需有种子 C1/C2/C3）
  .venv/bin/python scripts/s11_http_check.py --base http://127.0.0.1:8000

脚本逐句覆盖任务叙述：C1=2026-12-31、C2 无日期、迁移中断、管理员补报 C2、
轮换申请已提交、待审清单三项核对、确认采用版本与可接续资格、回查冲突、
C3 时区前后对照、录入对照、切换中断复跑、进程重启后快照与规则可复现。
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
EXPECTED_RULE = "tz-expiry-v1"
NOW_PIN = "2026-12-06T12:00:00+08:00"

FAILURES: list[str] = []
CHECKS = 0


def check(label: str, condition: bool, detail: str = "") -> None:
    global CHECKS
    CHECKS += 1
    mark = "PASS" if condition else "FAIL"
    print(f"[{mark}] {label}" + (f" — {detail}" if detail and not condition else ""))
    if not condition:
        FAILURES.append(f"{label} {detail}")


def http_json(method: str, base: str, path: str, body: dict | None = None, timeout: int = 20):
    url = base + path
    data = None
    headers = {"Content-Type": "application/json"}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, {"_raw": raw}


def get(base: str, path: str) -> dict:
    status, data = http_json("GET", base, path)
    if status != 200:
        raise AssertionError(f"GET {path} -> {status}: {data}")
    return data


def post(base: str, path: str, body: dict | None = None) -> dict:
    status, data = http_json("POST", base, path, body or {})
    if status not in (200, 201):
        raise AssertionError(f"POST {path} -> {status}: {data}")
    return data


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class ServerSpawn:
    def __init__(self, port: int, db_path: Path):
        self.port = port
        self.db_path = db_path
        self.log_path = db_path.parent / "s11-uvicorn.log"
        self.proc: subprocess.Popen | None = None

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self) -> None:
        env = os.environ.copy()
        env["WORKBENCH_DB"] = str(self.db_path)
        log_f = open(self.log_path, "ab")
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app",
             "--host", "127.0.0.1", "--port", str(self.port)],
            cwd=str(BACKEND_DIR), env=env, stdout=log_f, stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        deadline = time.time() + 40
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(f"{self.base}/api/health", timeout=2) as resp:
                    if resp.status == 200:
                        return
            except Exception:
                if self.proc.poll() is not None:
                    raise RuntimeError(f"server exited early; see {self.log_path}")
                time.sleep(0.5)
        raise RuntimeError(f"server did not become healthy; see {self.log_path}")

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            os.killpg(os.getpgid(self.proc.pid), signal.SIGTERM)
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(os.getpgid(self.proc.pid), signal.SIGKILL)

    def restart(self) -> None:
        self.stop()
        time.sleep(1)
        self.start()


def find_cert(certs: list[dict], code: str) -> dict:
    return next(r for r in certs if str(r.get("证书编号")) == code)


def run_scenario(base: str, restart_hook=None) -> None:
    print("\n== 0. 健康检查与种子 C1/C2/C3 ==")
    health = get(base, "/api/health")
    check("健康检查 ok", health.get("ok") is True, str(health))
    listed = get(base, "/api/certificate?size=200")
    certs = listed["items"]
    c1 = find_cert(certs, "C1")
    c2 = find_cert(certs, "C2")
    c3 = find_cert(certs, "C3")
    check("C1 旧有效期为 2026-12-31", c1.get("有效期至") == "2026-12-31", repr(c1.get("有效期至")))
    check("C2 旧库没填日期（保留空值）", str(c2.get("有效期至") or "") == "", repr(c2.get("有效期至")))
    check("C3 是含时区的日期文本", "T" in str(c3.get("有效期至")) and ("+" in str(c3.get("有效期至")) or "Z" in str(c3.get("有效期至"))),
          repr(c3.get("有效期至")))
    c1_id, c2_id, c3_id = c1["id"], c2["id"], c3["id"]

    print("\n== 1. 日期解释规则：C1 可比较、空日期无依据 ==")
    q = urllib.parse.urlencode({"raw": "2026-12-31", "now": NOW_PIN})
    c1_interp = get(base, f"/api/certificate/expiry/interpret?{q}")
    check("C1 解释为 interpreted 且到期日不变",
          c1_interp["status"] == "interpreted" and c1_interp["expiry_date"] == "2026-12-31",
          json.dumps(c1_interp, ensure_ascii=False)[:300])
    cmp1 = c1_interp["comparison"]
    check("C1 可用于有效期比较：2026-12-06 视角 valid、剩余 25 天",
          cmp1["comparable"] is True and cmp1["state"] == "valid" and cmp1["days_remaining"] == 25,
          str(cmp1))
    c2_interp = get(base, "/api/certificate/expiry/interpret?raw=")
    check("空日期标记 missing 且给出待核原因",
          c2_interp["status"] == "missing" and c2_interp["parseable"] is False and bool(c2_interp["reason"]),
          str(c2_interp))
    check("空日期不能冒充到期依据（comparable=False）", c2_interp["comparison"]["comparable"] is False)

    print("\n== 2. C3 时区日期前后对照（迁移前兼容入口取值） ==")
    q3 = urllib.parse.urlencode({"raw": c3["有效期至"]})
    c3_before = get(base, f"/api/certificate/expiry/interpret?{q3}")
    check("C3 迁移前兼容入口可解释", c3_before["parseable"] is True and c3_before["kind"] == "datetime",
          str(c3_before))

    print("\n== 3. 轮换人已选 C2 并提交确认（已提交的轮换申请） ==")
    rota_no = "ROTA-S11-C2-CHECK"
    created = post(base, "/api/rotate", {"values": {
        "轮换编号": rota_no, "旧证书号": "C2", "新证书号": "C2-NEW-CHECK",
        "切换时间": "2026-12-20", "负责人": "轮换人甲", "附注": "S11 场景"}})
    check("轮换登记成功", created.get("ok") is True, str(created)[:300])
    rid = created["entry"]["id"]
    submitted = post(base, f"/api/rotate/{rid}/actions", {"action": "提交确认"})
    check("提交确认后状态为待确认", submitted["entry"]["status"] == "待确认", submitted["entry"]["status"])
    basis = submitted["entry"].get("date_basis") or {}
    check("提交时冻结 C2 原日期依据（空值 v1 + 规则版本）",
          basis.get("cert_code") == "C2" and basis.get("raw") == "" and basis.get("cert_version") == 1
          and basis.get("rule_version") == EXPECTED_RULE and basis.get("interpretation", {}).get("status") == "missing",
          json.dumps(basis, ensure_ascii=False)[:400])

    review0 = get(base, "/api/rotate/pending-review")
    item0 = next((p for p in review0["pending"] if p["rotation_id"] == rid), None)
    check("轮换待审清单包含该申请", item0 is not None)
    if item0:
        check("核对项-原日期：提交快照为空", item0["original_date"]["raw"] == "")
        check("核对项-解释后日期：C2 仍 missing", item0["interpreted_date"]["status"] == "missing")
        check("核对项-仍待补证书：清单含 C2",
              any(c["证书编号"] == "C2" for c in item0["pending_certificates"]))
        check("补报前不可接续（continuable=False 且有阻断项）",
              item0["continuable"] is False and bool(item0["eligibility"]["blockers"]))

    print("\n== 4. 迁移覆盖过程中注入中断（处理完 C1 后停） ==")
    run1 = post(base, "/api/certificate/migration/run",
                {"codes": ["C1", "C2", "C3"], "interrupt_after": 1})
    check("迁移按注入点中断", run1["status"] == "interrupted", run1.get("message", ""))
    check("中断时新处理恰好 1 条（C1）", run1["run"]["newly_processed"] == 1, str(run1["run"]))
    st1 = get(base, "/api/certificate/migration/status")
    check("作业状态持久为 interrupted 且可复跑", st1["migrate_status"] == "interrupted")
    c1_view = get(base, f"/api/certificate/{c1_id}/expiry")
    check("C1 已迁移且往返同一到期日",
          c1_view["migration"]["status"] == "interpreted"
          and c1_view["migration"]["expiry_date"] == "2026-12-31"
          and c1_view["migration"]["round_trip_ok"] is True)

    print("\n== 5. 迁移窗口内管理员补报 C2 日期（新版本 v2） ==")
    report = post(base, f"/api/certificate/{c2_id}/date-report",
                  {"value": "2027-06-30", "reporter": "管理员王敏", "note": "迁移期间补报"})
    check("C2 补报成功", report.get("ok") is True, report.get("message", ""))
    re = report["entry"]
    check("C2 日期版本链为 v1(原空) + v2(补报)",
          [v["version"] for v in re["date_versions"]] == [1, 2]
          and re["date_versions"][1]["raw"] == "2027-06-30"
          and re["expiry_migration"]["version"] == 2
          and re["expiry_migration"]["status"] == "interpreted",
          json.dumps(re.get("date_versions"), ensure_ascii=False))

    print("\n== 6. 中断复跑：幂等续跑完成，C2 采用补报版本 ==")
    run2 = post(base, "/api/certificate/migration/run", {"codes": ["C1", "C2", "C3"]})
    check("复跑迁移完成", run2["status"] == "completed", run2.get("message", ""))
    st2 = get(base, "/api/certificate/migration/status")
    check("C1/C2/C3 均有当前规则迁移块（migrated=3）", st2["summary"]["migrated"] >= 3, str(st2["summary"]))
    c2_view = get(base, f"/api/certificate/{c2_id}/expiry")
    check("续跑未覆盖管理员补报：C2 仍是 v2 / 2027-06-30",
          c2_view["migration"]["version"] == 2 and c2_view["migration"]["raw"] == "2027-06-30")

    print("\n== 7. C3 前后对照：旧显示入口与新日期入口指向同一到期日 ==")
    c3_view = get(base, f"/api/certificate/{c3_id}/expiry")
    m3 = c3_view["migration"]["interpretation"]
    check("存量显示入口仍保留 C3 原始时区文本", c3_view["legacy_value"] == c3["有效期至"])
    for field in ("status", "expiry_date", "expires_at", "instant_utc"):
        check(f"C3 两入口 {field} 一致", m3.get(field) == c3_before.get(field),
              f"after={m3.get(field)} before={c3_before.get(field)}")
    check("C3 时区投影被保留（UTC 瞬间正确）",
          m3["instant_utc"] == "2026-12-31T16:00:00Z" and m3["zone_date"] == "2027-01-01",
          str({k: m3.get(k) for k in ("expires_at", "instant_utc", "zone_date")}))

    print("\n== 8. 待审清单核对结果刷新：原日期/解释后日期/待补证书 ==")
    check1 = get(base, f"/api/rotate/{rid}/date-check")
    check("原日期仍冻结为提交时的空值 v1",
          check1["original_date"]["raw"] == "" and check1["original_date"]["version"] == 1)
    check("解释后日期为补报的 2027-06-30 v2",
          check1["interpreted_date"]["expiry_date"] == "2027-06-30"
          and check1["current_date_version"] == 2)
    check("C2 不再属于仍待补证书",
          all(c["证书编号"] != "C2" for c in check1["pending_certificates"]))
    check("可接续资格通过（切换日 2026-12-20 <= 到期 2027-06-30）",
          check1["continuable"] is True and check1["eligibility"]["blockers"] == []
          and all(c["ok"] for c in check1["eligibility"]["checks"]),
          json.dumps(check1["eligibility"], ensure_ascii=False))

    print("\n== 9. 按已提交申请执行轮换确认，落采用快照 ==")
    confirmed = post(base, f"/api/rotate/{rid}/actions", {"action": "轮换确认"})
    check("轮换确认成功且状态已确认", confirmed["ok"] is True and confirmed["entry"]["status"] == "已确认",
          confirmed.get("message", ""))
    adoption = confirmed["entry"].get("date_adoption") or {}
    check("采用的 C2 日期版本 = v2", adoption.get("cert_version") == 2, str(adoption.get("cert_version")))
    check("采用值 = 补报值 2027-06-30，原日期 = 空",
          adoption.get("adopted_raw") == "2027-06-30" and adoption.get("original_raw") == "")
    check("日期解释规则随采用快照冻结", adoption.get("rule_version") == EXPECTED_RULE)
    check("确认时可接续资格为 true", adoption.get("continuable") is True)

    review1 = get(base, "/api/rotate/pending-review")
    check("确认结果反映到待审清单：离开 pending",
          all(p["rotation_id"] != rid for p in review1["pending"]))
    resolved_item = next((r for r in review1["resolved"] if r["rotation_id"] == rid), None)
    check("待审清单 resolved 区展示采用结果与回查",
          resolved_item is not None and resolved_item["recheck"]["reproduced"] is True
          and resolved_item["recheck"]["conflict"] is False)

    print("\n== 10. 已办轮换按实际采用值重查（首次无冲突） ==")
    recheck0 = get(base, f"/api/rotate/{rid}/date-recheck")
    check("采用值重算可复现且无差异",
          recheck0["has_adoption"] is True and recheck0["adopted_reproduction"]["reproducible"] is True
          and recheck0["adopted_reproduction"]["diffs"] == []
          and recheck0["original_reproduction"]["reproducible"] is True)
    check("回查当前版本与采用版本一致、无冲突",
          recheck0["reproduced"] is True and recheck0["conflict"] is False, str(recheck0.get("conflicts")))
    repro = post(base, "/api/rotate/date-reproduce",
                 {"original_raw": "", "adopted_raw": "2027-06-30", "rule_version": EXPECTED_RULE, "now": NOW_PIN})
    check("复现入口：原值 missing、采用值 2027-06-30 valid",
          repro["original"]["status"] == "missing"
          and repro["adopted"]["expiry_date"] == "2027-06-30"
          and repro["adopted"]["comparison"]["state"] == "valid")

    print("\n== 11. 录入 2026-12-31 与无日期的对照迁移 ==")
    d_a = post(base, "/api/certificate", {"values": {
        "证书编号": "S11-IN-DATE", "证书类型": "录入对照", "颁发机构": "验收CA",
        "有效期至": "2026-12-31", "负责人": "录入员", "附注": "录入A"}})
    d_b = post(base, "/api/certificate", {"values": {
        "证书编号": "S11-IN-EMPTY", "证书类型": "录入对照", "颁发机构": "验收CA",
        "有效期至": "", "负责人": "录入员", "附注": "录入B无日期"}})
    check("两条录入均登记成功", d_a.get("ok") and d_b.get("ok"), f"{d_a} {d_b}")
    id_a, id_b = d_a["entry"]["id"], d_b["entry"]["id"]
    run3 = post(base, "/api/certificate/migration/run",
                {"codes": ["S11-IN-DATE", "S11-IN-EMPTY"]})
    check("录入对照两条迁移完成", run3["status"] == "completed", run3.get("message", ""))
    va = get(base, f"/api/certificate/{id_a}/expiry")
    vb = get(base, f"/api/certificate/{id_b}/expiry")
    check("录入 2026-12-31 迁移后可用于有效期比较（comparable/valid/25天）",
          va["migration"]["status"] == "interpreted" and va["comparison"]["comparable"] is True
          and va["comparison"]["state"] == "valid" and va["comparison"]["days_remaining"] == 25,
          str(va.get("comparison")))
    check("无日期录入保留原值空串与待核原因，且无到期依据",
          vb["legacy_value"] == "" and vb["migration"]["status"] == "missing"
          and bool(vb["migration"]["reason"]) and vb["comparison"]["comparable"] is False)

    print("\n== 12. 部署切换中断与复跑 ==")
    sw1 = post(base, "/api/certificate/migration/switch", {"interrupt_after": 1})
    check("切换在 dual 步骤后中断", sw1["status"] == "interrupted" and sw1["mode"] == "dual", str(sw1))
    check("中断期间兼容解释入口仍可用", get(base, "/api/certificate/expiry/interpret?raw=2026-12-31")["status"] == "interpreted")
    sw2 = post(base, "/api/certificate/migration/switch", {})
    check("切换复跑完成 switched", sw2["status"] == "completed" and sw2["mode"] == "switched", str(sw2))

    print("\n== 13. 回查冲突：C2 再次改期到 v3，已办轮换仍钉在 v2 采用值 ==")
    rep2 = post(base, f"/api/certificate/{c2_id}/date-report",
                {"value": "2028-01-31", "reporter": "管理员王敏", "note": "复核改期"})
    check("C2 第三次版本 v3", rep2["ok"] and [v["version"] for v in rep2["entry"]["date_versions"]] == [1, 2, 3])
    rc = get(base, f"/api/rotate/{rid}/date-recheck")
    types = {c["type"] for c in rc["conflicts"]}
    check("回查检出版本/原值冲突", rc["conflict"] is True and {"version_changed", "raw_changed"} <= types,
          json.dumps(rc["conflicts"], ensure_ascii=False))
    check("已办轮换采用值不被新版本改写（仍 2027-06-30 v2）",
          rc["adopted_raw"] == "2027-06-30" and rc["adopted_version"] == 2)
    check("采用快照自身仍可复现", rc["adopted_reproduction"]["reproducible"] is True)

    print("\n== 14. 进程中断恢复：重启后原轮换、原日期、原规则均可重查复现 ==")
    if restart_hook is not None:
        restart_hook()
        st3 = get(base, "/api/certificate/migration/status")
        check("重启后迁移/切换状态持久",
              st3["migrate_status"] == "completed" and st3["switch_status"] == "completed"
              and st3["compatibility_mode"] == "switched")
        e = get(base, f"/api/rotate/{rid}")
        check("已办轮换仍为已确认且保留原提交日期依据",
              e["status"] == "已确认" and e["date_basis"]["raw"] == ""
              and e["date_basis"]["rule_version"] == EXPECTED_RULE)
        check("已办轮换仍显示原采用值与原采用规则",
              e["date_adoption"]["adopted_raw"] == "2027-06-30"
              and e["date_adoption"]["cert_version"] == 2
              and e["date_adoption"]["rule_version"] == EXPECTED_RULE)
        rc2 = get(base, f"/api/rotate/{rid}/date-recheck")
        check("重启后回查：快照可复现、当前漂移冲突仍被检出",
              rc2["reproduced"] is True and rc2["conflict"] is True
              and rc2["adopted_raw"] == "2027-06-30")
        repro2 = post(base, "/api/rotate/date-reproduce",
                      {"original_raw": e["date_basis"]["raw"],
                       "adopted_raw": e["date_adoption"]["adopted_raw"],
                       "rule_version": e["date_adoption"]["rule_version"]})
        check("重启后输入原值+采用值+规则复现同一结论",
              repro2["rule_version"] == EXPECTED_RULE
              and repro2["adopted"]["expiry_date"] == "2027-06-30")
    else:
        print("[SKIP] 非 spawn 模式，跳过进程重启恢复断言（请用 --spawn 执行完整验收）")

    print(f"\n==== 场景断言 {CHECKS} 项，失败 {len(FAILURES)} 项 ====")
    if FAILURES:
        for f in FAILURES:
            print("FAILED:", f)
        return 1
    print("全部场景断言通过 ✅")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="S11 证书有效期迁移端到端验收")
    parser.add_argument("--base", help="已运行服务地址，如 http://127.0.0.1:8000")
    parser.add_argument("--spawn", action="store_true", help="自动拉起临时后端并在结尾重启验证恢复")
    parser.add_argument("--port", type=int, default=None)
    args = parser.parse_args()

    if args.base:
        return run_scenario(args.base.rstrip("/"))

    if not args.spawn:
        parser.error("请指定 --base URL 或 --spawn")
    db_dir = Path(tempfile.mkdtemp(prefix="s11-check-"))
    db_path = db_dir / "workbench.sqlite3"
    spawn = ServerSpawn(args.port or free_port(), db_path)
    print(f"临时数据库: {db_path}")
    print(f"后端地址: {spawn.base}  日志: {spawn.log_path}")
    try:
        spawn.start()
        return run_scenario(spawn.base, restart_hook=spawn.restart)
    finally:
        spawn.stop()
        if FAILURES:
            print(f"保留现场目录以便排查: {db_dir}")
        else:
            try:
                import shutil
                shutil.rmtree(db_dir, ignore_errors=True)
            except Exception:
                pass


if __name__ == "__main__":
    sys.exit(main())
