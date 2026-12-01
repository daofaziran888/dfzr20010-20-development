"""参赛证明单领域服务：确认争议场次实际符合资格的号码与代表队。

证明单由仲裁名册能力（arbitration.issue_certificate）按当场有效名册出具；
通用登记/动作接口保留资料维护能力，名册更正后旧证明单会被新证明单替代失效。
"""
from __future__ import annotations

from app.services.base import BaseModuleService


class ParticipationCertificateService(BaseModuleService):
    MODULE = "participation_certificate"
    ENTITY = "参赛证明单"
    OPERATION_TERM = "出具证明"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "证书类型", "获得者", "参赛号码", "争议场次", "代表队", "证明结论",
        "登记编号", "负责人", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["证书类型", "获得者", "参赛号码", "争议场次", "代表队"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"出具证明": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]
