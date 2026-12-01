"""参赛人证词领域服务：仲裁秘书补录的证词与原申诉案件关联，经参赛证明单核定后入卷。

待提交（草稿/待确认）证词可以是名册更正登记前按当场名册收到的材料；
补收接口（arbitration.accept_testimony）决定其沿原采集凭据入卷还是按正确队伍补签。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.arbitration import bib_matches
from app.store import store


class TestimonyService(BaseModuleService):
    MODULE = "testimony"
    ENTITY = "参赛人证词"
    OPERATION_TERM = "提交证词"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "参赛人", "参赛号码", "所属队伍", "争议场次", "证词内容",
        "关联申诉", "入卷方式", "参赛证明单",
        "登记编号", "负责人", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["参赛人", "参赛号码", "争议场次", "证词内容"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {
        "提交证词": "待确认",
        "补签确认": "已确认",
        "撤回记录": "已撤回",
    }
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _cross_create_validate(self, values: dict[str, Any]) -> str | None:
        event_name = (values.get("争议场次") or "").strip()
        if event_name:
            slots = store.cross_read("match_slot")
            if not any((m.get("所属赛项") or "").strip() == event_name for m in slots):
                return f"争议场次「{event_name}」不存在"
        bib = (values.get("参赛号码") or "").strip()
        if bib and event_name:
            athletes = store.cross_read("athlete")
            if not any(
                bib_matches(a.get("参赛号码", ""), bib)
                and (a.get("报名项目") or "").strip() == event_name
                for a in athletes
            ):
                return f"争议场次「{event_name}」的名册中没有参赛号码「{bib}」"
        protest_id = (values.get("关联申诉") or "").strip()
        if protest_id:
            protest = store.find("protest", int(protest_id)) if protest_id.isdigit() else None
            if protest is None:
                return f"关联申诉「{protest_id}」不存在"
        return None

    def _cross_action_validate(self, entry_id: int, action: str, entry: dict[str, Any]) -> str | None:
        if action == "补签确认":
            if not (entry.get("参赛证明单") or "").strip():
                return "缺少参赛证明单，补签证词无法核定入卷"
            certificate_no = (entry.get("参赛证明单") or "").strip()
            certificates = store.cross_read("participation_certificate")
            certificate = next(
                (c for c in certificates
                 if (c.get("登记编号") or "").strip() == certificate_no),
                None,
            )
            if certificate is None or certificate.get("status") != "已确认":
                return f"参赛证明单「{certificate_no}」不存在或已失效，不能补签确认"
        return None

    def _cross_action_post(self, entry_id: int, action: str, entry: dict[str, Any],
                           old_status: str) -> None:
        if action == "补签确认":
            entry["入卷方式"] = "按正确队伍补签"
            entry["abnormal"] = False
