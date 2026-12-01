"""仲裁名册能力：按争议队员条件组合筛选当场有效名册、出具参赛证明单并补收参赛人证词。

业务约束：
- 组合查询条件为「场次 + 历史队伍 + 参赛号码」，只返回该场当日有效名册中的参赛记录，
  另一年份/另一赛项的同名队员不会成为候选。
- 翻页使用查询快照：同一组结果在名册更新后不会重复出现，也不会连带丢掉未变更的人；
  证明校验失败需要重选时，用原争议条件（不带快照）重新查询即可获得新快照。
- 参赛证明单只确认争议场次实际符合资格的号码与代表队；名册更正后旧证明单自动失效，
  已受理申诉可凭证明单还原所用号码与代表队。
- 参赛人证词补收与原申诉案件关联，以参赛证明单核定能否进入仲裁：
  更正前收到的证词若队伍与更正后一致，可沿原采集凭据入卷；不一致则需按正确队伍补签。
"""
from __future__ import annotations

import time
from uuid import uuid4
from typing import Any

from app.store import store

# 证词尚未入卷（含更正登记前按当场名册收到、待提交的证词）
PENDING_TESTIMONY_STATUS = ("草稿", "待确认")
# 快照保留时长（秒），过期后按原条件重新建立快照
SNAPSHOT_TTL_SECONDS = 30 * 60


def bib_matches(stored: str, expected: str) -> bool:
    """参赛号码匹配：支持完整号码（ATH-102）与纯数字尾号（102）互查。"""
    stored_text = (stored or "").strip()
    expected_text = (expected or "").strip()
    if not expected_text:
        return True
    if stored_text == expected_text:
        return True
    stored_digits = "".join(ch for ch in stored_text if ch.isdigit())
    expected_digits = "".join(ch for ch in expected_text if ch.isdigit())
    return bool(expected_digits) and stored_digits.endswith(expected_digits)


class ArbitrationFeature:
    """仲裁员/仲裁秘书使用的名册筛选与证词补收能力（无状态资源接口之外的领域能力）。"""

    def __init__(self) -> None:
        # 快照标识 -> {"ids": [运动员 id 有序列表], "created": 时间戳, "criteria": 条件}
        self._snapshots: dict[str, dict[str, Any]] = {}

    # ------------------------------------------------------------------ 场次解析
    def resolve_match(self, match: str) -> dict[str, Any] | None:
        """按场次 id 或赛项名称定位场次，返回场次记录。"""
        match_text = (match or "").strip()
        if not match_text:
            return None
        slots = store.cross_read("match_slot")
        return next(
            (m for m in slots
             if str(m.get("id", "")) == match_text
             or (m.get("所属赛项") or "").strip() == match_text),
            None,
        )

    def _event_name(self, match_slot: dict[str, Any]) -> str:
        return (match_slot.get("所属赛项") or "").strip()

    def _confirmed_corrections(self, event_name: str) -> list[dict[str, Any]]:
        """争议场次下已核实的队伍归属更正，按登记顺序排列。"""
        corrections = store.cross_read("roster_correction")
        return [
            c for c in corrections
            if c.get("status") == "已确认"
            and (c.get("争议场次") or "").strip() == event_name
        ]

    def _corrections_for_bib(
        self, event_name: str, bib: str, include_pending: bool = False
    ) -> list[dict[str, Any]]:
        corrections = store.cross_read("roster_correction")
        result = []
        for c in corrections:
            if (c.get("争议场次") or "").strip() != event_name:
                continue
            if not include_pending and c.get("status") != "已确认":
                continue
            if bib_matches(c.get("参赛号码", ""), bib):
                result.append(c)
        return result

    def effective_team(self, athlete: dict[str, Any], event_name: str) -> str:
        """运动员在争议场次经名册更正后的实际代表队。"""
        team = (athlete.get("所属队伍") or "").strip()
        bib = (athlete.get("参赛号码") or "").strip()
        for correction in self._corrections_for_bib(event_name, bib):
            new_team = (correction.get("更正后队伍") or "").strip()
            if new_team:
                team = new_team
        return team

    def team_history(self, athlete: dict[str, Any], event_name: str) -> list[str]:
        """运动员在争议场次涉及的全部历史队伍（含更正前/后队伍，去重保序）。"""
        bib = (athlete.get("参赛号码") or "").strip()
        history: list[str] = []

        def remember(name: str) -> None:
            name = (name or "").strip()
            if name and name not in history:
                history.append(name)

        remember(athlete.get("所属队伍", ""))
        # 运动员记录上累积的归属历史（如「北京队→上海队」）
        for piece in str(athlete.get("队伍归属历史", "") or "").replace("→", "、").split("、"):
            remember(piece)
        for correction in self._corrections_for_bib(event_name, bib, include_pending=True):
            remember(correction.get("原队伍", ""))
            remember(correction.get("更正后队伍", ""))
        return history

    # ------------------------------------------------------------------ 有效名册
    def eligible_athletes(self, event_name: str) -> list[dict[str, Any]]:
        """争议场次当日有效名册：已确认且报名项目就是当场赛项的运动员。

        按赛项（场次）限定候选集，另一年份/另一赛项的同名队员天然不在候选范围内。
        """
        athletes = store.cross_read("athlete")
        eligible = [
            a for a in athletes
            if a.get("status") == "已确认"
            and (a.get("报名项目") or "").strip() == event_name
        ]
        return sorted(eligible, key=lambda a: (str(a.get("参赛号码", "")), int(a.get("id", 0))))

    def _filter_athletes(
        self, event_name: str, team: str | None, bib: str | None
    ) -> list[dict[str, Any]]:
        team_text = (team or "").strip()
        bib_text = (bib or "").strip()
        result = []
        for athlete in self.eligible_athletes(event_name):
            if bib_text and not bib_matches(athlete.get("参赛号码", ""), bib_text):
                continue
            if team_text and team_text not in self.team_history(athlete, event_name):
                continue
            result.append(athlete)
        return result

    def _view(self, athlete: dict[str, Any], event_name: str) -> dict[str, Any]:
        bib = (athlete.get("参赛号码") or "").strip()
        return {
            "athlete_id": athlete.get("id"),
            "姓名": athlete.get("姓名", ""),
            "参赛号码": bib,
            "报名项目": athlete.get("报名项目", ""),
            "所属队伍": self.effective_team(athlete, event_name),
            "历史队伍": self.team_history(athlete, event_name),
            "名册更正": [
                {
                    "id": c.get("id"),
                    "原队伍": c.get("原队伍", ""),
                    "更正后队伍": c.get("更正后队伍", ""),
                    "登记编号": c.get("登记编号", ""),
                    "status": c.get("status", ""),
                }
                for c in self._corrections_for_bib(event_name, bib, include_pending=True)
            ],
            "参赛资格": "有效",
        }

    # ------------------------------------------------------------------ 组合查询
    def query_participants(
        self,
        match: str,
        *,
        team: str | None = None,
        bib: str | None = None,
        page: int = 1,
        size: int = 5,
        snapshot: str | None = None,
    ) -> dict[str, Any]:
        """场次 + 历史队伍 + 参赛号码组合查询，返回带快照标识的稳定分页结果。"""
        match_slot = self.resolve_match(match)
        if match_slot is None:
            return {"ok": False, "message": f"争议场次「{match}」不存在", "items": []}
        event_name = self._event_name(match_slot)
        criteria = {"场次": match, "历史队伍": (team or "").strip(), "参赛号码": (bib or "").strip()}

        token = (snapshot or "").strip()
        pinned = self._snapshots.get(token) if token else None
        now = time.time()
        # 顺带清理过期快照，避免长跑进程累积无效令牌
        expired = [k for k, v in self._snapshots.items()
                   if now - v["created"] > SNAPSHOT_TTL_SECONDS]
        for k in expired:
            self._snapshots.pop(k, None)
        if pinned is None or now - pinned["created"] > SNAPSHOT_TTL_SECONDS:
            athletes = self._filter_athletes(event_name, team, bib)
            token = uuid4().hex
            pinned = {
                "ids": [int(a.get("id", 0)) for a in athletes],
                "created": now,
                "criteria": criteria,
                "event": event_name,
            }
            self._snapshots[token] = pinned

        by_id = {int(a.get("id", 0)): a for a in self.eligible_athletes(event_name)}
        views = [
            self._view(by_id[aid], event_name)
            for aid in pinned["ids"]
            if aid in by_id  # 已归档人员跳过，但不改变其余人员的页内位置
        ]
        total = len(views)
        start = (page - 1) * size
        return {
            "ok": True,
            "message": "查询成功",
            "items": views[start:start + size],
            "total": total,
            "page": page,
            "size": size,
            "snapshot": token,
            "criteria": criteria,
            "比赛时间": match_slot.get("比赛时间", ""),
        }

    # ------------------------------------------------------------------ 参赛证明单
    def issue_certificate(
        self, match: str, bib: str, *, team: str | None = None, operator: str = "仲裁员"
    ) -> tuple[dict[str, Any] | None, str, dict[str, Any]]:
        """为当场有效名册中的号码出具参赛证明单，返回（证明单, 消息, 重选条件）。"""
        reselect = {"场次": (match or "").strip(), "历史队伍": (team or "").strip(),
                    "参赛号码": (bib or "").strip()}
        match_slot = self.resolve_match(match)
        if match_slot is None:
            return None, f"争议场次「{match}」不存在", reselect
        event_name = self._event_name(match_slot)

        athletes = self._filter_athletes(event_name, team, bib)
        if not athletes:
            return None, (
                f"场次「{event_name}」当日有效名册中不存在参赛号码「{bib}」"
                + (f"且历史队伍为「{team.strip()}」" if (team or "").strip() else "")
                + "的参赛记录，不能出具参赛证明单"
            ), reselect
        athlete = athletes[0]
        effective_team = self.effective_team(athlete, event_name)

        with store.edit("participation_certificate"):
            certificates = store.rows("participation_certificate")
            new_id = max((int(c.get("id", 0)) for c in certificates), default=0) + 1
            # 同场同号的旧证明单在名册更正后失效，避免还原出旧代表队
            for old in certificates:
                if (old.get("status") == "已确认"
                        and (old.get("争议场次") or "").strip() == event_name
                        and bib_matches(old.get("参赛号码", ""), bib)):
                    old["status"] = "已撤回"
                    old["pending"] = False
                    old["abnormal"] = True
                    old["备注说明"] = f"名册更正后已被证明单 PCER-{new_id:04d} 替代"
            certificate = {
                "id": new_id,
                "status": "已确认",
                "pending": False,
                "abnormal": False,
                "证书类型": "参赛证明单",
                "获得者": athlete.get("姓名", ""),
                "参赛号码": athlete.get("参赛号码", ""),
                "争议场次": event_name,
                "代表队": effective_team,
                "证明结论": f"确认{event_name}场次参赛号码{bib}由{effective_team}具备参赛资格",
                "登记编号": f"PCER-{new_id:04d}",
                "负责人": operator,
                "生效版本": "v1.0",
                "备注说明": f"按{match_slot.get('比赛时间', '')}当场有效名册核定",
            }
            certificates.append(certificate)
        return certificate, f"参赛证明单{certificate['登记编号']}已出具", reselect

    # ------------------------------------------------------------------ 证词补收
    def accept_testimony(
        self,
        protest_id: int,
        bib: str,
        *,
        content: str | None = None,
        certificate_no: str | None = None,
        operator: str = "仲裁秘书",
    ) -> tuple[dict[str, Any] | None, str, dict[str, Any]]:
        """在已受理申诉下补收参赛人证词，以参赛证明单核定能否进入仲裁。"""
        protest = store.find("protest", protest_id)
        if protest is None:
            return None, f"申诉案件 {protest_id} 不存在", {"申诉": protest_id, "参赛号码": bib}
        if protest.get("status") != "已确认":
            return None, (
                f"申诉案件 {protest_id} 当前状态为「{protest.get('status')}」，"
                "尚未受理，不能补收参赛人证词"
            ), {"申诉": protest_id, "参赛号码": bib}

        match_text = (protest.get("争议场次") or "").strip()
        match_slot = self.resolve_match(match_text)
        if match_slot is None:
            return None, f"争议场次「{match_text}」不存在", {"场次": match_text, "参赛号码": bib}
        event_name = self._event_name(match_slot)
        criteria = {"场次": match_text, "历史队伍": "", "参赛号码": (bib or "").strip()}

        athletes = self._filter_athletes(event_name, None, bib)
        if not athletes:
            return None, (
                f"场次「{event_name}」当日有效名册中不存在参赛号码「{bib}」的参赛记录，"
                "请用原争议条件重新选择"
            ), criteria
        athlete = athletes[0]
        effective_team = self.effective_team(athlete, event_name)

        # 1. 以参赛证明单核定：提供了证明单则校验，未提供则按当前有效名册补开
        if (certificate_no or "").strip():
            certificates = store.cross_read("participation_certificate")
            certificate = next(
                (c for c in certificates
                 if (c.get("登记编号") or "").strip() == certificate_no.strip()),
                None,
            )
            if certificate is None:
                return None, f"参赛证明单「{certificate_no}」不存在", criteria
            if certificate.get("status") != "已确认":
                return None, (
                    f"参赛证明单「{certificate_no}」已失效（{certificate.get('备注说明', '')}），"
                    "请用原争议条件重新选择并出具证明单"
                ), criteria
            if (certificate.get("争议场次") or "").strip() != event_name or not bib_matches(
                certificate.get("参赛号码", ""), bib
            ):
                return None, "参赛证明单与争议场次或参赛号码不一致，证明校验失败", criteria
            if (certificate.get("代表队") or "").strip() != effective_team:
                return None, (
                    f"证明校验失败：证明单代表队为「{certificate.get('代表队')}」，"
                    f"名册更正后实际代表队为「{effective_team}」，"
                    "请用原争议条件重新选择并出具证明单"
                ), criteria
        else:
            certificate, message, criteria = self.issue_certificate(
                match_text, bib, operator=operator
            )
            if certificate is None:
                return None, message, criteria

        with store.edit("testimony"):
            testimonies = store.rows("testimony")

            # 已入卷或已挂到本案等待补签的证词不允许重复补收
            duplicated = next(
                (t for t in testimonies
                 if t.get("status") in ("已确认", "待确认")
                 and (t.get("关联申诉") or "").strip() == str(protest_id)
                 and bib_matches(t.get("参赛号码", ""), bib)),
                None,
            )
            if duplicated is not None:
                if duplicated.get("入卷方式") == "按正确队伍补签":
                    return None, (
                        f"参赛号码「{bib}」的原采集凭据与更正后队伍不一致，"
                        "已挂案等待按正确队伍补签，不能重复补收"
                    ), criteria
                return None, (
                    f"参赛号码「{bib}」的证词已凭{duplicated.get('参赛证明单', '证明单')}"
                    f"入卷申诉 {protest_id}，不能重复补收"
                ), criteria

            # 更正登记前按当场名册收到、尚未加入本案的待提交证词
            prior = next(
                (t for t in testimonies
                 if t.get("status") in PENDING_TESTIMONY_STATUS
                 and bib_matches(t.get("参赛号码", ""), bib)
                 and ((t.get("争议场次") or "").strip() == event_name)
                 and not (t.get("关联申诉") or "").strip()),
                None,
            )

            if prior is not None:
                recorded_team = (prior.get("所属队伍") or "").strip()
                if recorded_team == effective_team:
                    # 队伍未变更：沿原采集凭据入卷
                    entry = prior
                    entry["status"] = "已确认"
                    entry["pending"] = False
                    entry["abnormal"] = False
                    entry["入卷方式"] = "原采集凭据入卷"
                    message = "证词与更正后代表队一致，沿原采集凭据入卷"
                else:
                    # 队伍已更正：原凭据不能直接入卷，需按正确队伍补签
                    entry = prior
                    entry["status"] = "待确认"
                    entry["pending"] = True
                    entry["abnormal"] = True
                    entry["入卷方式"] = "按正确队伍补签"
                    entry["备注说明"] = (
                        f"原采集凭据代表队「{recorded_team}」与更正后「{effective_team}」"
                        "不一致，待补签确认"
                    )
                    message = (
                        f"原证词按「{recorded_team}」采集，名册更正后应为「{effective_team}」，"
                        "需按正确队伍补签后入卷"
                    )
                entry["关联申诉"] = str(protest_id)
                entry["所属队伍"] = effective_team
                entry["参赛人"] = athlete.get("姓名", "")
                entry["参赛证明单"] = certificate["登记编号"]
                entry["负责人"] = operator
                if (content or "").strip():
                    entry["证词内容"] = content.strip()
            else:
                new_id = max((int(t.get("id", 0)) for t in testimonies), default=0) + 1
                entry = {
                    "id": new_id,
                    "status": "已确认",
                    "pending": False,
                    "abnormal": False,
                    "参赛人": athlete.get("姓名", ""),
                    "参赛号码": athlete.get("参赛号码", ""),
                    "所属队伍": effective_team,
                    "争议场次": event_name,
                    "证词内容": (content or "").strip() or f"{athlete.get('姓名', '')}参赛人证词",
                    "关联申诉": str(protest_id),
                    "入卷方式": "新收录证词",
                    "参赛证明单": certificate["登记编号"],
                    "登记编号": f"TEST-{new_id:04d}",
                    "负责人": operator,
                    "生效版本": "v1.0",
                    "备注说明": "补收接口按参赛证明单核定入卷",
                }
                testimonies.append(entry)
                message = "参赛人证词已补收并进入仲裁"
        return entry, message, criteria


arbitration_feature = ArbitrationFeature()
