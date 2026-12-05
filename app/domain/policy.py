"""续约窗口策略与分派规则：纯函数，方便单测与评审。

窗口定义沿用业务口径：
- D60：到期日前 60 天，做续约意向摸排与方案准备；
- D30：到期日前 30 天，做最终确认（续签/退租）并落合同。
任务生成日 = 到期日 - 节点天数；任务要求完成日 = 到期日 - follow_up_days。
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass

from app.db.models import Lease, SiteSettings, Tenant


@dataclass(frozen=True)
class RenewalNode:
    code: str
    days: int
    follow_up_days: int
    priority: str
    title_template: str
    description_template: str

    def title(self, *, tenant_name: str, contract_no: str) -> str:
        return self.title_template.format(tenant=tenant_name, contract=contract_no)

    def description(self, *, tenant_name: str, contract_no: str, ends_on: str, rent_display: str) -> str:
        return self.description_template.format(
            tenant=tenant_name, contract=contract_no, ends_on=ends_on, rent=rent_display
        )


DEFAULT_NODES: tuple[RenewalNode, ...] = (
    RenewalNode(
        code="D60",
        days=60,
        follow_up_days=30,
        priority="high",
        title_template="续约评估（到期前 60 天）：{tenant} · {contract}",
        description_template=(
            "会员企业 {tenant} 的租约 {contract} 将于 {ends_on} 到期，当前月租 {rent}。"
            "请在到期前 30 天完成续约意向确认：经营状况回访、续约方案与报价、是否需要调整面积。"
        ),
    ),
    RenewalNode(
        code="D30",
        days=30,
        follow_up_days=7,
        priority="urgent",
        title_template="续约确认（到期前 30 天）：{tenant} · {contract}",
        description_template=(
            "会员企业 {tenant} 的租约 {contract} 将于 {ends_on} 到期，当前月租 {rent}。"
            "请在本周内确认续签或退租，锁定续签合同与付款安排；确认不续约的需同步退租交接计划。"
        ),
    ),
)

NODES_BY_CODE: dict[str, RenewalNode] = {node.code: node for node in DEFAULT_NODES}

# 跳过原因：日志、运行记录与测试断言共用同一套码值。
SKIP_REASON_LABELS: dict[str, str] = {
    "lease_missing": "租约不存在或已物理删除",
    "lease_deleted": "租约已软删除",
    "lease_not_active": "租约状态不是 active（已终止/已到期）",
    "lease_expired": "租约到期日早于业务日期",
    "renewal_renewed": "租约已续约",
    "renewal_declined": "租约已确认不续约",
    "successor_lease": "已存在承接的新租约",
    "tenant_missing": "租户不存在",
    "tenant_deleted": "租户已软删除",
    "tenant_inactive": "租户状态不是 active（停业/归档）",
}


@dataclass(frozen=True)
class Eligibility:
    eligible: bool
    reasons: tuple[str, ...]

    def as_dict(self) -> dict:
        return {"eligible": self.eligible, "reasons": list(self.reasons)}


def evaluate_lease(
    lease: Lease | None,
    tenant: Tenant | None,
    *,
    business_date,
) -> Eligibility:
    """判断租约在该业务日期是否应生成续约待办。返回全部不满足的原因。"""
    reasons: list[str] = []
    if lease is None:
        return Eligibility(False, ("lease_missing",))
    if lease.deleted_at is not None:
        reasons.append("lease_deleted")
    if lease.status != "active":
        reasons.append("lease_not_active")
    if lease.ends_on is not None and lease.ends_on < business_date:
        reasons.append("lease_expired")
    if lease.renewal_decision == "renewed":
        reasons.append("renewal_renewed")
    elif lease.renewal_decision == "declined":
        reasons.append("renewal_declined")
    if lease.renewed_into_lease_id is not None:
        reasons.append("successor_lease")
    if tenant is None:
        reasons.append("tenant_missing")
    else:
        if tenant.deleted_at is not None:
            reasons.append("tenant_deleted")
        if tenant.status != "active":
            reasons.append("tenant_inactive")
    return Eligibility(not reasons, tuple(dict.fromkeys(reasons)))


@dataclass(frozen=True)
class Assignment:
    """分派结果：会员经理 + 招商顾问为责任人，运营主管为抄送。"""

    member_manager_id: uuid.UUID | None
    leasing_consultant_id: uuid.UUID | None
    ops_supervisor_id: uuid.UUID | None
    sources: dict[str, str]

    @property
    def missing_roles(self) -> tuple[str, ...]:
        missing: list[str] = []
        if self.member_manager_id is None:
            missing.append("member_manager")
        if self.leasing_consultant_id is None:
            missing.append("leasing_consultant")
        if self.ops_supervisor_id is None:
            missing.append("ops_supervisor")
        return tuple(missing)

    @property
    def incomplete(self) -> bool:
        """责任人（会员经理/招商顾问）缺失才算不完整；抄送缺失只告警。"""
        return self.member_manager_id is None or self.leasing_consultant_id is None

    def as_dict(self) -> dict:
        return {
            "member_manager_id": str(self.member_manager_id) if self.member_manager_id else None,
            "leasing_consultant_id": str(self.leasing_consultant_id) if self.leasing_consultant_id else None,
            "ops_supervisor_id": str(self.ops_supervisor_id) if self.ops_supervisor_id else None,
            "missing_roles": list(self.missing_roles),
            "incomplete": self.incomplete,
            "sources": dict(self.sources),
        }


def resolve_assignment(tenant: Tenant, site: SiteSettings | None) -> Assignment:
    """租户自己的会员经理/招商顾问优先，站点默认顾问兜底；运营主管取站点配置。"""
    sources: dict[str, str] = {}
    member_manager = tenant.member_manager_id
    sources["member_manager"] = "tenant.member_manager_id" if member_manager else "missing"
    consultant = tenant.leasing_consultant_id
    if consultant is not None:
        sources["leasing_consultant"] = "tenant.leasing_consultant_id"
    elif site is not None and site.default_leasing_consultant_id is not None:
        consultant = site.default_leasing_consultant_id
        sources["leasing_consultant"] = "site.default_leasing_consultant_id"
    else:
        sources["leasing_consultant"] = "missing"
    supervisor = site.ops_supervisor_id if site is not None else None
    sources["ops_supervisor"] = "site.ops_supervisor_id" if supervisor else "missing"
    return Assignment(
        member_manager_id=member_manager,
        leasing_consultant_id=consultant,
        ops_supervisor_id=supervisor,
        sources=sources,
    )


def format_cents(cents: int | None) -> str:
    """整数分 → 「¥1,234.50」，不经过浮点运算。"""
    if cents is None:
        return "-"
    negative = cents < 0
    value = abs(int(cents))
    yuan, fen = divmod(value, 100)
    grouped = f"{yuan:,}"
    text = f"{grouped}.{fen:02d}"
    return ("-" if negative else "") + "¥" + text


def task_due_on(ends_on, node: RenewalNode):
    """任务要求完成日：到期日再往前 follow_up_days 天。"""
    from datetime import timedelta

    return ends_on - timedelta(days=node.follow_up_days)
