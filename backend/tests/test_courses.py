from collections.abc import Generator
from datetime import datetime, timezone
from decimal import Decimal

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import get_settings
from app.core.security import create_access_token, hash_password
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.course import (
    Course,
    CourseSlide,
    CourseTestItem,
    LearningPath,
    PracticeGuide,
    UserCourse,
)
from app.models.generation import GenerationTask, ReviewReport
from app.models.multi_agent import MultiAgentTask
from app.models.user import UserAccount
from app.schemas.courseware_evidence import (
    CoursewareEvidenceCitation,
    CoursewareEvidenceOverlay,
    CoursewareSlideEvidence,
)
from app.schemas.personalized_rag import RagResourcePackage
from app.services.courseware_evidence_adapter import TaskOwnedEvidenceSidecarRead
from app.services.knowledge_authority import DatabaseKnowledgeAuthority
from app.services.generation_source_service import (
    REQUIRED_LLM_STAGES,
    build_generation_source_summary,
)
from app.services.personalized_rag_resource_service import (
    build_rule_rag_package,
)
from app.services.personalized_rag_storage_service import (
    load_personalized_rag_package,
    persist_personalized_rag_package,
)
from app.services.personalized_rag_quality_service import quality_gate_for_course


engine = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
    future=True,
)
TestingSessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine,
    class_=Session,
    future=True,
)


@pytest.fixture()
def client(monkeypatch) -> Generator[TestClient, None, None]:
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-course-tests-32-bytes")
    monkeypatch.setenv("ACCESS_TOKEN_EXPIRE_MINUTES", "120")
    get_settings.cache_clear()
    Base.metadata.create_all(bind=engine)

    def override_get_db() -> Generator[Session, None, None]:
        with TestingSessionLocal() as db:
            yield db

    app.dependency_overrides[get_db] = override_get_db

    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(bind=engine)
        get_settings.cache_clear()


def test_get_course_package_returns_frontend_aligned_fields(client: TestClient):
    with TestingSessionLocal() as db:
        user = _create_user(db, "course-user")
        course = _create_course_bundle(db, user)
        token = _token_for(user)

    response = client.get(
        f"/api/v1/courses/{course.id}",
        headers={
            "Authorization": f"Bearer {token}",
            "X-Request-ID": "course-package-trace-id",
        },
    )

    body = response.json()
    data = body["data"]

    assert response.status_code == 200
    assert body["code"] == 200
    assert body["message"] == "success"
    assert body["trace_id"] == "course-package-trace-id"
    assert data["course_id"] == course.id
    assert data["title"] == "RAG Demo Course"
    assert data["domain"] == "AI"
    assert data["topic"] == "RAG"
    assert data["difficulty"] == "medium"
    assert data["summary"] == "Build a minimal RAG demo."
    assert data["status"] == "published"
    assert data["review_status"] == "passed"
    assert data["resource_contract_version"] == "unversioned"
    assert data["learner_segment"] is None
    assert data["multi_agent_task_id"] is None
    assert data["resource_sources"] == {
        "contract_version": "unversioned",
        "handout": "unknown",
        "practice": "unknown",
        "assessment": "unknown",
        "learning_path": "unknown",
    }
    assert data["resources"] == {
        "slides_count": 2,
        "has_practice_guide": True,
        "test_items_count": 2,
        "has_learning_path": True,
        "has_review_report": True,
    }
    assert data["view"]["basicInfo"]["progress"] == 45.5
    assert data["view"]["basicInfo"]["difficultyLabel"] == "中级"
    assert data["view"]["basicInfo"]["isFavorite"] is False
    assert data["view"]["basicInfo"]["tags"] == ["RAG", "AI"]


def test_course_package_preserves_approved_review_status(client: TestClient):
    with TestingSessionLocal() as db:
        user = _create_user(db, "approved-course-user")
        course = _create_course_bundle(db, user)
        course.review_status = "approved"
        db.commit()
        course_id = course.id
        token = _token_for(user)

    response = client.get(
        f"/api/v1/courses/{course_id}",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    assert response.json()["data"]["review_status"] == "approved"


def test_course_detail_and_learning_path_reuse_task_source_summary(
    client: TestClient,
):
    source_summary = _generation_source_summary()
    with TestingSessionLocal() as db:
        user = _create_user(db, "course-source-user")
        course = _create_course_bundle(db, user)
        task = GenerationTask(
            user_id=user.id,
            status="completed",
            current_stage="completed",
            progress=Decimal("100.00"),
            generation_options={"_task_meta": source_summary},
            result_course_id=course.id,
        )
        db.add(task)
        db.flush()
        course.generation_task_id = task.id
        db.commit()
        course_id = course.id
        token = _token_for(user)

    headers = {"Authorization": f"Bearer {token}"}
    course_data = client.get(
        f"/api/v1/courses/{course_id}", headers=headers
    ).json()["data"]
    path_data = client.get(
        f"/api/v1/courses/{course_id}/learning-path", headers=headers
    ).json()["data"]

    assert course_data["generation_source"] == source_summary
    assert path_data["generation_source"] == source_summary


def test_course_detail_returns_latest_task_linked_through_its_generation_task(
    client: TestClient,
):
    with TestingSessionLocal() as db:
        owner = _create_user(db, "course-multi-agent-owner")
        other = _create_user(db, "course-multi-agent-other")
        course = _create_course_bundle(db, owner)
        generation_task = GenerationTask(
            user_id=owner.id,
            status="completed",
            current_stage="completed",
            progress=Decimal("100.00"),
            generation_options={},
            result_course_id=course.id,
        )
        unrelated_generation_task = GenerationTask(
            user_id=other.id,
            status="completed",
            current_stage="completed",
            progress=Decimal("100.00"),
            generation_options={},
        )
        db.add_all([generation_task, unrelated_generation_task])
        db.flush()
        course.generation_task_id = generation_task.id
        shared_created_at = datetime(2026, 8, 8, tzinfo=timezone.utc)
        first = MultiAgentTask(
            generation_task_id=generation_task.id,
            state="NOT_STARTED",
            current_round=0,
            idempotency_key="course-detail-first",
            max_rounds=3,
            budget_used=0,
            budget_limit=18,
            data_scope="demo",
            execution_mode="offline_rule",
            provider_role="none",
            created_at=shared_created_at,
        )
        latest = MultiAgentTask(
            generation_task_id=generation_task.id,
            state="FINALIZED",
            current_round=1,
            idempotency_key="course-detail-latest",
            max_rounds=3,
            budget_used=1,
            budget_limit=18,
            data_scope="demo",
            execution_mode="offline_rule",
            provider_role="none",
            created_at=shared_created_at,
        )
        unrelated = MultiAgentTask(
            generation_task_id=unrelated_generation_task.id,
            state="FINALIZED",
            current_round=1,
            idempotency_key="course-detail-unrelated",
            max_rounds=3,
            budget_used=1,
            budget_limit=18,
            data_scope="demo",
            execution_mode="offline_rule",
            provider_role="none",
        )
        db.add_all([first, latest, unrelated])
        db.flush()
        latest_task_id = latest.id
        db.commit()
        course_id = course.id
        token = _token_for(owner)

    response = client.get(
        f"/api/v1/courses/{course_id}",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    assert response.json()["data"]["multi_agent_task_id"] == latest_task_id


def test_course_detail_returns_null_when_generation_has_no_multi_agent_task(
    client: TestClient,
):
    with TestingSessionLocal() as db:
        owner = _create_user(db, "course-no-multi-agent-owner")
        course = _create_course_bundle(db, owner)
        generation_task = GenerationTask(
            user_id=owner.id,
            status="completed",
            current_stage="completed",
            progress=Decimal("100.00"),
            generation_options={},
            result_course_id=course.id,
        )
        db.add(generation_task)
        db.flush()
        course.generation_task_id = generation_task.id
        db.commit()
        course_id = course.id
        token = _token_for(owner)

    response = client.get(
        f"/api/v1/courses/{course_id}",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    assert response.json()["data"]["multi_agent_task_id"] is None


def test_course_detail_hides_multi_agent_task_for_cross_owner_generation_link(
    client: TestClient,
):
    with TestingSessionLocal() as db:
        owner = _create_user(db, "course-link-owner")
        other = _create_user(db, "course-link-other")
        course = _create_course_bundle(db, owner)
        other_generation_task = GenerationTask(
            user_id=other.id,
            status="completed",
            current_stage="completed",
            progress=Decimal("100.00"),
            generation_options={},
        )
        db.add(other_generation_task)
        db.flush()
        course.generation_task_id = other_generation_task.id
        foreign_task = MultiAgentTask(
            generation_task_id=other_generation_task.id,
            state="FINALIZED",
            current_round=1,
            idempotency_key="course-detail-cross-owner",
            max_rounds=3,
            budget_used=1,
            budget_limit=18,
            data_scope="demo",
            execution_mode="offline_rule",
            provider_role="none",
        )
        db.add(foreign_task)
        db.commit()
        course_id = course.id
        token = _token_for(owner)

    response = client.get(
        f"/api/v1/courses/{course_id}",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    assert response.json()["data"]["multi_agent_task_id"] is None


def test_course_resource_endpoints_return_detail_payloads(client: TestClient):
    with TestingSessionLocal() as db:
        user = _create_user(db, "resource-user")
        course = _create_course_bundle(db, user)
        token = _token_for(user)

    headers = {"Authorization": f"Bearer {token}"}

    slides_response = client.get(f"/api/v1/courses/{course.id}/slides", headers=headers)
    slides_data = slides_response.json()["data"]
    assert slides_response.status_code == 200
    assert slides_data == {
        "course_id": course.id,
        "generation_task_id": None,
        "generation_task_status": None,
        "generation_running": False,
        "contract_version": "unversioned",
        "learner_segment": None,
        "resource_source": "unknown",
        "courseware_status": "fallback",
        "courseware_error": None,
        "courseware": None,
        "courseware_evidence": None,
        "current_slide_no": 2,
        "progress": 45.5,
        "slides": [
            {
                "slide_no": 1,
                "title": "Course Goal",
                "content_html": "<section><h1>Goal</h1></section>",
                "content_md": "Goal",
                "layout_type": "cover",
                "used_chunk_ids": [],
            },
            {
                "slide_no": 2,
                "title": "RAG Flow",
                "content_html": "<section><p>Retrieve then generate.</p></section>",
                "content_md": "Retrieve then generate.",
                "layout_type": "content",
                "used_chunk_ids": [],
            },
        ],
    }

    practice_response = client.get(
        f"/api/v1/courses/{course.id}/practice-guide",
        headers=headers,
    )
    practice_data = practice_response.json()["data"]
    assert practice_response.status_code == 200
    assert practice_data["practice_guide_id"] > 0
    assert practice_data["contract_version"] == "unversioned"
    assert practice_data["learner_segment"] is None
    assert practice_data["resource_source"] == "unknown"
    assert practice_data["title"] == "Build a local RAG demo"
    assert practice_data["objective"] == "Finish the retrieval and generation loop."
    assert practice_data["prerequisites"] == ["Python", "HTTP API"]
    assert practice_data["steps"] == [
        "Prepare docs: Select two short documents.",
        "Create index: Write chunks to a vector store.",
    ]
    assert practice_data["acceptance_criteria"] == ["Answers include references"]
    assert practice_data["common_errors"] == ["Empty retrieval: Check chunk size"]

    test_response = client.get(
        f"/api/v1/courses/{course.id}/test-items",
        headers=headers,
    )
    test_data = test_response.json()["data"]
    assert test_response.status_code == 200
    assert test_data == {
        "course_id": course.id,
        "contract_version": "unversioned",
        "learner_segment": None,
        "resource_source": "unknown",
        "assessment_title": "",
        "items": [
            {
                "id": test_data["items"][0]["id"],
                "question_type": "basic",
                "question": "What does retrieval do?",
                "options": ["A. Finds related context", "B. Changes CSS"],
                "difficulty": "easy",
                "score": 10,
            },
            {
                "id": test_data["items"][1]["id"],
                "question_type": "analysis",
                "question": "Which metric helps inspect answer quality?",
                "options": ["A. Faithfulness", "B. Border radius"],
                "difficulty": "medium",
                "score": 20,
            },
        ],
    }

    path_response = client.get(
        f"/api/v1/courses/{course.id}/learning-path",
        headers=headers,
    )
    path_data = path_response.json()["data"]
    assert path_response.status_code == 200
    source_summary = path_data.pop("generation_source")
    assert source_summary["contract_version"] == "1.0"
    assert source_summary["content_source"] == "unknown"
    assert source_summary["output_complete"] is False
    assert path_data == {
        "contract_version": "unversioned",
        "learner_segment": None,
        "resource_source": "unknown",
        "path_nodes": [
            {"order": 1, "title": "Understand RAG", "status": "completed"},
            {"order": 2, "title": "Build Demo", "status": "current"},
        ],
        "next_recommendation": "Finish the demo practice.",
    }


def test_phase5_slides_api_adds_strict_courseware_without_replacing_handout(
    client: TestClient,
):
    package = build_rule_rag_package("backend_developer")
    with TestingSessionLocal() as db:
        user = _create_user(db, "phase5-courseware-user")
        course = _create_course_bundle(db, user)
        persist_personalized_rag_package(
            db,
            course=course,
            user_id=user.id,
            package=package,
        )
        db.commit()
        course_id = course.id
        headers = {"Authorization": f"Bearer {_token_for(user)}"}

    data = client.get(
        f"/api/v1/courses/{course_id}/slides",
        headers=headers,
    ).json()["data"]

    assert data["courseware_status"] == "ready"
    assert data["courseware_error"] is None
    assert data["courseware"]["contract_version"] == "phase5.courseware.v1"
    assert data["courseware"]["learner_profile_id"] == "backend_developer"
    assert len(data["courseware"]["slides"]) == 14
    assert data["courseware_evidence"] == {
        "contract_version": "phase5.courseware-evidence.v1",
        "status": "not_available",
        "slides": [],
        "missing_points": [],
    }
    assert data["handout"] == package.handout.model_dump(mode="json")
    assert len(data["slides"]) == len(package.handout.chapters)


def test_slides_api_reports_generation_running_state(client: TestClient):
    with TestingSessionLocal() as db:
        user = _create_user(db, "slides-generation-state-user")
        course = _create_course_bundle(db, user)
        task = GenerationTask(
            user_id=user.id,
            status="running",
            current_stage="course_generation",
            progress=Decimal("60.00"),
            generation_options={},
            result_course_id=course.id,
        )
        db.add(task)
        db.flush()
        course.generation_task_id = task.id
        db.commit()
        course_id = course.id
        task_id = task.id
        token = _token_for(user)

    headers = {"Authorization": f"Bearer {token}"}
    running = client.get(
        f"/api/v1/courses/{course_id}/slides", headers=headers
    ).json()["data"]
    assert running["generation_task_id"] == task_id
    assert running["generation_task_status"] == "running"
    assert running["generation_running"] is True

    # 任务结束后开关自动翻 false，前端据此停止"生成中"轮询。
    with TestingSessionLocal() as db:
        db.get(GenerationTask, task_id).status = "completed"
        db.commit()

    completed = client.get(
        f"/api/v1/courses/{course_id}/slides", headers=headers
    ).json()["data"]
    assert completed["generation_task_status"] == "completed"
    assert completed["generation_running"] is False

    # 从未关联生成任务的课程（如种子数据）同样视为不在生成中。
    with TestingSessionLocal() as db:
        detached_course = _create_course_bundle(db, user)
        db.commit()
        detached_course_id = detached_course.id

    detached = client.get(
        f"/api/v1/courses/{detached_course_id}/slides", headers=headers
    ).json()["data"]
    assert detached["generation_task_id"] is None
    assert detached["generation_task_status"] is None
    assert detached["generation_running"] is False


def test_courseware_get_builds_projection_once_and_returns_sibling_overlay(
    client: TestClient,
    monkeypatch,
):
    from app.services import course_service

    package = build_rule_rag_package("backend_developer")
    with TestingSessionLocal() as db:
        user = _create_user(db, "phase6-courseware-overlay-user")
        course = _create_course_bundle(db, user)
        persist_personalized_rag_package(
            db,
            course=course,
            user_id=user.id,
            package=package,
        )
        db.commit()
        course_id = course.id
        headers = {"Authorization": f"Bearer {_token_for(user)}"}

    projection_calls = []
    sidecar_reads = []
    adapter_calls = []
    read_sentinel = object()
    real_projection = course_service.build_courseware_projection

    def tracking_projection(projected_package, *args, **kwargs):
        projection_calls.append(projected_package.model_dump(mode="json"))
        return real_projection(projected_package, *args, **kwargs)

    def forbidden_deck_wrapper(*_args, **_kwargs):
        raise AssertionError("Courseware GET must use the Projection V1 truth source")

    def read_sidecar(_db, *, course, phase4_package):
        sidecar_reads.append(
            (
                course.id,
                phase4_package.model_dump(mode="json"),
            )
        )
        return read_sentinel

    citation = CoursewareEvidenceCitation(
        chunk_id="knowledge://rag.md#task6a",
        chunk_version="1" * 64,
        document_title="RAG",
        heading="Grounding",
        heading_path=("RAG", "Grounding"),
        source_path="rag.md",
        excerpt="Canonical verified grounding excerpt.",
        parser_version="markdown-heading-v2",
        source_version="rag-source-v1",
        content_sha256="2" * 64,
        verification_status="verified",
    )
    expected_overlay = CoursewareEvidenceOverlay(
        status="supported",
        slides=(
            CoursewareSlideEvidence(
                slide_id="courseware-slide-05",
                status="supported",
                citations=(citation,),
            ),
        ),
    )

    def adapt(*, projection, sidecar_read, authority):
        adapter_calls.append((projection, sidecar_read, authority))
        return expected_overlay

    monkeypatch.setattr(
        course_service,
        "build_courseware_projection",
        tracking_projection,
        raising=False,
    )
    monkeypatch.setattr(
        course_service,
        "build_courseware_deck",
        forbidden_deck_wrapper,
        raising=False,
    )
    monkeypatch.setattr(
        course_service,
        "read_task_owned_evidence_sidecar",
        read_sidecar,
        raising=False,
    )
    monkeypatch.setattr(
        course_service,
        "adapt_courseware_evidence",
        adapt,
        raising=False,
    )

    database_writes = []

    def capture_database_write(
        connection,
        cursor,
        statement,
        parameters,
        context,
        executemany,
    ):
        del connection, cursor, parameters, context, executemany
        operation = statement.lstrip().split(None, 1)[0].upper()
        if operation in {"INSERT", "UPDATE", "DELETE", "REPLACE"}:
            database_writes.append(statement)

    event.listen(engine, "before_cursor_execute", capture_database_write)
    try:
        response = client.get(
            f"/api/v1/courses/{course_id}/slides",
            headers=headers,
        )
    finally:
        event.remove(engine, "before_cursor_execute", capture_database_write)

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["courseware_status"] == "ready"
    assert data["courseware"]["contract_version"] == "phase5.courseware.v1"
    assert data["courseware_evidence"] == expected_overlay.model_dump(mode="json")
    assert "courseware_evidence" not in data["courseware"]
    assert len(projection_calls) == 1
    assert sidecar_reads == [(course_id, package.model_dump(mode="json"))]
    assert len(adapter_calls) == 1
    assert adapter_calls[0][1] is read_sentinel
    assert adapter_calls[0][0].deck.model_dump(mode="json") == data["courseware"]
    assert isinstance(adapter_calls[0][2], DatabaseKnowledgeAuthority)
    assert database_writes == []


@pytest.mark.parametrize("evidence_status", ("missing", "isolated", "tampered"))
def test_courseware_get_closes_only_evidence_channel(
    client: TestClient,
    monkeypatch,
    evidence_status,
):
    from app.services import course_service

    package = build_rule_rag_package("backend_developer")
    with TestingSessionLocal() as db:
        user = _create_user(db, f"phase6-courseware-{evidence_status}-user")
        course = _create_course_bundle(db, user)
        persist_personalized_rag_package(
            db,
            course=course,
            user_id=user.id,
            package=package,
        )
        db.commit()
        course_id = course.id
        headers = {"Authorization": f"Bearer {_token_for(user)}"}

    monkeypatch.setattr(
        course_service,
        "read_task_owned_evidence_sidecar",
        lambda *_args, **_kwargs: TaskOwnedEvidenceSidecarRead(
            status=evidence_status
        ),
        raising=False,
    )

    response = client.get(
        f"/api/v1/courses/{course_id}/slides",
        headers=headers,
    )

    assert response.status_code == 200
    data = response.json()["data"]
    assert data["courseware_status"] == "ready"
    assert data["courseware"]["contract_version"] == "phase5.courseware.v1"
    assert data["courseware_evidence"] == {
        "contract_version": "phase5.courseware-evidence.v1",
        "status": evidence_status,
        "slides": [],
        "missing_points": [],
    }


def test_legacy_slides_api_returns_explicit_courseware_fallback(
    client: TestClient,
):
    with TestingSessionLocal() as db:
        user = _create_user(db, "phase5-legacy-user")
        course = _create_course_bundle(db, user)
        db.commit()
        course_id = course.id
        headers = {"Authorization": f"Bearer {_token_for(user)}"}

    data = client.get(
        f"/api/v1/courses/{course_id}/slides",
        headers=headers,
    ).json()["data"]

    assert data["courseware_status"] == "fallback"
    assert data["courseware"] is None
    assert data["courseware_evidence"] is None
    assert data["courseware_error"] is None
    assert len(data["slides"]) == 2


def test_phase5_slides_api_marks_courseware_unavailable_when_transform_fails(
    client: TestClient,
    monkeypatch,
):
    from app.services import course_service

    package = build_rule_rag_package("backend_developer")
    with TestingSessionLocal() as db:
        user = _create_user(db, "phase5-courseware-invalid-user")
        course = _create_course_bundle(db, user)
        persist_personalized_rag_package(
            db,
            course=course,
            user_id=user.id,
            package=package,
        )
        db.commit()
        course_id = course.id
        headers = {"Authorization": f"Bearer {_token_for(user)}"}

    def broken_build_courseware_projection(*args, **kwargs):
        raise ValueError("courseware contract broken")

    monkeypatch.setattr(
        course_service,
        "build_courseware_projection",
        broken_build_courseware_projection,
        raising=False,
    )

    data = client.get(
        f"/api/v1/courses/{course_id}/slides",
        headers=headers,
    ).json()["data"]

    assert data["courseware_status"] == "unavailable"
    assert data["courseware"] is None
    assert data["courseware_evidence"] is None
    assert data["courseware_error"] == "courseware_contract_invalid"


def test_phase5_slides_api_rejects_insufficient_source_and_preserves_slides(
    client: TestClient,
):
    source_package = build_rule_rag_package("backend_developer")
    chapters = []
    for chapter in source_package.handout.chapters:
        knowledge_tags = [
            tag
            for tag in chapter.knowledge_tags
            if tag != "vector_embedding"
        ]
        if not knowledge_tags:
            knowledge_tags = ["rag_overview"]
        chapters.append(
            chapter.model_copy(update={"knowledge_tags": knowledge_tags})
        )
    handout = source_package.handout.model_copy(update={"chapters": chapters})
    package = RagResourcePackage.model_validate(
        source_package.model_copy(update={"handout": handout}).model_dump(
            mode="json"
        )
    )

    with TestingSessionLocal() as db:
        user = _create_user(db, "phase5-courseware-insufficient-user")
        course = _create_course_bundle(db, user)
        persist_personalized_rag_package(
            db,
            course=course,
            user_id=user.id,
            package=package,
        )
        db.commit()
        course_id = course.id
        headers = {"Authorization": f"Bearer {_token_for(user)}"}

    data = client.get(
        f"/api/v1/courses/{course_id}/slides",
        headers=headers,
    ).json()["data"]

    assert data["courseware_status"] == "unavailable"
    assert data["courseware"] is None
    assert data["courseware_evidence"] is None
    assert data["courseware_error"] == "courseware_source_insufficient"
    assert [slide["title"] for slide in data["slides"]] == [
        chapter.title for chapter in package.handout.chapters
    ]


def test_phase5_slides_api_rejects_phase4_quality_failure_before_converter(
    client: TestClient,
    monkeypatch,
):
    from app.services import course_service

    def remove_source_attribution_tag(value):
        if isinstance(value, dict):
            return {
                key: remove_source_attribution_tag(item)
                for key, item in value.items()
            }
        if isinstance(value, list):
            return [
                remove_source_attribution_tag(item)
                for item in value
                if item != "source_attribution_display"
            ]
        return value

    source_package = build_rule_rag_package("backend_developer")
    package = RagResourcePackage.model_validate(
        remove_source_attribution_tag(source_package.model_dump(mode="json"))
    )

    with TestingSessionLocal() as db:
        user = _create_user(db, "phase5-courseware-quality-rejected-user")
        course = _create_course_bundle(db, user)
        persist_personalized_rag_package(
            db,
            course=course,
            user_id=user.id,
            package=package,
        )
        db.commit()

        gate = quality_gate_for_course(db, course=course)
        assert gate.status == "rejected"
        assert gate.can_start is False
        assert gate.missing_tags == ["source_attribution_display"]

        course_id = course.id
        headers = {
            "Authorization": f"Bearer {_token_for(user)}",
            "X-Request-ID": "phase5-courseware-quality-rejected-trace",
        }

    converter_inputs: list[dict[str, object]] = []
    real_build_courseware_projection = course_service.build_courseware_projection

    def tracking_build_courseware_projection(package, *args, **kwargs):
        converter_inputs.append(package.model_dump(mode="json"))
        return real_build_courseware_projection(package, *args, **kwargs)

    monkeypatch.setattr(
        course_service,
        "build_courseware_projection",
        tracking_build_courseware_projection,
    )

    database_writes: list[str] = []

    def capture_database_write(
        connection,
        cursor,
        statement,
        parameters,
        context,
        executemany,
    ):
        del connection, cursor, parameters, context, executemany
        operation = statement.lstrip().split(None, 1)[0].upper()
        if operation in {"INSERT", "UPDATE", "DELETE", "REPLACE"}:
            database_writes.append(statement)

    event.listen(engine, "before_cursor_execute", capture_database_write)
    try:
        response = client.get(
            f"/api/v1/courses/{course_id}/slides",
            headers=headers,
        )
    finally:
        event.remove(engine, "before_cursor_execute", capture_database_write)

    assert converter_inputs == []
    assert response.status_code == 409
    assert response.json() == {
        "code": 409,
        "message": "course_quality_rejected",
        "error": {},
        "trace_id": "phase5-courseware-quality-rejected-trace",
    }
    assert "phase5.courseware.v1" not in response.text
    assert "source_attribution_display" not in response.text
    assert database_writes == []

    with TestingSessionLocal() as db:
        persisted_package = load_personalized_rag_package(
            db,
            course=db.get(Course, course_id),
        )
        assert persisted_package is not None
        assert persisted_package.model_dump(mode="json") == package.model_dump(
            mode="json"
        )
        assert "source_attribution_display" not in persisted_package.model_dump_json()


def test_phase4_course_endpoints_read_validated_business_tables(
    client: TestClient,
    monkeypatch,
):
    from app.services import course_service

    package = build_rule_rag_package("backend_developer")
    with TestingSessionLocal() as db:
        user = _create_user(db, "phase4-course-user")
        course = _create_course_bundle(db, user)
        persist_personalized_rag_package(
            db,
            course=course,
            user_id=user.id,
            package=package,
        )
        db.commit()
        course_id = course.id
        token = _token_for(user)

    called_agent_keys: list[str] = []

    def guarded_agent_output(db, *, task_id, agent_key):
        called_agent_keys.append(agent_key)
        if agent_key in {"planning", "course_generation"}:
            raise AssertionError(
                "Phase 4 course content must come from business tables"
            )
        return {}

    monkeypatch.setattr(course_service, "_agent_output", guarded_agent_output)
    headers = {"Authorization": f"Bearer {token}"}

    detail_response = client.get(f"/api/v1/courses/{course_id}", headers=headers)
    slides_response = client.get(
        f"/api/v1/courses/{course_id}/slides", headers=headers
    )
    practice_response = client.get(
        f"/api/v1/courses/{course_id}/practice-guide", headers=headers
    )
    assessment_response = client.get(
        f"/api/v1/courses/{course_id}/test-items", headers=headers
    )
    path_response = client.get(
        f"/api/v1/courses/{course_id}/learning-path", headers=headers
    )
    assert all(
        response.status_code == 200
        for response in (
            detail_response,
            slides_response,
            practice_response,
            assessment_response,
            path_response,
        )
    )
    detail = detail_response.json()["data"]
    slides = slides_response.json()["data"]
    practice = practice_response.json()["data"]
    assessment = assessment_response.json()["data"]
    path = path_response.json()["data"]

    assert detail["resource_contract_version"] == "phase4.rag.v1"
    assert detail["quality_gate_version"] == "phase4.rag.quality.v1"
    assert detail["learner_segment"] == "backend_developer"
    assert detail["resource_sources"] == {
        "contract_version": "phase4.rag.v1",
        "handout": "rule_fallback",
        "practice": "rule_fallback",
        "assessment": "rule_fallback",
        "learning_path": "rule_fallback",
    }
    assert [chapter["title"] for chapter in detail["view"]["chapters"]] == [
        chapter.title for chapter in package.handout.chapters
    ]
    assert called_agent_keys == ["review"]

    assert slides["contract_version"] == "phase4.rag.v1"
    assert slides["learner_segment"] == "backend_developer"
    assert slides["resource_source"] == "rule_fallback"
    assert slides["handout"] == package.handout.model_dump(mode="json")
    assert all(item["used_chunk_ids"] == [] for item in slides["slides"])

    expected_guide = package.practice_guides[0]
    assert practice["contract_version"] == "phase4.rag.v1"
    assert practice["resource_source"] == "rule_fallback"
    assert practice["expected_deliverables"] == expected_guide.expected_deliverables
    assert practice["validation_criteria"] == expected_guide.validation_criteria
    assert practice["troubleshooting"] == [
        item.model_dump(mode="json") for item in expected_guide.troubleshooting
    ]

    assert assessment["contract_version"] == "phase4.rag.v1"
    assert assessment["assessment_title"] == package.assessment.title
    assert assessment["items"][0]["assessment_dimension"]
    assert assessment["items"][0]["knowledge_tags"]
    assert assessment["items"][0]["expected_capability"]
    assert assessment["items"][0]["contract_version"] == "phase4.rag.v1"
    assert assessment["items"][0]["resource_source"] == "rule_fallback"
    assert "answer" not in assessment["items"][0]
    assert "reference_answer" not in assessment["items"][0]
    assert "explanation" not in assessment["items"][0]

    assert path["contract_version"] == "phase4.rag.v1"
    assert path["resource_source"] == "rule_fallback"
    assert path["current_node_id"] == package.learning_path.current_node_id
    assert path["path_nodes"][-1]["required_deliverable"] == (
        package.learning_path.nodes[-1].required_deliverable
    )
    assert path["path_nodes"][-1]["next_node_id"] is None

    review_response = client.get(
        f"/api/v1/courses/{course.id}/review-report",
        headers=headers,
    )
    review_data = review_response.json()["data"]
    assert review_response.status_code == 200
    assert review_data == {
        "review_status": "passed",
        "risk_level": "not_measured",
        "hallucination_risk": None,
        "knowledge_coverage": None,
        "difficulty_match": None,
        "metrics_status": "not_measured",
        "summary": "课程审核指标尚未测量，暂不提供量化结论。",
        "issues": [],
        "revision_suggestions": [],
        "quality_gate_version": "phase4.rag.quality.v1",
        "quality_status": "approved",
        "quality_risk_level": "low",
        "quality_message": "课程资源已通过 Phase 4 质量门禁。",
        "can_start_learning": True,
        "can_generate_full": False,
    }


def test_course_review_report_marks_nullable_metrics_as_not_measured(
    client: TestClient,
):
    with TestingSessionLocal() as db:
        user = _create_user(db, "nullable-review-metrics-user")
        course = _create_course_bundle(db, user)
        task = GenerationTask(
            user_id=user.id,
            status="completed",
            current_stage="completed",
            progress=Decimal("100.00"),
            generation_options={},
            result_course_id=course.id,
        )
        db.add(task)
        db.flush()
        course.generation_task_id = task.id
        db.add(
            ReviewReport(
                course_id=course.id,
                task_id=task.id,
                review_status="passed",
                risk_level="low",
                hallucination_risk=Decimal("0.1200"),
                knowledge_coverage=None,
                difficulty_match=Decimal("0.9100"),
                summary="课程质量优秀。",
            )
        )
        db.commit()
        course_id = course.id
        token = _token_for(user)

    response = client.get(
        f"/api/v1/courses/{course_id}/review-report",
        headers={"Authorization": f"Bearer {token}"},
    )

    data = response.json()["data"]
    assert response.status_code == 200
    assert data["hallucination_risk"] == 0.12
    assert data["knowledge_coverage"] is None
    assert data["difficulty_match"] == 0.91
    assert data["metrics_status"] == "not_measured"
    assert data["summary"] == "课程审核指标尚未完整测量，暂不提供量化结论。"


def test_course_review_report_marks_complete_metrics_as_measured(client: TestClient):
    with TestingSessionLocal() as db:
        user = _create_user(db, "measured-review-metrics-user")
        course = _create_course_bundle(db, user)
        task = GenerationTask(
            user_id=user.id,
            status="completed",
            current_stage="completed",
            progress=Decimal("100.00"),
            generation_options={},
            result_course_id=course.id,
        )
        db.add(task)
        db.flush()
        course.generation_task_id = task.id
        db.add(
            ReviewReport(
                course_id=course.id,
                task_id=task.id,
                review_status="passed",
                risk_level="low",
                hallucination_risk=Decimal("0.0800"),
                knowledge_coverage=Decimal("0.8600"),
                difficulty_match=Decimal("0.9000"),
                summary="三项审核指标均已测量。",
            )
        )
        db.commit()
        course_id = course.id
        token = _token_for(user)

    response = client.get(
        f"/api/v1/courses/{course_id}/review-report",
        headers={"Authorization": f"Bearer {token}"},
    )

    data = response.json()["data"]
    assert response.status_code == 200
    assert data["hallucination_risk"] == 0.08
    assert data["knowledge_coverage"] == 0.86
    assert data["difficulty_match"] == 0.9
    assert data["metrics_status"] == "measured"
    assert data["summary"] == "三项审核指标均已测量。"


def test_public_course_allows_non_joined_user(client: TestClient):
    with TestingSessionLocal() as db:
        owner = _create_user(db, "public-owner")
        visitor = _create_user(db, "public-visitor")
        course = _create_course_bundle(db, owner, include_user_course=False)
        token = _token_for(visitor)

    response = client.get(
        f"/api/v1/courses/{course.id}",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    assert response.json()["data"]["course_id"] == course.id


def test_published_course_allows_anonymous_reader(client: TestClient):
    with TestingSessionLocal() as db:
        owner = _create_user(db, "anonymous-public-owner")
        course = _create_course_bundle(db, owner, include_user_course=False)

    response = client.get(
        f"/api/v1/courses/{course.id}",
        headers={"X-Request-ID": "course-public-trace-id"},
    )

    body = response.json()
    assert response.status_code == 200
    assert body["code"] == 200
    assert body["trace_id"] == "course-public-trace-id"
    assert body["data"]["course_id"] == course.id
    assert body["data"]["view"]["basicInfo"]["progress"] == 0


def test_joined_private_course_allows_user(client: TestClient):
    with TestingSessionLocal() as db:
        owner = _create_user(db, "private-owner")
        learner = _create_user(db, "private-learner")
        course = _create_course_bundle(db, owner, status="draft", include_user_course=False)
        db.add(
            UserCourse(
                user_id=learner.id,
                course_id=course.id,
                status="learning",
                progress=Decimal("12.00"),
                current_slide_no=1,
            )
        )
        db.commit()
        course_id = course.id
        token = _token_for(learner)

    response = client.get(
        f"/api/v1/courses/{course_id}/slides",
        headers={"Authorization": f"Bearer {token}"},
    )

    assert response.status_code == 200
    assert len(response.json()["data"]["slides"]) == 2


def test_private_course_denies_unjoined_user(client: TestClient):
    with TestingSessionLocal() as db:
        owner = _create_user(db, "denied-owner")
        visitor = _create_user(db, "denied-visitor")
        course = _create_course_bundle(db, owner, status="draft", include_user_course=False)
        token = _token_for(visitor)

    response = client.get(
        f"/api/v1/courses/{course.id}",
        headers={
            "Authorization": f"Bearer {token}",
            "X-Request-ID": "course-denied-trace-id",
        },
    )

    assert response.status_code == 403
    assert response.json() == {
        "code": 403,
        "message": "course access denied",
        "error": {},
        "trace_id": "course-denied-trace-id",
    }


def test_private_course_returns_404_for_anonymous_reader(client: TestClient):
    with TestingSessionLocal() as db:
        owner = _create_user(db, "anonymous-private-owner")
        course = _create_course_bundle(db, owner, status="draft", include_user_course=False)

    response = client.get(
        f"/api/v1/courses/{course.id}",
        headers={"X-Request-ID": "course-private-anonymous-trace-id"},
    )

    assert response.status_code == 404
    assert response.json() == {
        "code": 404,
        "message": "course not found",
        "error": {},
        "trace_id": "course-private-anonymous-trace-id",
    }


def test_course_detail_returns_404_when_course_missing(client: TestClient):
    with TestingSessionLocal() as db:
        user = _create_user(db, "missing-course-user")
        db.commit()
        token = _token_for(user)

    response = client.get(
        "/api/v1/courses/999",
        headers={
            "Authorization": f"Bearer {token}",
            "X-Request-ID": "course-missing-trace-id",
        },
    )

    assert response.status_code == 404
    assert response.json() == {
        "code": 404,
        "message": "course not found",
        "error": {},
        "trace_id": "course-missing-trace-id",
    }


def _create_user(db: Session, username: str, role: str = "user") -> UserAccount:
    user = UserAccount(
        username=username,
        password_hash=hash_password("123456"),
        role=role,
        status="active",
    )
    db.add(user)
    db.flush()
    return user


def _token_for(user: UserAccount) -> str:
    return create_access_token(subject=user.id, role=user.role)


def _generation_source_summary() -> dict[str, object]:
    return build_generation_source_summary(
        stage_records=[
            {
                "stage_code": stage_code,
                "source": "llm",
                "execution_mode": "live",
                "provider": "openai_compatible",
                "model": "approved-model",
                "attempt_count": 1,
                "output_complete": True,
                "contributes_to_result": True,
            }
            for stage_code in REQUIRED_LLM_STAGES
        ],
        profile_source="questionnaire",
        current_stage="completed",
        output_complete=True,
    )


def _create_course_bundle(
    db: Session,
    user: UserAccount,
    *,
    status: str = "published",
    include_user_course: bool = True,
) -> Course:
    course = Course(
        user_id=user.id,
        title="RAG Demo Course",
        domain="AI",
        topic="RAG",
        difficulty="medium",
        summary="Build a minimal RAG demo.",
        target_level="Demo",
        status=status,
        review_status="passed",
    )
    db.add(course)
    db.flush()

    db.add_all(
        [
            CourseSlide(
                course_id=course.id,
                slide_no=1,
                title="Course Goal",
                content_md="Goal",
                content_html="<section><h1>Goal</h1></section>",
                layout_type="cover",
                used_chunk_ids=[],
            ),
            CourseSlide(
                course_id=course.id,
                slide_no=2,
                title="RAG Flow",
                content_md="Retrieve then generate.",
                content_html="<section><p>Retrieve then generate.</p></section>",
                layout_type="content",
                used_chunk_ids=[],
            ),
        ]
    )
    db.add(
        PracticeGuide(
            course_id=course.id,
            title="Build a local RAG demo",
            objective="Finish the retrieval and generation loop.",
            prerequisites=["Python", "HTTP API"],
            steps=[
                {
                    "order": 1,
                    "title": "Prepare docs",
                    "description": "Select two short documents.",
                },
                {
                    "order": 2,
                    "title": "Create index",
                    "description": "Write chunks to a vector store.",
                },
            ],
            example_code="query = 'What is RAG?'",
            acceptance_criteria=["Answers include references"],
            common_errors=[
                {"error": "Empty retrieval", "hint": "Check chunk size"},
            ],
            troubleshooting=[],
        )
    )
    db.add_all(
        [
            CourseTestItem(
                course_id=course.id,
                question_type="basic",
                question="What does retrieval do?",
                options=[
                    {"label": "A", "text": "Finds related context"},
                    {"label": "B", "text": "Changes CSS"},
                ],
                answer="A",
                explanation="Retrieval finds useful context.",
                knowledge_tags=["RAG"],
                difficulty="easy",
                score=10,
            ),
            CourseTestItem(
                course_id=course.id,
                question_type="analysis",
                question="Which metric helps inspect answer quality?",
                options=[
                    {"label": "A", "text": "Faithfulness"},
                    {"label": "B", "text": "Border radius"},
                ],
                answer="A",
                explanation="Faithfulness checks whether answers follow context.",
                knowledge_tags=["Evaluation"],
                difficulty="medium",
                score=20,
            ),
        ]
    )
    db.add(
        LearningPath(
            course_id=course.id,
            user_id=user.id,
            path_nodes=[
                {"order": 1, "title": "Understand RAG", "status": "completed"},
                {"order": 2, "title": "Build Demo", "status": "current"},
            ],
            current_node="Build Demo",
            next_recommendation="Finish the demo practice.",
        )
    )
    if include_user_course:
        db.add(
            UserCourse(
                user_id=user.id,
                course_id=course.id,
                status="learning",
                progress=Decimal("45.50"),
                current_slide_no=2,
            )
        )

    db.commit()
    db.refresh(course)
    return course
