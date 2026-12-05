# 会员空间平台 · 到期前 60/30 天续约任务生成

工单 **S2-SPACE-009**（Stage ii 数据与权限底座 · 模块：空间与租约）。
每天扫描到期日为 60 天后与 30 天后的有效租约，各生成一条续约待办，分派给该租户的
会员经理与招商顾问、抄送运营主管，经事务性发件箱（outbox）写入 SOP 待办模块。

- 技术栈：Python 3.11+ / FastAPI / SQLAlchemy 2 / Alembic / PostgreSQL 16（本机实测 16.9）
- 不引入任何向境外发送数据的第三方 SDK；配置与密钥只从环境变量读取
- 全部测试数据为虚构企业（如「星桥贸易（虚构）」），仓库内无客户名称、无真实个人信息

## 1. 本单做了什么

| 能力 | 位置 |
| --- | --- |
| 窗口与资格判定（D60 / D30、续约/终止/软删除/停业租户过滤） | `app/domain/policy.py` |
| 生成器（逐租约事务、行锁复检、运行审计、dry-run、补跑窗口） | `app/domain/generator.py` |
| 分派（会员经理 + 招商顾问责任，运营主管抄送，顾问站点兜底） | `app/domain/policy.py` + `renewal_tasks` |
| 事务性发件箱与投递（幂等键、退避重试、死信、悬挂回收） | `app/domain/outbox.py` |
| 运行锁（PostgreSQL advisory lock，多副本只有一个生成者） | `app/domain/locks.py` |
| 定时任务（K8s CronJob / systemd timer / cron / 常驻进程） | `deploy/`、`app/scheduler.py`、`app/cli.py` |
| 表结构与迁移（6 张表、唯一键与检查约束） | `app/db/models.py`、`alembic/versions/0001_renewal_schema.py` |
| 内部接口（手动触发、待办查询、运行记录、指标、健康检查） | `app/api/routes.py`、`app/main.py` |
| S3-SOP 接口桩（本地联调，真实 HTTP 演示） | `app/stubs/sop_engine.py`、`scripts/demo_outbox_http.py` |
| 测试（112 个用例，跑在真实 PostgreSQL 16 上） | `tests/`、`evidence/tests.txt` |

## 2. 数据模型（6 张表）

| 表 | 说明 | 关键约束 |
| --- | --- | --- |
| `tenants` | 会员企业（虚构名）、会员经理、招商顾问 | 统一业务列（id/org_id/site_id/审计列/软删除） |
| `site_settings` | 站点默认运营主管与兜底招商顾问 | `unique(org_id, site_id)` |
| `leases` | 租约；`ends_on` 为最后一个日历日（含当日） | `unique(org_id, contract_no)`、日期顺序检查、金额整数分 |
| `renewal_tasks` | 续约待办（D60/D30） | **`unique(lease_id, node_code)`** 幂等兜底 |
| `outbox_events` | 待投递事件 | `unique(dedupe_key)`，状态机 pending→sending→sent/dead |
| `renewal_runs` | 每次运行的审计记录与计数 | 状态、计数、跳过原因、错误 |

金额全部为整数分（`monthly_rent_cents`、`deposit_cents`），展示时才格式化成 `¥8,866.00`。

## 3. 快速开始

```bash
# 1) 依赖
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt

# 2) 配置（复制后改成自己的库，勿提交）
cp .env.example .env

# 3) 建表
DATABASE_URL=postgresql+psycopg://user:pass@127.0.0.1:5432/space_renewal alembic upgrade head

# 4) 生成一次（dry-run 只统计不落库）
DATABASE_URL=... INTERNAL_API_TOKEN=... python -m app.cli generate --dry-run --business-date 2026-03-02
DATABASE_URL=... INTERNAL_API_TOKEN=... python -m app.cli generate --business-date 2026-03-02

# 5) 投递 outbox
DATABASE_URL=... INTERNAL_API_TOKEN=... python -m app.cli dispatch-outbox

# 6) 本地起 API（可选）
DATABASE_URL=... INTERNAL_API_TOKEN=... uvicorn app.main:create_app --factory --port 8080
```

## 4. 测试（真实 PostgreSQL 16）

```bash
# 准备测试库（本机 PG 16.9 实测通过）
createdb renewal_test
export TEST_DATABASE_URL=postgresql+psycopg://postgres@127.0.0.1:5432/renewal_test
export DATABASE_URL="$TEST_DATABASE_URL"
export PYTHONPATH=.

python -m pytest            # 112 passed
python scripts/make_evidence.py  # 重新生成 evidence/tests.txt（含数据库版本）
```

测试覆盖：冻结时间下的 60/30 天窗口与边界、重复运行幂等、并发唯一键、已续约/已拒续/
终止/软删除/停业租户跳过、补跑窗口、分派与兜底、outbox 契约与重试/死信、运行锁、
API 鉴权与查询、迁移与模型一致性、调度时刻计算、CLI 退出码。
验收对照见 `docs/test-matrix.md`，本轮评审变更见 `docs/PR-NOTES.md`。

## 5. 幂等与并发（为什么重复跑不会重复建）

1. `renewal_tasks` 上 `unique(lease_id, node_code)`：同一租约同一节点数据库层面只有一条；
2. 生成器对每个租约单独事务，插入冲突（`IntegrityError`）计入 `duplicates`，不报错、不回滚其他租约；
3. 待办与 outbox 事件同事务提交，事件 `dedupe_key` 唯一，重跑不会多出第二条事件；
4. 续约决定在租约行锁（`SELECT ... FOR UPDATE`）内复检，避免「刚标记续约又生成待办」竞态；
5. 多副本用 PostgreSQL advisory lock 互斥，拿不到锁的副本直接跳过（`status=skipped_locked`）；
6. 投递器先认领（`UPDATE ... WHERE status='pending'`）再发 HTTP，SOP 侧再用
   `Idempotency-Key=renewal:{lease_id}:{node_code}` 兜底，重复投递不会产生重复待办。

## 6. 调度

| 方式 | 文件 | 时间 |
| --- | --- | --- |
| Kubernetes CronJob | `deploy/k8s/cronjob.yaml` | 生成 02:10、补投每 15 分钟（`timeZone: Asia/Shanghai`） |
| systemd timer | `deploy/systemd/*.timer` | 02:10（`Persistent=true` 支持关机后补跑） |
| cron | `deploy/cron/space-renewal.cron` | 02:10 生成、02:12 与每 15 分钟投递 |
| 常驻进程 | `python -m app.scheduler` | 内部按配置时区计算下一次执行 |

补跑窗口 `RENEWAL_CATCH_UP_DAYS`（默认 3 天）只覆盖「节点日落在最近 N 天内」的租约：
到期日 = 业务日 + 节点天数 - 0..N。节点日超出窗口的租约不会被误标（用例
`tests/test_catchup.py::test_catch_up_does_not_tag_nodes_outside_window`）。
补跑仍由唯一键保证不重复。
`--business-date` 可手工补指定日期（接口限制最近 7 天 ~ 明天，防止误扫历史）。

## 7. 对接点（其余工单未就绪，先用桩）

| 依赖 | 本仓库处理 |
| --- | --- |
| S3-SOP 待办引擎 | `app/stubs/sop_engine.py` 桩 + `docs/outbox-contract.md` 契约；上线只改 `SOP_BASE_URL`/`SOP_API_TOKEN` |
| 会员中台（租户/会员经理） | `tenants` 表按约定字段建模，`member_manager_id` 为外部主键 |
| 招商顾问分配 | 租户字段优先、站点默认顾问兜底（`resolve_assignment`） |
| 运营主管（抄送） | `site_settings.ops_supervisor_id` |
| 统一鉴权 | 内部接口用 `X-Internal-Token`；接网关后换 mTLS/JWT，函数保留 |
| Redis | 本单不用：运行互斥用 PostgreSQL advisory lock，少一个故障点 |

细节见 `docs/integration-points.md`；运维见 `docs/runbook.md`；设计取舍见 `docs/design-notes.md`。

## 8. 配置项（全部环境变量）

`DATABASE_URL`、`INTERNAL_API_TOKEN`、`RENEWAL_TIMEZONE`、`RENEWAL_RUN_AT_LOCAL`、
`RENEWAL_CATCH_UP_DAYS`、`RENEWAL_LEASE_BATCH_SIZE`、`RENEWAL_LOCK_KEY`、
`RENEWAL_BACKFILL_WINDOW_DAYS`、`OUTBOX_MAX_ATTEMPTS`、`OUTBOX_BACKOFF_BASE_SECONDS`、
`OUTBOX_BACKOFF_MAX_SECONDS`、`OUTBOX_BATCH_SIZE`、`SOP_BASE_URL`、`SOP_TODO_PATH`、
`SOP_API_TOKEN`、`SOP_TIMEOUT_SECONDS`、`SOP_SOURCE_SYSTEM`、`LOG_LEVEL`、`LOG_FORMAT`。

启动时一次性校验（缺失/非法/过短的生产令牌/带账号密码的 SOP 地址都会拒绝启动），
`Settings.__repr__` 与 `summary()` 不输出令牌与连接串。

## 9. 范围说明

包含：生成逻辑、分派、幂等、outbox 投递与重试、迁移、调度配置、测试、接口与文档。

不含（本单预算与依赖边界外，需要时另开单）：
- S3-SOP 工作台前端与待办 UI（属 S3-SOP 工单）；
- 续约合同生成、电子签、账单与收款（属合同/财务模块）；
- 驾驶舱图表（只提供 `renewal_runs` 数据与 `/metrics`）；
- 真实短信/企微通知（本单只写 SOP 待办，通知由 SOP 引擎负责）。
