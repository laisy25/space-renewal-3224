# 对接点与桩说明

| 依赖 | 状态 | 本仓库处理 | 联调时要改的地方 |
| --- | --- | --- | --- |
| S3-SOP 待办引擎 | 未就绪 | `app/stubs/sop_engine.py` 接口桩 + `docs/outbox-contract.md` 契约 | 只改 `SOP_BASE_URL` / `SOP_TODO_PATH` / `SOP_API_TOKEN`，无需改业务代码 |
| 会员中台（租户、会员经理） | 未就绪 | `tenants` 表按约定字段本地建模；`member_manager_id` 外部主键 | 接中台后改为通过中台 API 或视图同步；字段名保持一致 |
| 招商顾问分配 | 未就绪 | 租户字段优先，站点默认顾问兜底（`site_settings.default_leasing_consultant_id`） | 接入招商分配规则后替换 `resolve_assignment` |
| 运营主管（抄送） | 未就绪 | `site_settings.ops_supervisor_id` | 接组织架构后改为按站点查询 |
| 合同/租约主数据 | 未就绪 | `leases` 表按统一列约定建模 | 接合同系统后改为同步/视图 |
| 统一鉴权 | 未就绪 | 内部接口用 `X-Internal-Token` 共享令牌 | 接入平台网关后改为 mTLS/JWT，保留 `require_internal_token` 作为兜底 |
| Redis | 平台已具备 | 本工单不用 Redis：运行互斥用 PostgreSQL advisory lock，避免多一个故障点 | 若平台要求统一用 Redis 分布式锁，替换 `app/domain/locks.py` 的 `build_lock` |

## 数据最小化
- 只用虚构企业名（如「星桥贸易（虚构）」）与随机 UUID；
- 不存联系人手机号、身份证等个人信息，`tenants` 只有业务主键与分派主键；
- 日志只打印租约号、节点、计数，不打印姓名与金额明细。
