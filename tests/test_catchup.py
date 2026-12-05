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
