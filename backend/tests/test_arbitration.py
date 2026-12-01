"""仲裁名册能力测试。

覆盖：场次+历史队伍+参赛号码组合查询、快照分页稳定性（翻页期间名册更正不丢不重）、
名册更正核实、参赛证明单出具与失效、参赛人证词补收（原凭据入卷/按正确队伍补签）、
另一年份同名队员排除、已受理申诉的号码与代表队还原。
"""
from __future__ import annotations

import pytest


@pytest.fixture
def fresh_store(tmp_path):
    """每个测试使用独立临时数据库，并完整重载应用模块。"""
    import importlib
    import os
    import sys
    from unittest.mock import patch

    db_path = str(tmp_path / "arbitration.sqlite3")
    for key in list(sys.modules):
        if key.startswith("app.") or key == "app":
            del sys.modules[key]

    with patch.dict(os.environ, {"WORKBENCH_DB": db_path}):
        import app.store as mod_store
        mod_store.store = mod_store.Store()

        names = [
            "athlete", "award", "certificate", "contingency", "equipment",
            "legacy", "match_slot", "media_broadcast", "protest", "ranking",
            "referee", "score_entry", "sport_event", "summary", "team_roster",
            "timeline", "venue_plan", "volunteer",
            "arbitration", "roster_correction",
            "participation_certificate", "testimony",
        ]
        for n in names:
            importlib.reload(importlib.import_module(f"app.services.{n}"))
        importlib.reload(importlib.import_module("app.services"))
        importlib.reload(importlib.import_module("app.routers.arbitration"))
        yield mod_store.store


class TestParticipantQuery:
    def test_01_three_criteria_query_pages_with_102_on_second_page(self, fresh_store):
        from app.services.arbitration import arbitration_feature as af

        page1 = af.query_participants("女子跳远", size=5)
        assert page1["ok"] is True
        assert page1["total"] == 8
        assert [i["参赛号码"] for i in page1["items"]] == [
            "ATH-096", "ATH-097", "ATH-098", "ATH-099", "ATH-100"
        ]

        page2 = af.query_participants(
            "女子跳远", size=5, page=2, snapshot=page1["snapshot"]
        )
        bibs_page2 = [i["参赛号码"] for i in page2["items"]]
        # 102 在第二页
        assert bibs_page2 == ["ATH-102", "ATH-103", "ATH-104"]
        target = next(i for i in page2["items"] if i["参赛号码"] == "ATH-102")
        assert target["所属队伍"] == "北京队"
        assert target["参赛资格"] == "有效"

    def test_02_same_named_athlete_from_another_year_is_not_candidate(self, fresh_store):
        from app.services.arbitration import arbitration_feature as af

        result = af.query_participants("女子跳远", size=50)
        bibs = {i["参赛号码"] for i in result["items"]}
        # 另一年份同名「赵跳跃」（ATH-2025，报名项目不是当场赛项）不得成为候选
        assert "ATH-2025" not in bibs
        # 当场的赵跳跃仍在
        assert "ATH-102" in bibs

        # 即使按姓名之外的号码精确查，也查不到另一年份记录
        miss = af.query_participants("女子跳远", bib="ATH-2025")
        assert miss["total"] == 0

    def test_03_bib_short_form_and_historical_team_combined_filter(self, fresh_store):
        from app.services.arbitration import arbitration_feature as af

        # 纯数字尾号 102 可命中 ATH-102
        result = af.query_participants("女子跳远", bib="102")
        assert result["total"] == 1
        assert result["items"][0]["参赛号码"] == "ATH-102"

        # 待核实更正已在历史队伍中体现：按更正后队伍「上海队」也能筛到 102
        result = af.query_participants("女子跳远", team="上海队", bib="102")
        assert result["total"] == 1
        history = result["items"][0]["历史队伍"]
        assert "北京队" in history and "上海队" in history

    def test_04_snapshot_paging_stable_when_roster_corrections_land(self, fresh_store):
        from app.services.arbitration import arbitration_feature as af
        from app.services.roster_correction import RosterCorrectionService

        page1 = af.query_participants("女子跳远", size=5)
        token = page1["snapshot"]
        pinned_page1_bibs = [i["参赛号码"] for i in page1["items"]]

        # 翻到第二页期间，技术台两份队伍归属更正被核实
        svc = RosterCorrectionService()
        c1, m1 = svc.run_action(1, "核实更正")
        c2, m2 = svc.run_action(2, "核实更正")
        assert c1 is not None and c2 is not None

        # 同一快照继续翻页：人员不重复、不连带丢失，分页组成保持不变
        page2 = af.query_participants("女子跳远", size=5, page=2, snapshot=token)
        assert [i["参赛号码"] for i in page2["items"]] == [
            "ATH-102", "ATH-103", "ATH-104"
        ]
        page1_again = af.query_participants("女子跳远", size=5, page=1, snapshot=token)
        assert [i["参赛号码"] for i in page1_again["items"]] == pinned_page1_bibs
        assert page1_again["total"] == 8 and page2["total"] == 8
        # 快照视图同时反映已核实的新队伍
        target = next(i for i in page2["items"] if i["参赛号码"] == "ATH-102")
        assert target["所属队伍"] == "上海队"

        # 不带快照按原争议条件重查，得到新快照与更正后的结果
        fresh = af.query_participants("女子跳远", bib="102")
        assert fresh["snapshot"] != token
        assert fresh["items"][0]["所属队伍"] == "上海队"

    def test_05_unknown_match_returns_failure(self, fresh_store):
        from app.services.arbitration import arbitration_feature as af

        result = af.query_participants("不存在的场次")
        assert result["ok"] is False
        assert "不存在" in result["message"]


class TestRosterCorrection:
    def test_06_confirm_correction_rewrites_effective_team_and_keeps_history(self, fresh_store):
        from app.services.roster_correction import RosterCorrectionService
        from app.store import store

        svc = RosterCorrectionService()
        entry, msg = svc.run_action(1, "核实更正")
        assert entry is not None, msg
        assert entry["status"] == "已确认"

        athlete = next(
            a for a in store.cross_read("athlete") if a["参赛号码"] == "ATH-102"
        )
        assert athlete["所属队伍"] == "上海队"
        assert "北京队" in athlete["队伍归属历史"]
        assert "上海队" in athlete["队伍归属历史"]

    def test_07_create_correction_validates_match_and_roster(self, fresh_store):
        from app.services.roster_correction import RosterCorrectionService

        svc = RosterCorrectionService()
        # 更正后队伍名册未审核
        entry, missing = svc.create_entry({
            "争议场次": "女子跳远", "参赛号码": "ATH-102",
            "原队伍": "北京队", "更正后队伍": "深圳队",
        })
        assert entry is None
        assert "名册尚未审核" in missing[0]

        # 当场名册没有该号码
        entry, missing = svc.create_entry({
            "争议场次": "女子跳远", "参赛号码": "ATH-999",
            "原队伍": "北京队", "更正后队伍": "上海队",
        })
        assert entry is None
        assert "有效名册中没有参赛号码" in missing[0]


class TestParticipationCertificate:
    def test_08_issue_certificate_only_for_eligible_record(self, fresh_store):
        from app.services.arbitration import arbitration_feature as af

        cert, msg, _ = af.issue_certificate("女子跳远", "102")
        assert cert is not None
        assert cert["代表队"] == "北京队"
        assert cert["争议场次"] == "女子跳远"
        assert cert["登记编号"].startswith("PCER-")

        # 不在当场有效名册的号码不能出证明
        bad, msg, criteria = af.issue_certificate("女子跳远", "ATH-2025")
        assert bad is None
        assert "有效名册中不存在" in msg
        assert criteria == {"场次": "女子跳远", "历史队伍": "", "参赛号码": "ATH-2025"}

    def test_09_correction_supersedes_old_certificate(self, fresh_store):
        from app.services.arbitration import arbitration_feature as af
        from app.services.roster_correction import RosterCorrectionService
        from app.services import service_for
        from app.store import store

        # 种子证明单 PCER-0001 是更正前按北京队出具的
        old = next(c for c in store.cross_read("participation_certificate")
                   if c["登记编号"] == "PCER-0001")
        assert old["status"] == "已确认"

        RosterCorrectionService().run_action(1, "核实更正")
        new_cert, msg, _ = af.issue_certificate("女子跳远", "ATH-102")
        assert new_cert["代表队"] == "上海队"

        old = store.find("participation_certificate", 1)
        assert old["status"] == "已撤回"
        assert "替代" in old["备注说明"]

        # 已受理申诉凭有效证明单还原号码与代表队
        items, total = service_for("participation_certificate").list_entries(
            filters={"争议场次": "女子跳远"}, status="已确认"
        )
        valid_102 = [c for c in items if c["参赛号码"] == "ATH-102"]
        assert len(valid_102) == 1
        assert valid_102[0]["代表队"] == "上海队"


class TestTestimonySupplement:
    def test_10_stale_certificate_fails_and_reselect_uses_original_criteria(self, fresh_store):
        from app.services.arbitration import arbitration_feature as af
        from app.services.roster_correction import RosterCorrectionService

        RosterCorrectionService().run_action(1, "核实更正")

        # 同时提交补收，但携带更正前的旧证明单：校验失败并回带原争议条件
        entry, msg, criteria = af.accept_testimony(
            6, "102", certificate_no="PCER-0001"
        )
        assert entry is None
        assert "证明校验失败" in msg
        assert criteria["场次"] == "女子跳远"
        assert criteria["参赛号码"] == "102"

        # 用原条件重选仍可定位到 102（更正后队伍为上海队）
        reselected = af.query_participants(
            criteria["场次"], bib=criteria["参赛号码"]
        )
        assert reselected["total"] == 1
        assert reselected["items"][0]["所属队伍"] == "上海队"

    def test_11_pre_correction_102_testimony_requires_resign_after_correction(self, fresh_store):
        from app.services.arbitration import arbitration_feature as af
        from app.services.roster_correction import RosterCorrectionService
        from app.services.testimony import TestimonyService
        from app.store import store

        # 更正前已收到 102 证词但未加入 P6
        prior = store.find("testimony", 1)
        assert prior["关联申诉"] == ""
        assert prior["所属队伍"] == "北京队"

        RosterCorrectionService().run_action(1, "核实更正")
        entry, msg, criteria = af.accept_testimony(6, "102", content="补录102证词")
        assert entry is not None
        assert entry["id"] == 1  # 沿原采集凭据记录，不新建
        assert entry["入卷方式"] == "按正确队伍补签"
        assert entry["status"] == "待确认"
        assert entry["所属队伍"] == "上海队"
        assert entry["关联申诉"] == "6"
        assert "补签" in msg

        # 补签确认后正式入卷
        confirmed, cmsg = TestimonyService().run_action(1, "补签确认")
        assert confirmed is not None, cmsg
        assert confirmed["status"] == "已确认"
        assert confirmed["abnormal"] is False

    def test_12_unrelated_previous_page_testimony_joins_with_original_credential(self, fresh_store):
        from app.services.arbitration import arbitration_feature as af
        from app.services.roster_correction import RosterCorrectionService
        from app.store import store

        RosterCorrectionService().run_action(1, "核实更正")
        RosterCorrectionService().run_action(2, "核实更正")

        # 096 在第一页且两份更正都不涉及它：队伍未变更，原凭据入卷
        entry, msg, _ = af.accept_testimony(6, "ATH-096")
        assert entry is not None
        assert entry["id"] == 2
        assert entry["入卷方式"] == "原采集凭据入卷"
        assert entry["status"] == "已确认"
        assert entry["所属队伍"] == "北京队"
        assert entry["关联申诉"] == "6"
        assert "原采集凭据" in msg

    def test_13_new_testimony_created_when_no_prior_record(self, fresh_store):
        from app.services.arbitration import arbitration_feature as af
        from app.services.roster_correction import RosterCorrectionService

        RosterCorrectionService().run_action(1, "核实更正")
        RosterCorrectionService().run_action(2, "核实更正")

        # 104 没有提前收到的证词：补收接口新建，并按更正后正确队伍北京队登记
        entry, msg, _ = af.accept_testimony(6, "104", content="104现场陈述")
        assert entry is not None
        assert entry["入卷方式"] == "新收录证词"
        assert entry["status"] == "已确认"
        assert entry["所属队伍"] == "北京队"
        assert entry["参赛证明单"].startswith("PCER-")

    def test_14_duplicate_supplement_blocked(self, fresh_store):
        from app.services.arbitration import arbitration_feature as af
        from app.services.roster_correction import RosterCorrectionService

        RosterCorrectionService().run_action(1, "核实更正")
        first, _, _ = af.accept_testimony(6, "102")
        assert first is not None
        again, msg, _ = af.accept_testimony(6, "ATH-102")
        assert again is None
        assert "不能重复补收" in msg

    def test_15_unaccepted_protest_rejects_supplement(self, fresh_store):
        from app.services.arbitration import arbitration_feature as af

        # 申诉 1 仍为待确认，未受理
        entry, msg, _ = af.accept_testimony(1, "ATH-096")
        assert entry is None
        assert "尚未受理" in msg

        # 不存在的申诉
        entry, msg, _ = af.accept_testimony(999, "ATH-096")
        assert entry is None
        assert "不存在" in msg

    def test_16_ineligible_bib_returns_reselect_criteria(self, fresh_store):
        from app.services.arbitration import arbitration_feature as af

        entry, msg, criteria = af.accept_testimony(6, "ATH-999")
        assert entry is None
        assert "重新选择" in msg
        assert criteria["场次"] == "女子跳远"
        assert criteria["参赛号码"] == "ATH-999"


class TestArbitrationRouter:
    def test_17_router_404_and_422_envelopes(self, fresh_store):
        from fastapi import HTTPException
        from app.routers.arbitration import (
            query_participants,
            supplement_testimony,
            TestimonySupplement,
        )

        with pytest.raises(HTTPException) as err:
            query_participants(match="不存在的场次")
        assert err.value.status_code == 404

        from app.services.roster_correction import RosterCorrectionService
        RosterCorrectionService().run_action(1, "核实更正")
        payload = TestimonySupplement.model_validate(
            {"参赛号码": "102", "参赛证明单": "PCER-0001"}
        )
        with pytest.raises(HTTPException) as err:
            supplement_testimony(6, payload)
        assert err.value.status_code == 422
        detail = err.value.detail
        assert "证明校验失败" in detail["message"]
        assert detail["reselect"]["场次"] == "女子跳远"

    def test_18_router_certificate_and_protest_restore(self, fresh_store):
        from app.routers.arbitration import (
            issue_certificate,
            protest_certificate,
            CertificatePayload,
        )
        from app.services.roster_correction import RosterCorrectionService

        RosterCorrectionService().run_action(1, "核实更正")
        result = issue_certificate(
            CertificatePayload.model_validate(
                {"场次": "女子跳远", "参赛号码": "102"}
            )
        )
        assert result.ok is True
        assert result.entry["代表队"] == "上海队"

        restored = protest_certificate(6)
        assert restored["争议场次"] == "女子跳远"
        cert_102 = next(c for c in restored["证明单"] if c["参赛号码"] == "ATH-102")
        assert cert_102["代表队"] == "上海队"
