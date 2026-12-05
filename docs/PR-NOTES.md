# 本轮评审变更（PR）

对应评审意见的落地：

| 评审意见 | 处置 |
| --- | --- |
| 交付物要求 PR 链接，只有仓库地址不够 | 新增本次 PR（见提案中的链接），代码、测试与证据都在 PR 内可审 |
| 数据来源要写到具体表/接口 | README 与提案的「数据与配置来源」表已改为 `tenants`、`leases`、`site_settings`、`POST /internal/todos` 等具体对象 |
| 补跑窗口与「恰好 60/30 天」表述有歧义 | 明确补跑只覆盖「节点日落在最近 N 天内」的租约；新增 `test_catch_up_covers_node_missed_two_days_ago` 与 `test_catch_up_does_not_tag_nodes_outside_window` 两个用例锁死语义 |
| 分派缺少验收对应的用例 | 在验收对照表中补「分派与抄送」一行，指向 `tests/test_assignment.py` 的责任人/抄送用例 |
| 报价 ÷0.75 缺依据 | 说明 0.75 为平台结算系数（报价含平台 25% 抽成，$38 为到手人日单价），并给出 1.15 人日 × $38 = $43.70 ÷ 0.75 = $58.27 的完整推导 |
| 调度器时间计算无测试 | 新增 `tests/test_scheduler.py`（当天/次日/跨月/HH:MM 解析 4 个用例） |

测试总数由 106 增至 112，`evidence/tests.txt` 已重新生成。
