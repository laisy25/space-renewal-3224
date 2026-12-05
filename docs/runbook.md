# 运维手册

## 每日检查（1 分钟）
1. `python -m app.cli stats` 看待办与 outbox 计数是否在预期量级（约 100 家会员，日均个位数到十几条）；
2. 看 `renewal_runs` 最新一条：`status=succeeded`，`tasks_created` 与当日到期量匹配；
3. 看 outbox：`dead` 必须为 0；`pending` 若持续增长说明 SOP 引擎不可用。

## 常见异常
| 现象 | 判断 | 处置 |
| --- | --- | --- |
| 运行状态 `skipped_locked` | 同刻有另一副本在跑（或上次进程卡住） | 查 `pg_locks` 中 `advisory` 锁；确认无运行后可等下一轮，不要手工删锁 |
| `tasks_created=0` 且 `leases_scanned=0` | 窗口内没有到期租约，或时区配错 | 用 `--business-date` 手工核对；确认 `RENEWAL_TIMEZONE=Asia/Shanghai` |
| `skip_reasons` 里 `renewal_renewed/declined` 多 | 正常，已续约/已确认不续约的租约被跳过 | 无需处理 |
| outbox 事件 `dead` | SOP 返回 4xx 或重试 6 次仍失败 | 看 `last_error`；修契约后续用 `POST /internal/renewal/dispatch-outbox` 补投 |
| `assignment_incomplete>0` | 租户缺会员经理/招商顾问 | 通知会员中台补分派；待办已生成不会丢，补分派后 SOP 侧改派 |
| 数据库连接失败 | `readyz` 返回 503 | 查连接串/网络/连接数上限；进程会自动重连（`pool_pre_ping`） |

## 手工补跑
```bash
# 只统计不落库
python -m app.cli generate --business-date 2026-03-02 --dry-run --trigger manual
# 正式补跑（补跑窗口默认 3 天，重复运行不会产生重复待办）
python -m app.cli generate --business-date 2026-03-02 --trigger catch_up
```
接口方式：`POST /internal/renewal/runs`，body `{"business_date":"2026-03-02","trigger":"manual"}`，
`business_date` 只允许最近 7 天到明天，防止误操作扫出大量历史待办。

## 回滚
1. 先停调度（CronJob suspend / `systemctl stop space-renewal-generate.timer`）；
2. 回滚镜像到上一版本；
3. 库表向后兼容，无需回滚迁移；确需回滚时 `alembic downgrade` 到上一版本（会删除本工单 6 张表，先导出 `renewal_tasks`）。
