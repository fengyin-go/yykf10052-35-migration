# 签名网关

接收签名请求并按证书类型分配签名通道，核验签名结果、记录操作审计和证书轮换。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 证书管理 | `certificate` | 证书 | 证书编号、证书类型、颁发机构 |
| 签名通道 | `channel` | 通道 | 通道编号、通道类型、当前负载 |
| 签名请求 | `request` | 签名请求 | 请求编号、请求摘要、请求时间 |
| 签名结果 | `result` | 签名结果 | 结果编号、签名值、签名时间 |
| 轮换策略 | `rotate` | 轮换 | 轮换编号、旧证书号、新证书号 |
| 审计记录 | `audit` | 审计 | 审计编号、操作时间、操作类型 |
| 证书吊销 | `revoke` | 吊销 | 吊销编号、证书编号、吊销原因 |
| 签名策略 | `policy` | 策略 | 策略名称、算法类型、密钥长度 |
| 频率限制 | `throttle` | 频率 | 限制编号、请求上限、时间窗口 |
| 时间戳服务 | `timestamp` | 时间戳 | 时间戳编号、签章时间、时间戳令牌 |
| 批量签名 | `batch_sign` | 批量签名 | 批次编号、待签数量、完成数量 |
| 证书链 | `chain` | 证书链 | 链编号、根证书号、中间证书 |
| 在线验证 | `ocsp` | 在线验证 | 验证编号、证书编号、验证时间 |
| 加密机状态 | `hsm` | 加密机 | 设备编号、运行状态、密钥槽数 |
| 密钥备份 | `backup` | 密钥备份 | 备份编号、备份日期、备份方式 |
| 租户隔离 | `tenant` | 租户 | 租户编号、租户名称、签章额度 |
| 异常告警 | `alert` | 告警 | 告警编号、告警类型、告警时间 |
| 批量签章 | `batch` | 批量签章 | 批次编号、任务数量、完成条数 |
| 链上存证 | `notarize` | 存证 | 存证编号、交易哈希、存证时间 |
| 额度管理 | `limit` | 额度 | 额度编号、日剩余量、月剩余量 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 证书有效期迁移（S11）

证书管理旧库的「有效期至」原为自由文本，现已迁移为**可按时区解释的日期**，
并在部署切换后保留两类兼容入口：存量显示仍读证书行内的 `有效期至` 原始文本，
轮换策略调用统一走 `app/expiry.py` 的同一套解释规则。

- 解释规则版本：`tz-expiry-v1`（时区由 `CERT_EXPIRY_TZ` 配置，缺省 `Asia/Shanghai`）。
  - `YYYY-MM-DD`（兼容 `/`、`.`、中文年月日）视为解释时区整日，到期边界为当日 `23:59:59`，
    文本日期即 `expiry_date`，往返不变；
  - 带偏移的 ISO 日期时间（`...Z` / `±HH:MM`）保留绝对瞬间，同时给出文本偏移日
    `expiry_date` 与默认时区投影日 `zone_date`、`instant_utc`；
  - 空值为 `missing`，无法识别的文本为 `unparseable`：**只保留原值与待核原因，
    不产生任何日期依据**。
- 种子场景证书：`C1=2026-12-31`、`C2=""`（迁移期间由管理员补报）、
  `C3=2026-12-31T16:00:00+00:00`（含时区，两入口指向同一瞬间）。
- 迁移引擎 `app/migration.py`：逐条落库、断点存 `app_meta`，支持
  `interrupt_after` 注入中断与幂等复跑；管理员补报追加 `date_versions`
  （v1 旧值 → v2 补报…），不覆盖历史。部署切换分 `dual → switched` 两步，可中断复跑，
  兼容入口全程不关闭。
- 轮换核对 `app/rotation_review.py`：`提交确认` 冻结 `date_basis`（原日期+规则版本），
  `轮换确认` 落不可变 `date_adoption`（实际采用版本/值/规则+可接续资格）；
  回查比对采用快照与证书当前版本，检出 `version_changed` / `raw_changed` 冲突。

专用接口（均在 `/api` 下，路由优先于通用 `/{module}/{id}` 分派）：

| 方法与路径 | 用途 |
| --- | --- |
| `GET /api/certificate/migration/status` | 迁移/切换状态、规则版本、计数、待补证书 |
| `POST /api/certificate/migration/run` | 执行/断点续跑，body `{codes?, interrupt_after?}` |
| `POST /api/certificate/migration/switch` | 部署切换/复跑，body `{interrupt_after?}` |
| `GET/POST /api/certificate/expiry/interpret` | 纯解释兼容入口（旧显示与轮换共用） |
| `GET /api/certificate/date-pending` | 仍待补/待核日期证书 |
| `GET /api/certificate/{id}/expiry` | 单证书旧值、版本链、迁移解释视图 |
| `POST /api/certificate/{id}/date-report` | 管理员补报日期（追加版本） |
| `GET /api/rotate/pending-review` | 轮换待审清单（原日期/解释后日期/待补证书/采用结果） |
| `GET /api/rotate/{id}/date-check` | 单条轮换日期兼容核对 |
| `GET /api/rotate/{id}/date-recheck` | 已办轮换按采用值回查（可复现+冲突） |
| `POST /api/rotate/date-reproduce` | 输入原值/采用值/规则的纯复现 |

前端入口：侧边栏「证书日期迁移」(`/certificate-migration`) 与
「轮换日期核对」(`/rotate-review`)。

验收与自测：

```bash
cd backend
.venv/bin/python -m pytest tests/ -q            # 含 tests/test_s11_date_migration.py
.venv/bin/python scripts/s11_http_check.py --spawn   # 62 项端到端断言（含杀进程重启恢复）
# 或对已运行服务：.venv/bin/python scripts/s11_http_check.py --base http://127.0.0.1:8000
```
