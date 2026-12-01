"""名册更正领域服务：技术台补报争议场次的队伍归属更正，核实后改写当场有效名册。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.arbitration import bib_matches
from app.store import store


class RosterCorrectionService(BaseModuleService):
    MODULE = "roster_correction"
    ENTITY = "名册更正"
    OPERATION_TERM = "核实更正"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "争议场次", "参赛号码", "原队伍", "更正后队伍",
        "登记编号", "负责人", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["争议场次", "参赛号码", "原队伍", "更正后队伍"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"核实更正": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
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
            holder = next(
                (a for a in athletes
                 if bib_matches(a.get("参赛号码", ""), bib)
                 and (a.get("报名项目") or "").strip() == event_name),
                None,
            )
            if holder is None:
                return f"争议场次「{event_name}」的有效名册中没有参赛号码「{bib}」"

        new_team = (values.get("更正后队伍") or "").strip()
        if new_team:
            ok, _msg = store.check_team_roster_reviewed(new_team)
            if not ok:
                return f"更正后队伍校验失败：{_msg}"
        return None

    def _cross_action_validate(self, entry_id: int, action: str, entry: dict[str, Any]) -> str | None:
        if action == "核实更正":
            event_name = (entry.get("争议场次") or "").strip()
            bib = (entry.get("参赛号码") or "").strip()
            athletes = store.cross_read("athlete")
            holder = next(
                (a for a in athletes
                 if bib_matches(a.get("参赛号码", ""), bib)
                 and (a.get("报名项目") or "").strip() == event_name),
                None,
            )
            if holder is None:
                return f"争议场次「{event_name}」的有效名册中没有参赛号码「{bib}」，无法核实更正"
            new_team = (entry.get("更正后队伍") or "").strip()
            ok, _msg = store.check_team_roster_reviewed(new_team)
            if not ok:
                return f"更正后队伍校验失败：{_msg}"
        return None

    def _cross_action_post(self, entry_id: int, action: str, entry: dict[str, Any],
                           old_status: str) -> None:
        """核实更正后把当场有效名册中该号码的代表队改写为正确队伍，并保留归属历史。"""
        if action != "核实更正":
            return
        event_name = (entry.get("争议场次") or "").strip()
        bib = (entry.get("参赛号码") or "").strip()
        new_team = (entry.get("更正后队伍") or "").strip()
        old_team = (entry.get("原队伍") or "").strip()
        with store.edit("athlete"):
            for athlete in store.rows("athlete"):
                if (not bib_matches(athlete.get("参赛号码", ""), bib)
                        or (athlete.get("报名项目") or "").strip() != event_name):
                    continue
                history_parts = [
                    p for p in str(athlete.get("队伍归属历史", "") or "")
                    .replace("→", "、").split("、") if p.strip()
                ]
                for piece in (old_team, (athlete.get("所属队伍") or "").strip(), new_team):
                    if piece and piece not in history_parts:
                        history_parts.append(piece)
                athlete["队伍归属历史"] = "→".join(history_parts)
                athlete["所属队伍"] = new_team
                athlete["备注说明"] = (
                    f"名册更正（{entry.get('登记编号', entry_id)}）："
                    f"{old_team or '原队伍'}→{new_team}；"
                    + (athlete.get("备注说明") or "")
                )
