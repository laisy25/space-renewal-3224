# outbox → S3-SOP 待办接口契约

本工单不直接写 SOP 库，而是把待办转换成一个事件放入 `outbox_events`（与 `renewal_tasks` 同事务），
由投递器调用 SOP 引擎的待办写入接口。S3-SOP 尚未联调时使用 `app/stubs/sop_engine.py` 接口桩。

## 1. 请求
`POST {SOP_BASE_URL}{SOP_TODO_PATH}`，`Content-Type: application/json`

请求头：
| 头 | 说明 |
| --- | --- |
| `Authorization: Bearer <SOP_API_TOKEN>` | 服务间鉴权 |
| `Idempotency-Key` | 固定为 `renewal:{lease_id}:{node_code}`，同一租约同一节点永远是同一个值，重试不会产生重复待办 |
| `X-Source-System` | 默认 `space-platform` |

请求体（`schema_version=1.0`）：
| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `schema_version` | string | 契约版本，当前 `1.0` |
| `source_system` | string | 来源系统，固定 `space-platform` |
| `event_type` | string | 固定 `sop.todo.create` |
| `todo_id` | uuid | 等于 `renewal_tasks.id`，SOP 侧可直接作为待办主键 |
| `source_key` | string | `renewal_task:{todo_id}` |
| `idempotency_key` | string | `renewal:{lease_id}:{node_code}` |
| `title` / `description` | string | 中文标题与办理说明，含租约号、到期日、月租 |
| `priority` | string | `high`（D60）/ `urgent`（D30） |
| `status` | string | 新建固定 `pending` |
| `due_on` | date | 要求完成日：D60 = 到期日-30 天，D30 = 到期日-7 天 |
| `org_id` / `site_id` | uuid | 组织与站点 |
| `assignees` | array | `[{role: member_manager|leasing_consultant, staff_id}]` |
| `cc` | array | `[{role: ops_supervisor, staff_id}]` |
| `links` | object | 平台内租约/租户链接 |
| `metadata` | object | `lease_id`、`tenant_id`、`contract_no`、`node_code`、`ends_on`、`monthly_rent_cents`（整数分）、`currency`、`assignment_incomplete` |

## 2. 响应与重试
| 响应 | 处理 |
| --- | --- |
| `2xx` | 标记 `sent`，记录 `sent_at` |
| `409` | 视为已投递（幂等命中），标记 `sent` |
| `408` / `425` / `429` / `5xx` | 重试：`attempts+1`，`next_attempt_at = now + min(cap, base*2^(n-1)) + 抖动(0~6s)` |
| 其他 `4xx` | 直接 `dead`（契约/参数错误，重试无意义） |
| 网络异常/超时 | 按 `5xx` 处理 |
| 超过 `OUTBOX_MAX_ATTEMPTS` | 标记 `dead` 并保留 `last_error`，由运维在驾驶舱告警后人工补投 |

## 3. 事务与并发
- 待办与事件在同一事务提交；任一步失败整体回滚，不会出现「有事件没待办」或「有待办没事件」。
- 投递器先用 `UPDATE ... WHERE status='pending'` 认领（`sending`），避免多副本重复投递；
- 进程崩溃导致 `sending` 悬挂超过 300 秒，会被下一次投递回收为 `pending` 重试；
- SOP 侧仍以 `Idempotency-Key` 兜底，重复投递不会生成重复待办。
