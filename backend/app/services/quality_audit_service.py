from typing import Any

from app.agents.quality_audit_agent import QualityAuditAgent
from app.schemas.quality_audit import QualityAuditRequest


def audit_quality(
    payload: QualityAuditRequest | dict[str, Any],
) -> dict[str, Any]:
    request = QualityAuditRequest.model_validate(payload)
    return QualityAuditAgent().audit(request)
