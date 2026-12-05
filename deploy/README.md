# 部署说明

## 1. 环境变量
全部配置只从环境变量读取（见仓库根目录 `.env.example`），密钥用 Kubernetes Secret / systemd `EnvironmentFile` 注入，不写进镜像与仓库。

生产必须设置：
- `DATABASE_URL`：`postgresql+psycopg://...`，账号只需本工单 6 张表的 DML + advisory lock 权限；
- `INTERNAL_API_TOKEN`：≥32 字符随机串（内部接口鉴权）；
- `SOP_BASE_URL` / `SOP_API_TOKEN`：S3-SOP 引擎地址与令牌；
- `RENEWAL_TIMEZONE=Asia/Shanghai`、`RENEWAL_RUN_AT_LOCAL=02:10`。

## 2. 数据库迁移
```bash
DATABASE_URL=... alembic upgrade head
```
迁移只建本工单的 6 张表，不动其他模块；平台要求的 pgvector 扩展由知识库模块的迁移负责。

## 3. 三种调度方式（任选其一）
| 方式 | 文件 | 说明 |
| --- | --- | --- |
| Kubernetes CronJob | `deploy/k8s/cronjob.yaml` | 生成 02:10、补投每 15 分钟；`concurrencyPolicy: Forbid` |
| systemd timer | `deploy/systemd/*.timer` | 单机/虚拟机；`Persistent=true` 支持关机期间错过后补跑 |
| cron | `deploy/cron/space-renewal.cron` | 老环境；`CRON_TZ` 固定时区 |

常驻进程方式（可选）：`python -m app.scheduler`，内部按配置时区计算下一次执行时间，异常不退出进程。

## 4. 健康检查与指标
- `GET /healthz`：进程存活；
- `GET /readyz`：数据库连通性，异常返回 503；
- `GET /metrics`：Prometheus 文本格式计数（运行次数、创建数、重复数、outbox 投递/重试/死信）。

## 5. 发布顺序
1. 执行迁移（向后兼容，可回滚：`alembic downgrade 0001_renewal_schema` 之前的版本）；
2. 发布 API/CLI 镜像；
3. 启用 CronJob/timer；
4. 首次上线用 `python -m app.cli generate --dry-run` 核对窗口与数量，再正式跑。
