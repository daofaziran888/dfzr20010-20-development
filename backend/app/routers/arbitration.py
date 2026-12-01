"""仲裁名册接口：争议队员组合查询、参赛证明单出具与参赛人证词补收。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.schemas import ActionResult
from app.services.arbitration import arbitration_feature
from app.services import service_for

router = APIRouter(prefix="/api/arbitration", tags=["仲裁名册"])


class ParticipantPage(BaseModel):
    ok: bool
    message: str
    items: list[dict[str, Any]]
    total: int = 0
    page: int = 1
    size: int = 5
    snapshot: str = ""
    criteria: dict[str, Any] = Field(default_factory=dict)
    比赛时间: str = ""


class CertificatePayload(BaseModel):
    match: str = Field(min_length=1, alias="场次")
    bib: str = Field(min_length=1, alias="参赛号码")
    team: str | None = Field(default=None, alias="历史队伍")
    operator: str = Field(default="仲裁员", alias="负责人")

    model_config = {"populate_by_name": True}


class TestimonySupplement(BaseModel):
    bib: str = Field(min_length=1, alias="参赛号码")
    content: str | None = Field(default=None, alias="证词内容")
    certificate_no: str | None = Field(default=None, alias="参赛证明单")
    operator: str = Field(default="仲裁秘书", alias="负责人")

    model_config = {"populate_by_name": True}


@router.get("/participants", response_model=ParticipantPage,
            summary="按场次、历史队伍、参赛号码组合查询争议队员")
def query_participants(
    match: str = Query(..., alias="场次"),
    team: str | None = Query(default=None, alias="历史队伍"),
    bib: str | None = Query(default=None, alias="参赛号码"),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=5, ge=1, le=200),
    snapshot: str | None = Query(default=None, description="翻页时回传上一页的快照标识"),
) -> ParticipantPage:
    result = arbitration_feature.query_participants(
        match, team=team, bib=bib, page=page, size=size, snapshot=snapshot
    )
    if not result["ok"]:
        raise HTTPException(status_code=404, detail=result["message"])
    return ParticipantPage(**result)


@router.post("/certificates", response_model=ActionResult,
             summary="为争议场次有效名册中的号码出具参赛证明单")
def issue_certificate(payload: CertificatePayload) -> ActionResult:
    certificate, message, _criteria = arbitration_feature.issue_certificate(
        payload.match, payload.bib, team=payload.team, operator=payload.operator
    )
    if certificate is None:
        return ActionResult(ok=False, message=message, entry=None)
    return ActionResult(ok=True, message=message, entry=certificate)


@router.post("/protests/{protest_id}/testimonies", response_model=ActionResult,
             summary="在已受理申诉下补收参赛人证词，以参赛证明单核定入卷")
def supplement_testimony(protest_id: int, payload: TestimonySupplement) -> ActionResult:
    entry, message, criteria = arbitration_feature.accept_testimony(
        protest_id,
        payload.bib,
        content=payload.content,
        certificate_no=payload.certificate_no,
        operator=payload.operator,
    )
    if entry is None:
        # 证明校验失败时回带原争议条件，前端可据此重新选择争议队员
        raise HTTPException(
            status_code=422,
            detail={"message": message, "reselect": criteria},
        )
    return ActionResult(ok=True, message=message, entry=entry)


@router.get("/protests/{protest_id}/certificate",
            summary="已受理申诉凭参赛证明单还原所用号码与代表队")
def protest_certificate(protest_id: int) -> dict[str, Any]:
    protest = service_for("protest").get_entry(protest_id)
    if protest is None:
        raise HTTPException(status_code=404, detail=f"申诉案件 {protest_id} 不存在或已归档")
    event_name = (protest.get("争议场次") or "").strip()
    certificates = [
        c for c in service_for("participation_certificate").list_entries(
            filters={"争议场次": event_name}, status="已确认", page=1, size=1000
        )[0]
    ]
    return {
        "申诉": protest_id,
        "争议场次": event_name,
        "证明单": [
            {
                "登记编号": c.get("登记编号"),
                "参赛号码": c.get("参赛号码"),
                "代表队": c.get("代表队"),
                "获得者": c.get("获得者"),
            }
            for c in certificates
        ],
    }
