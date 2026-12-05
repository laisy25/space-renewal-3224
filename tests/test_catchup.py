"""补跑窗口：定时任务漏跑一天后仍能补出待办，且不重复。"""
from __future__ import annotations

from datetime import date

from tests.support import list_tasks


def test_catch_up_covers_missed_days(seed, make_generator, clock, factory):
    tenant = seed.tenant()
    seed.lease(tenant, ends_on=date(2026, 5, 1))
    generator = make_generator(catch_up_days=2)

    clock.advance(days=1)  # 03-02 漏跑，03-03 才跑

    summary = generator.run()

    assert summary.tasks_created == 1
    assert list_tasks(factory)[0].node_code == "D60"
    assert list_tasks(factory)[0].business_date == date(2026, 3, 3)


def test_catch_up_disabled_creates_nothing_for_missed_day(seed, generator, clock, factory):
    tenant = seed.tenant()
    seed.lease(tenant, ends_on=date(2026, 5, 1))

    clock.advance(days=1)

    summary = generator.run()

    assert summary.tasks_created == 0
    assert list_tasks(factory) == []


def test_catch_up_never_targets_past_business_date(seed, make_generator, factory):
    """catch_up 再大也不会把「已过期节点」当成新窗口。"""
    tenant = seed.tenant()
    seed.lease(tenant, ends_on=date(2026, 3, 1))
    generator = make_generator(catch_up_days=14)

    summary = generator.run()

    assert summary.tasks_created == 0


def test_catch_up_covers_node_missed_two_days_ago(seed, make_generator, factory):
    """补跑窗口只覆盖「节点日落在最近 N 天」的租约：到期日 +58 天的租约，
    其 D60 节点日（03-02）已过 2 天，在 3 天补跑窗口内，应补出 1 条。"""
    tenant = seed.tenant()
    seed.lease(tenant, ends_on=date(2026, 4, 29))  # 业务日 + 58 天
    generator = make_generator(catch_up_days=3)

    summary = generator.run()

    assert summary.tasks_created == 1
    assert list_tasks(factory)[0].node_code == "D60"
    assert list_tasks(factory)[0].due_on == date(2026, 3, 30)


def test_catch_up_does_not_tag_nodes_outside_window(seed, make_generator, factory):
    """到期日 +55 天的租约，其 D60 节点日是 5 天前，超出 3 天补跑窗口，不得误标 D60。"""
    tenant = seed.tenant()
    seed.lease(tenant, ends_on=date(2026, 4, 26))  # 业务日 + 55 天
    generator = make_generator(catch_up_days=3)

    summary = generator.run()

    assert summary.tasks_created == 0
    assert list_tasks(factory) == []
