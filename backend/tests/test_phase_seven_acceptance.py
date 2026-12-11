from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.base import Base
from app.models.course import Course, CourseSlide
from app.models.generation import AgentLog, GenerationTask, ReviewReport
from app.models.profile import ProfileUpdateLog
from app.models.user import UserAccount
from scripts import seed_demo_data


REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("app_env", ["production", "formal", "competition"])
def test_formal_competition_mode_never_enters_legacy_seed_when_rag_seed_disabled(
    app_env,
    monkeypatch,
    capsys,
):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    testing_session_local = sessionmaker(
        autocommit=False,
        autoflush=False,
        bind=engine,
        class_=Session,
        future=True,
    )
    Base.metadata.create_all(bind=engine)
    monkeypatch.setattr(seed_demo_data, "SessionLocal", testing_session_local)
    monkeypatch.setattr(
        seed_demo_data,
        "get_settings",
        lambda: SimpleNamespace(
            app_env=app_env,
            enable_rag_demo_seed=False,
        ),
    )
    monkeypatch.setitem(
        seed_demo_data.DEMO_STUDENT,
        "password",
        "present-but-forbidden-student-password",
    )
    monkeypatch.setitem(
        seed_demo_data.DEMO_ADMIN,
        "password",
        "present-but-forbidden-admin-password",
    )
    try:
        seed_demo_data.main()
        output = capsys.readouterr().out.lower()
        assert "disabled" in output
        assert "legacy" in output
        with testing_session_local() as db:
            assert db.query(UserAccount).count() == 0
            assert db.query(Course).count() == 0
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_phase_seven_acceptance_documents_cover_operational_handoff():
    required_docs = {
        "docs/阶段七成熟版产品化与演示验收说明.md": [
            "真实大模型配置",
            "LLM_PROVIDER",
            "OPENAI_COMPATIBLE_BASE_URL",
            "python scripts/seed_demo_data.py",
            "demo_student",
            "登录",
            "反馈",
        ],
        "docs/阶段七演示脚本与异常处理说明.md": [
            "演示脚本",
            "异常处理",
            "模型不可用",
            "schema",
            "不会自动改写课程",
        ],
        "docs/阶段七测试与质量报告.md": [
            "核心测试集",
            "python -m pytest",
            "npm run build",
            "多 Agent 协同过程可见",
            "知识来源",
            "决策理由",
        ],
        "docs/阶段七技术创新说明.md": [
            "多 Agent 交叉验证与辩论",
            "知识溯源",
            "动态画像",
            "资源匹配报告",
        ],
    }

    for relative_path, required_terms in required_docs.items():
        document_path = REPO_ROOT / relative_path
        assert document_path.exists(), f"missing phase seven document: {relative_path}"
        document_text = document_path.read_text(encoding="utf-8")
        for term in required_terms:
            assert term in document_text, f"{relative_path} must mention {term}"


def test_demo_seed_persists_traceability_evidence_for_phase_seven():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    testing_session_local = sessionmaker(
        autocommit=False,
        autoflush=False,
        bind=engine,
        class_=Session,
        future=True,
    )
    Base.metadata.create_all(bind=engine)

    try:
        with testing_session_local() as db:
            student = seed_demo_data.upsert_user(db, seed_demo_data.DEMO_STUDENT)
            courses = [
                seed_demo_data.upsert_demo_course(db, student.id, item)
                for item in seed_demo_data.DEMO_COURSES
            ]
            profile = seed_demo_data.upsert_demo_profile(db, student.id)
            seed_demo_data.sync_learning_records(db, student.id, courses)
            seed_demo_data.upsert_phase_seven_traceability(
                db,
                user_id=student.id,
                profile_id=profile.id,
                course=courses[0],
            )
            db.commit()
            course_id = courses[0].id
            user_id = student.id

        with testing_session_local() as db:
            course = db.get(Course, course_id)
            task = db.scalar(
                select(GenerationTask).where(
                    GenerationTask.user_id == user_id,
                    GenerationTask.result_course_id == course_id,
                )
            )
            logs = db.scalars(
                select(AgentLog).where(AgentLog.task_id == task.id).order_by(AgentLog.id)
            ).all()
            report = db.scalar(
                select(ReviewReport).where(ReviewReport.task_id == task.id)
            )
            profile_logs = db.scalars(
                select(ProfileUpdateLog).where(ProfileUpdateLog.user_id == user_id)
            ).all()
            slides = db.scalars(
                select(CourseSlide).where(CourseSlide.course_id == course_id)
            ).all()

        assert course is not None
        assert course.generation_task_id == task.id
        assert task.status == "completed"
        assert task.current_stage == "decision"
        assert task.generation_options["phase"] == "phase_seven_acceptance_demo"
        assert [log.agent_key for log in logs] == [
            "target_recognition",
            "diagnosis",
            "retrieval",
            "planning",
            "course_generation",
            "practice_test",
            "review",
            "decision",
        ]
        assert all(log.status == "success" for log in logs)
        decision_log = logs[-1]
        assert decision_log.output_data["scores"]
        assert decision_log.output_data["debates"]
        assert decision_log.output_data["votes"]
        assert decision_log.output_data["arbitration"]["decision"] == "通过演示验收"
        assert report is not None
        assert report.review_status == "passed"
        assert report.knowledge_coverage >= Decimal("0.7500")
        assert any(slide.used_chunk_ids for slide in slides)
        assert any(
            log.update_reason == "feedback_loop:demo_acceptance"
            for log in profile_logs
        )
    finally:
        Base.metadata.drop_all(bind=engine)
