# 验收对照与测试矩阵

测试库：真实 PostgreSQL 16.9（Alembic `upgrade head` 建表），时钟用 `FrozenClock` 冻结，
不依赖真实等待。完整输出见 `evidence/tests.txt`。

## 验收标准逐条对照

| 验收原文 | 用例 | 断言要点 |
| --- | --- | --- |
| 1. 到期日在 60 天后与 30 天后的租约各生成一条待办（冻结时间测试通过） | `tests/test_window.py::test_lease_expiring_in_60_days_creates_one_task`、`tests/test_window.py::test_lease_expiring_in_30_days_creates_one_task`、`tests/test_window.py::test_both_nodes_created_for_same_lease_across_two_runs` | D60/D30 各一条，`due_on` 分别为到期日-30/-7；跨两次运行同一租约得到两条不同节点待办 |
| 2. 重复运行不产生重复待办（测试通过） | `tests/test_idempotency.py::test_second_run_same_day_creates_no_duplicate`、`tests/test_idempotency.py::test_third_run_still_no_duplicate`、`tests/test_idempotency.py::test_unique_constraint_blocks_direct_duplicate_insert` | 第二次运行 `tasks_created=0/duplicates=1`，库中仍 1 条；唯一键直接拒重复插入 |
| 3. 已续约租约不生成待办（测试通过） | `tests/test_renewed.py::test_renewed_lease_creates_no_task`、`tests/test_renewed.py::test_declined_renewal_creates_no_task`、`tests/test_renewed.py::test_successor_lease_marks_original_skipped` | 已续约/已拒续/已有承接租约均不生成，`skip_reasons` 落审计 |

## 其余用例分组

| 文件 | 覆盖 |
| --- | --- |
| `tests/test_window.py` | 窗口边界（59/61 天、到期当天、已过期）、时区折算、多租约混合窗口 |
| `tests/test_idempotency.py` | 同日/多次/补跑重复、唯一键、事件不重复、按节点计数 |
| `tests/test_renewed.py` | 已续约、已拒续、承接租约、终止、软删除租约、停业/软删除租户、生成后续约不再生成 D30 |
| `tests/test_catchup.py` | 漏跑补出、关闭补跑不生成、补跑不回溯已过期节点；只覆盖最近 N 天内到点的节点（+58 天补出、+55 天不误标） |
| `tests/test_policy.py` | 节点定义、资格判定（全部跳过原因）、分派兜底与来源、金额格式化 |
| `tests/test_assignment.py` | 会员经理 + 招商顾问责任、运营主管抄送、站点顾问兜底、缺失打标不丢单 |
| `tests/test_outbox.py` | 同事务写入、契约字段、幂等键、投递成功/5xx 退避/死信/409/4xx/未到期跳过/悬挂回收/网络异常 |
| `tests/test_api.py` | 健康检查、鉴权 401、手动触发、越界业务日期 422、dry-run、按节点/租约查询、运行记录、指标 |
| `tests/test_models.py`、`tests/test_migration.py` | 统一业务列、软删除、检查约束、唯一键、迁移与 ORM 一致 |
| `tests/test_config.py` | 环境变量必填、生产令牌长度、弱令牌、时区/时间/退避校验、密钥不进日志 |
| `tests/test_lock.py` | 锁被占用时跳过且不落运行记录、运行后释放、释放后可再跑 |
| `tests/test_scheduler.py` | 常驻调度下一次执行时刻（当天/次日/跨月）与 HH:MM 解析 |
| `tests/test_cli.py` | `check`、`generate --dry-run`、`generate` 创单与退出码 |
