"""Fail-closed bridge from knowledge publication to formal evidence.

Knowledge lifecycle rows prove document/index lineage.  They do not by
themselves prove that a formal release was accepted.  This adapter keeps that
separation explicit while avoiding a circular import with the evidence ledger.
"""

from __future__ import annotations

from collections.abc import Mapping

from sqlalchemy.orm import Session

from app.core.exceptions import AppException


def assert_formal_knowledge_release_authority(
    db: Session,
    *,
    receipt: Mapping[str, object] | None,
    knowledge_base_id: str,
    knowledge_base_version: str,
    index_version_id: int,
    course_id: int | None = None,
) -> dict[str, object]:
    """Verify a server-issued sealed knowledge-release receipt.

    The supplied mapping is only an opaque reference.  The evidence service
    verifies its signature-equivalent artifact identity, candidate binding and
    exact subject before this function returns.
    """

    if not isinstance(receipt, Mapping):
        raise AppException(
            code=409,
            message="formal knowledge release requires a server-issued receipt",
            error={"error_code": "formal_knowledge_release_receipt_required"},
        )
    try:
        from app.services.formal_evidence_service import (
            verify_formal_knowledge_release_receipt,
        )
    except ImportError as exc:
        raise AppException(
            code=409,
            message="formal evidence authority is unavailable",
            error={"error_code": "formal_knowledge_release_authority_unavailable"},
        ) from exc

    try:
        verified = verify_formal_knowledge_release_receipt(
            db,
            receipt=dict(receipt),
            knowledge_base_id=knowledge_base_id,
            knowledge_base_version=knowledge_base_version,
            index_version_id=index_version_id,
            course_id=course_id,
        )
    except AppException:
        raise
    except Exception as exc:
        raise AppException(
            code=409,
            message="formal knowledge release receipt verification failed",
            error={"error_code": "formal_knowledge_release_receipt_invalid"},
        ) from exc
    if not isinstance(verified, Mapping) or verified.get("verified") is not True:
        raise AppException(
            code=409,
            message="formal knowledge release receipt is not sealed and verified",
            error={"error_code": "formal_knowledge_release_receipt_invalid"},
        )
    return dict(verified)
