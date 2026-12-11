from __future__ import annotations

import sys
import logging
import os
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from app.core.security import hash_password  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.models.course import (  # noqa: E402
    Course,
    CourseSlide,
    CourseTestItem,
    LearningRecord,
    LearningPath,
    PracticeGuide,
    UserCourse,
)
from app.models.generation import AgentLog, GenerationTask, LearningGoal, ReviewReport  # noqa: E402
from app.models.profile import (  # noqa: E402
    LearnerProfile,
    ProfileUpdateLog,
    QuestionnaireAnswer,
)
from app.models.user import UserAccount  # noqa: E402
from app.services.rag_demo_seed_service import seed_rag_demo_profiles  # noqa: E402


logging.getLogger("passlib.handlers.bcrypt").setLevel(logging.ERROR)


DEMO_STUDENT = {
    "username": "demo_student",
    "email": "demo_student@example.com",
    "password": os.getenv("DEMO_STUDENT_PASSWORD", ""),
    "nickname": "演示学员",
    "role": "user",
}

DEMO_ADMIN = {
    "username": "demo_admin",
    "email": "demo_admin@example.com",
    "password": os.getenv("DEMO_ADMIN_PASSWORD", ""),
    "nickname": "演示管理员",
    "role": "admin",
}


DEMO_PROFILE = {
    "education_level": "本科",
    "major": "计算机科学与技术",
    "grade": "大三",
    "skill_tags": ["Vue 3", "TypeScript", "Python", "SQL"],
    "project_experience": "完成过课程管理小项目，熟悉前端页面与接口联调。",
    "learning_goal": "能够独立完成多智能体个性化学习平台的用户端闭环。",
    "target_level": "能完成可运行 Demo",
    "learning_preference": {
        "style": "project_based",
        "pace": "step_by_step",
        "content_types": ["slides", "practice", "test"],
    },
    "weekly_time": "6-8 小时",
    "current_level": "入门到中级",
    "ability_scores": {
        "基础概念": 78,
        "架构设计": 64,
        "工程实践": 72,
        "工具使用": 70,
        "性能调优": 48,
    },
    "weak_points": ["数据库建模", "接口联调", "RAG 评估"],
    "strong_points": ["页面实现", "TypeScript 类型整理", "学习复盘"],
    "recommended_difficulty": "中级",
}


DEMO_QUESTIONNAIRE_ANSWERS = {
    "educationLevel": "本科",
    "major": "计算机科学与技术",
    "grade": "大三",
    "skills": ["Vue 3", "TypeScript", "Python", "SQL"],
    "projectExperience": "完成过课程管理小项目，熟悉前端页面与接口联调。",
    "learningGoal": "能够独立完成多智能体个性化学习平台的用户端闭环。",
    "targetLevel": "能完成可运行 Demo",
    "learningPreference": {
        "style": "project_based",
        "pace": "step_by_step",
        "contentTypes": ["slides", "practice", "test"],
    },
    "weeklyTime": "6-8 小时",
}


DEMO_COURSES: list[dict[str, Any]] = [
    {
        "course": {
            "title": "RAG 应用入门：从检索到生成",
            "domain": "人工智能",
            "topic": "RAG",
            "difficulty": "入门到中级",
            "summary": "围绕检索增强生成的核心流程，完成一个可解释、可调试的小型问答 Demo。",
            "target_level": "能完成可运行Demo",
            "status": "published",
            "review_status": "passed",
        },
        "user_course": {
            "status": "learning",
            "progress": Decimal("38.00"),
            "current_slide_no": 2,
        },
        "slides": [
            {
                "slide_no": 1,
                "title": "为什么需要 RAG",
                "content_md": "RAG 将外部知识检索与大模型生成结合，降低幻觉并提升可追溯性。",
                "content_html": (
                    "<section><h1>为什么需要 RAG</h1>"
                    "<p>RAG 将外部知识检索与大模型生成结合，适合知识更新快、答案需要溯源的场景。</p>"
                    "<ul><li>先检索相关资料</li><li>再组织上下文</li><li>最后生成回答</li></ul></section>"
                ),
                "layout_type": "cover",
                "used_chunk_ids": [],
            },
            {
                "slide_no": 2,
                "title": "最小 RAG 流程",
                "content_md": "拆分文档、向量化、召回、重排、生成，是常见 RAG 管线。",
                "content_html": (
                    "<section><h2>最小 RAG 流程</h2>"
                    "<ol><li>文档切片</li><li>向量入库</li><li>用户问题检索</li>"
                    "<li>拼接上下文</li><li>调用模型生成答案</li></ol></section>"
                ),
                "layout_type": "process",
                "used_chunk_ids": [],
            },
            {
                "slide_no": 3,
                "title": "调试与评估",
                "content_md": "关注召回命中率、上下文质量、答案忠实度和用户满意度。",
                "content_html": (
                    "<section><h2>调试与评估</h2>"
                    "<p>优先检查检索结果是否覆盖问题关键点，再评估生成内容是否忠于上下文。</p></section>"
                ),
                "layout_type": "summary",
                "used_chunk_ids": [],
            },
        ],
        "practice": {
            "title": "搭建一个本地知识问答 Demo",
            "objective": "使用 3 篇短文档完成文档切片、向量检索和答案生成的最小闭环。",
            "prerequisites": ["Python 基础", "了解 HTTP API 调用"],
            "steps": [
                {"order": 1, "title": "准备文档", "description": "选择 3 篇课程说明或产品文档。"},
                {"order": 2, "title": "构建索引", "description": "将文档切片并写入向量数据库。"},
                {"order": 3, "title": "完成问答", "description": "根据检索片段生成带引用的回答。"},
            ],
            "example_code": "query = 'RAG 适合解决什么问题？'\n# retrieve -> build context -> generate",
            "acceptance_criteria": ["能返回答案", "答案包含引用来源", "能解释一次错误召回"],
            "common_errors": [
                {"error": "召回内容不相关", "hint": "检查切片粒度和 embedding 字段。"},
                {"error": "回答没有引用", "hint": "在提示词中要求输出来源。"},
            ],
            "troubleshooting": [
                {"issue": "答案过长", "solution": "限制上下文数量并要求分点输出。"}
            ],
        },
        "test_items": [
            {
                "question_type": "基础理解",
                "question": "RAG 中检索步骤的主要作用是什么？",
                "options": [
                    {"label": "A", "text": "生成随机答案"},
                    {"label": "B", "text": "找到与问题相关的外部知识"},
                    {"label": "C", "text": "替代所有模型推理"},
                    {"label": "D", "text": "压缩用户问题"},
                ],
                "answer": "B",
                "explanation": "检索步骤负责从知识库中找到与问题相关的上下文。",
                "knowledge_tags": ["RAG", "检索"],
                "difficulty": "入门",
                "score": 10,
            },
            {
                "question_type": "应用分析",
                "question": "如果答案经常引用无关资料，优先应该检查哪个环节？",
                "options": [
                    {"label": "A", "text": "检索召回质量"},
                    {"label": "B", "text": "页面颜色"},
                    {"label": "C", "text": "用户昵称"},
                    {"label": "D", "text": "课程封面"},
                ],
                "answer": "A",
                "explanation": "引用无关资料通常说明召回结果或重排策略存在问题。",
                "knowledge_tags": ["RAG", "评估"],
                "difficulty": "中级",
                "score": 10,
            },
        ],
        "path": {
            "path_nodes": [
                {"order": 1, "title": "理解 RAG 基础概念", "status": "completed"},
                {"order": 2, "title": "搭建最小问答流程", "status": "current"},
                {"order": 3, "title": "完成调试与评估", "status": "pending"},
            ],
            "current_node": "搭建最小问答流程",
            "next_recommendation": "先记录一次错误召回案例，再调整切片粒度。",
        },
    },
    {
        "course": {
            "title": "Vue 3 课程页面数据接入",
            "domain": "前端开发",
            "topic": "Vue 3",
            "difficulty": "入门到中级",
            "summary": "学习如何把页面 mock 数据逐步迁移到 API service，保持 UI 稳定。",
            "target_level": "能独立完成练习",
            "status": "published",
            "review_status": "passed",
        },
        "user_course": {
            "status": "saved",
            "progress": Decimal("0.00"),
            "current_slide_no": 1,
        },
        "slides": [
            {
                "slide_no": 1,
                "title": "页面不要直接依赖 mock",
                "content_md": "页面层调用 service，mock 通过 adapter 回退。",
                "content_html": (
                    "<section><h1>页面不要直接依赖 mock</h1>"
                    "<p>页面只关心业务数据，具体来自真实接口还是 mock adapter 由 API 层决定。</p></section>"
                ),
                "layout_type": "cover",
                "used_chunk_ids": [],
            },
            {
                "slide_no": 2,
                "title": "类型先行",
                "content_md": "先定义响应类型，再改 service 和页面逻辑。",
                "content_html": (
                    "<section><h2>类型先行</h2>"
                    "<p>稳定的 TypeScript 类型可以让页面迁移更可控，也方便后续接口联调。</p></section>"
                ),
                "layout_type": "content",
                "used_chunk_ids": [],
            },
        ],
        "practice": {
            "title": "把课程列表改为 service 调用",
            "objective": "保留现有 UI 样式，将课程列表数据来源迁移到 API service。",
            "prerequisites": ["Vue 3", "TypeScript", "axios 基础"],
            "steps": [
                {"order": 1, "title": "定义课程列表类型", "description": "在 API 类型文件中补齐课程摘要字段。"},
                {"order": 2, "title": "实现 service", "description": "新增获取课程列表的方法。"},
                {"order": 3, "title": "替换页面 import", "description": "页面不再直接导入 mock 数据。"},
            ],
            "example_code": "const courses = await courseService.getMyCourses()",
            "acceptance_criteria": ["构建通过", "页面样式无明显变化", "mock 开关仍可回退"],
            "common_errors": [
                {"error": "页面字段为空", "hint": "检查接口响应映射。"}
            ],
            "troubleshooting": [
                {"issue": "类型不匹配", "solution": "让 service 负责适配后端字段。"}
            ],
        },
        "test_items": [
            {
                "question_type": "基础理解",
                "question": "页面层逐步去 mock 时，推荐依赖哪一层？",
                "options": [
                    {"label": "A", "text": "src/data"},
                    {"label": "B", "text": "src/mock"},
                    {"label": "C", "text": "src/api service"},
                    {"label": "D", "text": "浏览器缓存"},
                ],
                "answer": "C",
                "explanation": "页面应调用 API service，由 service 决定真实接口或 mock adapter。",
                "knowledge_tags": ["Vue", "接口接入"],
                "difficulty": "入门",
                "score": 10,
            }
        ],
        "path": {
            "path_nodes": [
                {"order": 1, "title": "梳理页面字段", "status": "pending"},
                {"order": 2, "title": "定义 API 类型", "status": "pending"},
                {"order": 3, "title": "接入 service", "status": "pending"},
            ],
            "current_node": "梳理页面字段",
            "next_recommendation": "先记录页面实际使用字段，再设计接口响应类型。",
        },
    },
    {
        "course": {
            "title": "学习记录分析与薄弱点定位",
            "domain": "学习分析",
            "topic": "学习记录",
            "difficulty": "中级",
            "summary": "使用学习时长、进度、测试分数和薄弱点，为后续推荐打基础。",
            "target_level": "能完成项目交付",
            "status": "published",
            "review_status": "passed",
        },
        "user_course": {
            "status": "completed",
            "progress": Decimal("100.00"),
            "current_slide_no": 3,
        },
        "slides": [
            {
                "slide_no": 1,
                "title": "学习记录能回答什么",
                "content_md": "学习记录可以反映投入、进度、掌握度和薄弱点。",
                "content_html": (
                    "<section><h1>学习记录能回答什么</h1>"
                    "<p>学习时长、课件进度和测试结果能共同描述一次学习过程。</p></section>"
                ),
                "layout_type": "cover",
                "used_chunk_ids": [],
            },
            {
                "slide_no": 2,
                "title": "薄弱点如何沉淀",
                "content_md": "测试错题和反馈可共同汇总为 weak_points。",
                "content_html": (
                    "<section><h2>薄弱点如何沉淀</h2>"
                    "<p>错题标签、测试解析和用户反馈都可以作为画像更新的证据。</p></section>"
                ),
                "layout_type": "content",
                "used_chunk_ids": [],
            },
            {
                "slide_no": 3,
                "title": "形成下一步建议",
                "content_md": "基于薄弱点给出下一步练习和复习路径。",
                "content_html": (
                    "<section><h2>形成下一步建议</h2>"
                    "<p>推荐应优先覆盖高频薄弱点，并保持任务足够小。</p></section>"
                ),
                "layout_type": "summary",
                "used_chunk_ids": [],
            },
        ],
        "practice": {
            "title": "设计一次学习记录汇总",
            "objective": "根据一门课程的学习过程，输出进度、分数和薄弱点摘要。",
            "prerequisites": ["数据库基础", "JSON 数据理解"],
            "steps": [
                {"order": 1, "title": "收集记录", "description": "读取学习时长、进度和当前课件页。"},
                {"order": 2, "title": "合并测试结果", "description": "根据错题标签识别薄弱点。"},
                {"order": 3, "title": "输出建议", "description": "给出下一次学习的优先任务。"},
            ],
            "example_code": "weak_points = ['向量数据库', '接口联调']",
            "acceptance_criteria": ["能展示进度", "能展示测试分数", "能列出薄弱点"],
            "common_errors": [
                {"error": "薄弱点为空", "hint": "确认测试提交中包含 weak_points。"}
            ],
            "troubleshooting": [
                {"issue": "记录重复", "solution": "按用户、课程和时间窗口聚合。"}
            ],
        },
        "test_items": [
            {
                "question_type": "应用分析",
                "question": "定位薄弱点时，最直接可用的数据通常来自哪里？",
                "options": [
                    {"label": "A", "text": "测试错题与知识标签"},
                    {"label": "B", "text": "登录背景图"},
                    {"label": "C", "text": "浏览器窗口大小"},
                    {"label": "D", "text": "课程标题颜色"},
                ],
                "answer": "A",
                "explanation": "测试错题和知识标签能直接反映学习者没有掌握的知识点。",
                "knowledge_tags": ["学习记录", "薄弱点"],
                "difficulty": "中级",
                "score": 10,
            }
        ],
        "path": {
            "path_nodes": [
                {"order": 1, "title": "理解记录字段", "status": "completed"},
                {"order": 2, "title": "分析测试提交", "status": "completed"},
                {"order": 3, "title": "输出复习建议", "status": "completed"},
            ],
            "current_node": "输出复习建议",
            "next_recommendation": "进入下一门课程前，先复盘薄弱知识点。",
        },
    },
]


PHASE_SEVEN_DEMO_GOAL = {
    "raw_input": "我想学习 RAG 应用开发，并完成一个知识库问答 Demo",
    "domain": "人工智能",
    "topic": "RAG",
    "target_depth": "完成可运行 Demo",
    "intent_type": "项目实操",
    "confidence": Decimal("0.9200"),
    "confirmed": True,
}


PHASE_SEVEN_KNOWLEDGE_CHUNKS = [
    "knowledge://rag_knowledge_base_demo.md#rag-overview",
    "knowledge://rag_knowledge_base_demo.md#chunking-retrieval",
    "knowledge://rag_knowledge_base_demo.md#fastapi-acceptance",
]


PHASE_SEVEN_AGENT_LOGS = [
    {
        "agent_key": "target_recognition",
        "agent_name": "目标识别 Agent",
        "summary": "识别为 RAG 项目实操型学习目标，目标深度为完成可运行 Demo。",
        "output_data": {
            "scores": {"intent_confidence": 0.92},
            "source": "demo_acceptance_seed",
            "fallback_used": False,
        },
    },
    {
        "agent_key": "diagnosis",
        "agent_name": "学情诊断 Agent",
        "summary": "学习者前端基础较好，后端与 RAG 评估需要补强。",
        "output_data": {
            "scores": {"profile_match": 0.84, "difficulty_match": 0.78},
            "profile_summary": {
                "recommended_difficulty": "中级",
                "weak_points": ["数据库建模", "接口联调", "RAG 评估"],
            },
            "fallback_used": False,
        },
    },
    {
        "agent_key": "retrieval",
        "agent_name": "知识检索 Agent",
        "summary": "命中 RAG、文档切分、向量检索和 FastAPI 验收相关片段。",
        "output_data": {
            "source": "markdown_knowledge_base",
            "knowledge_insufficient": False,
            "retrieved_chunks": [
                {
                    "chunk_id": PHASE_SEVEN_KNOWLEDGE_CHUNKS[0],
                    "title": "RAG 基础",
                    "score": 0.91,
                },
                {
                    "chunk_id": PHASE_SEVEN_KNOWLEDGE_CHUNKS[1],
                    "title": "文档切分与向量检索",
                    "score": 0.88,
                },
                {
                    "chunk_id": PHASE_SEVEN_KNOWLEDGE_CHUNKS[2],
                    "title": "FastAPI 问答接口验收",
                    "score": 0.82,
                },
            ],
            "scores": {"knowledge_coverage": 0.86},
            "fallback_used": False,
        },
    },
    {
        "agent_key": "planning",
        "agent_name": "课程规划 Agent",
        "summary": "规划为概念、最小流程、调试验收三个演示节点。",
        "output_data": {
            "scores": {"structure_integrity": 0.87},
            "path": ["理解 RAG 基础概念", "搭建最小问答流程", "完成调试与评估"],
            "fallback_used": False,
        },
    },
    {
        "agent_key": "course_generation",
        "agent_name": "课程生成 Agent",
        "summary": "生成课程课件、实操指南、测评题和学习路径。",
        "output_data": {
            "scores": {"resource_completeness": 0.9, "source_traceability": 0.86},
            "used_chunk_ids": PHASE_SEVEN_KNOWLEDGE_CHUNKS,
            "fallback_used": False,
        },
    },
    {
        "agent_key": "practice_test",
        "agent_name": "练习测评 Agent",
        "summary": "测评覆盖检索作用、召回质量和实操验收标准。",
        "output_data": {
            "scores": {"assessment_alignment": 0.85},
            "weak_point_checks": ["检索", "评估", "FastAPI 验收"],
            "fallback_used": False,
        },
    },
    {
        "agent_key": "review",
        "agent_name": "质量审核 Agent",
        "summary": "知识覆盖、难度匹配和幻觉风险均达到演示验收阈值。",
        "output_data": {
            "scores": {
                "knowledge_coverage": 0.86,
                "difficulty_match": 0.82,
                "hallucination_control": 0.91,
            },
            "review_status": "passed",
            "fallback_used": False,
        },
    },
    {
        "agent_key": "decision",
        "agent_name": "决策仲裁 Agent",
        "summary": "综合评分、争议和投票后通过成熟版演示验收。",
        "output_data": {
            "scores": {
                "profile_match": 0.84,
                "knowledge_coverage": 0.86,
                "resource_completeness": 0.9,
                "feedback_loop": 0.88,
            },
            "debates": [
                {
                    "topic": "是否进入演示验收",
                    "support": "生成链路、报告和反馈闭环均可追溯。",
                    "concern": "真实模型不可用时需要明确降级说明。",
                    "conclusion": "允许演示，但必须展示 fallback 原因和配置项。",
                }
            ],
            "votes": [
                {"agent": "学情诊断 Agent", "vote": "pass", "reason": "画像证据充足"},
                {"agent": "知识检索 Agent", "vote": "pass", "reason": "知识来源可追溯"},
                {"agent": "质量审核 Agent", "vote": "pass", "reason": "风险处于低位"},
            ],
            "arbitration": {
                "decision": "通过演示验收",
                "reason": "闭环、追溯、审核和动态推荐均有演示证据。",
                "next_action": "使用固定 demo 账号完成登录到反馈更新的验收脚本。",
            },
            "fallback_used": False,
        },
    },
]


def main() -> None:
    try:
        with SessionLocal() as db:
            settings = get_settings()
            if settings.enable_rag_demo_seed:
                bundles = seed_rag_demo_profiles(
                    db,
                    enabled=True,
                    usernames={
                        "beginner": settings.rag_demo_seed_beginner_username,
                        "backend_developer": (
                            settings.rag_demo_seed_backend_developer_username
                        ),
                        "knowledge_operator": (
                            settings.rag_demo_seed_knowledge_operator_username
                        ),
                    },
                    password=settings.rag_demo_seed_password,
                )
                print(
                    "Versioned RAG demo Seed completed for: "
                    + ", ".join(item["seed_key"] for item in bundles)
                )
                return

            if str(settings.app_env or "").strip().lower() in {
                "production",
                "formal",
                "competition",
            }:
                print(
                    "Versioned RAG demo Seed is disabled; legacy Phase 7 Seed "
                    "is forbidden in formal competition mode."
                )
                return

            if not DEMO_STUDENT["password"] or not DEMO_ADMIN["password"]:
                raise RuntimeError(
                    "legacy demo credentials must be supplied at runtime via "
                    "DEMO_STUDENT_PASSWORD and DEMO_ADMIN_PASSWORD"
                )

            # The student demo password is published for review, so the admin
            # account must never reuse it; otherwise publishing the student
            # credential would also hand out management-console access.
            if DEMO_STUDENT["password"] == DEMO_ADMIN["password"]:
                raise RuntimeError(
                    "DEMO_ADMIN_PASSWORD must differ from DEMO_STUDENT_PASSWORD: "
                    "the student demo password is public, so reusing it for the "
                    "admin account would expose management access."
                )

            student = upsert_user(db, DEMO_STUDENT)
            admin = upsert_user(db, DEMO_ADMIN)

            courses = [upsert_demo_course(db, student.id, item) for item in DEMO_COURSES]
            profile = upsert_demo_profile(db, student.id)
            sync_learning_records(db, student.id, courses)
            if courses:
                upsert_phase_seven_traceability(
                    db,
                    user_id=student.id,
                    profile_id=profile.id,
                    course=courses[0],
                )

            db.commit()

            print("Seed demo data completed.")
            print(
                f"Users: {student.username} / {admin.username}; "
                f"courses: {', '.join(course.title for course in courses)}"
            )
    except OperationalError as exc:
        print("Seed failed: database tables are not ready.")
        print("Run `python -m alembic upgrade head` in backend first.")
        raise SystemExit(1) from exc


def upsert_user(db: Session, payload: dict[str, Any]) -> UserAccount:
    user = db.scalar(
        select(UserAccount).where(UserAccount.username == payload["username"])
    )
    if user is None:
        user = UserAccount(
            username=payload["username"],
            password_hash=hash_password(payload["password"]),
        )
        db.add(user)
    else:
        user.password_hash = hash_password(payload["password"])

    user.email = payload["email"]
    user.nickname = payload["nickname"]
    user.role = payload["role"]
    user.status = "active"
    db.flush()
    return user


def upsert_demo_course(
    db: Session,
    user_id: int,
    payload: dict[str, Any],
) -> Course:
    course_payload = payload["course"]
    course = db.scalar(
        select(Course).where(
            Course.user_id == user_id,
            Course.title == course_payload["title"],
        )
    )
    if course is None:
        course = Course(user_id=user_id, title=course_payload["title"], domain="")
        db.add(course)

    for field, value in course_payload.items():
        setattr(course, field, value)

    db.flush()

    sync_slides(db, course.id, payload["slides"])
    sync_practice_guide(db, course.id, payload["practice"])
    sync_test_items(db, course.id, payload["test_items"])
    sync_learning_path(db, user_id, course.id, payload["path"])
    sync_user_course(db, user_id, course.id, payload["user_course"])

    return course


def upsert_demo_profile(db: Session, user_id: int) -> LearnerProfile:
    answer = db.scalar(
        select(QuestionnaireAnswer)
        .where(
            QuestionnaireAnswer.user_id == user_id,
            QuestionnaireAnswer.questionnaire_version == "v1.0",
        )
        .order_by(QuestionnaireAnswer.id.desc())
    )
    if answer is None:
        answer = QuestionnaireAnswer(
            user_id=user_id,
            questionnaire_version="v1.0",
            answers=DEMO_QUESTIONNAIRE_ANSWERS,
            submitted_at=datetime.now(timezone.utc),
        )
        db.add(answer)
    else:
        answer.answers = DEMO_QUESTIONNAIRE_ANSWERS
        answer.submitted_at = datetime.now(timezone.utc)

    profile = db.scalar(
        select(LearnerProfile).where(LearnerProfile.user_id == user_id)
    )
    if profile is None:
        profile = LearnerProfile(user_id=user_id)
        db.add(profile)

    for field, value in DEMO_PROFILE.items():
        setattr(profile, field, value)
    profile.profile_source = "questionnaire"
    profile.last_diagnosis_at = datetime.now(timezone.utc)
    db.flush()
    return profile


def upsert_phase_seven_traceability(
    db: Session,
    *,
    user_id: int,
    profile_id: int,
    course: Course,
) -> None:
    goal = _upsert_phase_seven_goal(db, user_id=user_id)
    task = _upsert_phase_seven_task(db, user_id=user_id, goal=goal, course=course)
    _sync_phase_seven_slide_sources(db, course_id=course.id)
    _sync_phase_seven_agent_logs(db, task_id=task.id)
    _sync_phase_seven_review_report(db, task=task, course=course)
    _sync_phase_seven_learning_path(db, user_id=user_id, course_id=course.id)
    _sync_phase_seven_profile_log(db, user_id=user_id, profile_id=profile_id)


def _upsert_phase_seven_goal(db: Session, *, user_id: int) -> LearningGoal:
    goal = db.scalar(
        select(LearningGoal).where(
            LearningGoal.user_id == user_id,
            LearningGoal.raw_input == PHASE_SEVEN_DEMO_GOAL["raw_input"],
        )
    )
    if goal is None:
        goal = LearningGoal(
            user_id=user_id,
            raw_input=PHASE_SEVEN_DEMO_GOAL["raw_input"],
        )
        db.add(goal)

    for field, value in PHASE_SEVEN_DEMO_GOAL.items():
        setattr(goal, field, value)
    db.flush()
    return goal


def _upsert_phase_seven_task(
    db: Session,
    *,
    user_id: int,
    goal: LearningGoal,
    course: Course,
) -> GenerationTask:
    existing_tasks = db.scalars(
        select(GenerationTask)
        .where(
            GenerationTask.user_id == user_id,
            GenerationTask.result_course_id == course.id,
        )
        .order_by(GenerationTask.id)
    ).all()
    task = existing_tasks[0] if existing_tasks else None
    for extra in existing_tasks[1:]:
        db.delete(extra)

    if task is None:
        task = GenerationTask(user_id=user_id, generation_options={})
        db.add(task)

    task.learning_goal_id = goal.id
    task.status = "completed"
    task.current_stage = "decision"
    task.progress = Decimal("100.00")
    task.generation_options = {
        "phase": "phase_seven_acceptance_demo",
        "generation_mode": "full",
        "course_variant": "formal",
        "need_courseware": True,
        "need_practice_guide": True,
        "need_test_items": True,
        "need_learning_path": True,
        "need_review_report": True,
    }
    task.result_course_id = course.id
    task.error_message = None
    db.flush()
    course.generation_task_id = task.id
    return task


def _sync_phase_seven_slide_sources(db: Session, *, course_id: int) -> None:
    slides = db.scalars(
        select(CourseSlide)
        .where(CourseSlide.course_id == course_id)
        .order_by(CourseSlide.slide_no)
    ).all()
    for index, slide in enumerate(slides):
        slide.used_chunk_ids = [
            PHASE_SEVEN_KNOWLEDGE_CHUNKS[index % len(PHASE_SEVEN_KNOWLEDGE_CHUNKS)]
        ]


def _sync_phase_seven_agent_logs(db: Session, *, task_id: int) -> None:
    existing_logs = db.scalars(
        select(AgentLog).where(AgentLog.task_id == task_id)
    ).all()
    for log in existing_logs:
        db.delete(log)
    db.flush()

    now = datetime.now(timezone.utc)
    for payload in PHASE_SEVEN_AGENT_LOGS:
        db.add(
            AgentLog(
                task_id=task_id,
                agent_key=payload["agent_key"],
                agent_name=payload["agent_name"],
                status="success",
                input_data={"demo_goal": PHASE_SEVEN_DEMO_GOAL["raw_input"]},
                output_data=payload["output_data"],
                summary=payload["summary"],
                started_at=now,
                ended_at=now,
            )
        )


def _sync_phase_seven_review_report(
    db: Session,
    *,
    task: GenerationTask,
    course: Course,
) -> None:
    existing_reports = db.scalars(
        select(ReviewReport)
        .where(
            ReviewReport.course_id == course.id,
            ReviewReport.task_id == task.id,
        )
        .order_by(ReviewReport.id)
    ).all()
    report = existing_reports[0] if existing_reports else None
    for extra in existing_reports[1:]:
        db.delete(extra)

    if report is None:
        report = ReviewReport(course_id=course.id, task_id=task.id)
        db.add(report)

    report.review_status = "passed"
    report.risk_level = "low"
    report.hallucination_risk = Decimal("0.0800")
    report.knowledge_coverage = Decimal("0.8600")
    report.difficulty_match = Decimal("0.8200")
    report.summary = "演示课程已覆盖知识来源、实操验收、测评闭环与决策理由。"
    course.review_status = "passed"


def _sync_phase_seven_learning_path(
    db: Session,
    *,
    user_id: int,
    course_id: int,
) -> None:
    path = db.scalar(
        select(LearningPath).where(
            LearningPath.user_id == user_id,
            LearningPath.course_id == course_id,
        )
    )
    if path is None:
        return
    path.next_recommendation = (
        "完成 RAG 最小问答 Demo 后，先复盘检索召回与引用来源，"
        "再进入 FastAPI 部署验收；系统只更新画像与推荐，不会自动改写课程。"
    )


def _sync_phase_seven_profile_log(
    db: Session,
    *,
    user_id: int,
    profile_id: int,
) -> None:
    profile = db.get(LearnerProfile, profile_id)
    if profile is None:
        return

    for log in db.scalars(
        select(ProfileUpdateLog).where(
            ProfileUpdateLog.user_id == user_id,
            ProfileUpdateLog.update_reason == "feedback_loop:demo_acceptance",
        )
    ).all():
        db.delete(log)
    db.flush()

    before_snapshot = {
        "ability_scores": profile.ability_scores,
        "weak_points": profile.weak_points,
        "recommended_difficulty": profile.recommended_difficulty,
        "learning_preference": profile.learning_preference,
    }
    learning_preference = dict(profile.learning_preference or {})
    learning_preference["latest_demo_action"] = "completed_acceptance_flow"
    profile.learning_preference = learning_preference
    profile.profile_source = "feedback_loop"
    after_snapshot = {
        "ability_scores": profile.ability_scores,
        "weak_points": profile.weak_points,
        "recommended_difficulty": profile.recommended_difficulty,
        "learning_preference": profile.learning_preference,
        "decision_reason": "固定演示脚本完成登录、学习、测评、反馈和推荐更新闭环。",
    }
    db.add(
        ProfileUpdateLog(
            user_id=user_id,
            profile_id=profile.id,
            before_snapshot=before_snapshot,
            after_snapshot=after_snapshot,
            update_reason="feedback_loop:demo_acceptance",
        )
    )


def sync_slides(db: Session, course_id: int, slide_payloads: list[dict[str, Any]]) -> None:
    existing_slides = db.scalars(
        select(CourseSlide).where(CourseSlide.course_id == course_id)
    ).all()
    desired_slide_nos = {payload["slide_no"] for payload in slide_payloads}
    slide_by_no = {slide.slide_no: slide for slide in existing_slides}

    for slide in existing_slides:
        if slide.slide_no not in desired_slide_nos:
            db.delete(slide)

    for payload in slide_payloads:
        slide = slide_by_no.get(payload["slide_no"])
        if slide is None:
            slide = CourseSlide(course_id=course_id, slide_no=payload["slide_no"], title="")
            db.add(slide)

        for field, value in payload.items():
            setattr(slide, field, value)


def sync_practice_guide(
    db: Session,
    course_id: int,
    payload: dict[str, Any],
) -> None:
    existing_guides = db.scalars(
        select(PracticeGuide)
        .where(PracticeGuide.course_id == course_id)
        .order_by(PracticeGuide.id)
    ).all()
    guide = existing_guides[0] if existing_guides else None

    for extra in existing_guides[1:]:
        db.delete(extra)

    if guide is None:
        guide = PracticeGuide(course_id=course_id, title="", steps=[])
        db.add(guide)

    for field, value in payload.items():
        setattr(guide, field, value)


def sync_test_items(
    db: Session,
    course_id: int,
    item_payloads: list[dict[str, Any]],
) -> None:
    existing_items = db.scalars(
        select(CourseTestItem)
        .where(CourseTestItem.course_id == course_id)
        .order_by(CourseTestItem.id)
    ).all()
    desired_questions = {payload["question"] for payload in item_payloads}
    item_by_question: dict[str, CourseTestItem] = {}

    for item in existing_items:
        if item.question in item_by_question or item.question not in desired_questions:
            db.delete(item)
            continue
        item_by_question[item.question] = item

    for payload in item_payloads:
        item = item_by_question.get(payload["question"])
        if item is None:
            item = CourseTestItem(
                course_id=course_id,
                question_type=payload["question_type"],
                question=payload["question"],
            )
            db.add(item)

        for field, value in payload.items():
            setattr(item, field, value)


def sync_learning_path(
    db: Session,
    user_id: int,
    course_id: int,
    payload: dict[str, Any],
) -> None:
    existing_paths = db.scalars(
        select(LearningPath)
        .where(
            LearningPath.user_id == user_id,
            LearningPath.course_id == course_id,
        )
        .order_by(LearningPath.id)
    ).all()
    path = existing_paths[0] if existing_paths else None

    for extra in existing_paths[1:]:
        db.delete(extra)

    if path is None:
        path = LearningPath(user_id=user_id, course_id=course_id, path_nodes=[])
        db.add(path)

    for field, value in payload.items():
        setattr(path, field, value)


def sync_user_course(
    db: Session,
    user_id: int,
    course_id: int,
    payload: dict[str, Any],
) -> None:
    user_course = db.scalar(
        select(UserCourse).where(
            UserCourse.user_id == user_id,
            UserCourse.course_id == course_id,
        )
    )
    if user_course is None:
        user_course = UserCourse(user_id=user_id, course_id=course_id)
        db.add(user_course)

    user_course.status = payload["status"]
    user_course.progress = payload["progress"]
    user_course.current_slide_no = payload["current_slide_no"]
    user_course.last_study_at = (
        datetime.now(timezone.utc) if payload["status"] != "saved" else None
    )


def sync_learning_records(
    db: Session,
    user_id: int,
    courses: list[Course],
) -> None:
    now = datetime.now(timezone.utc)
    for course in courses:
        user_course = db.scalar(
            select(UserCourse).where(
                UserCourse.user_id == user_id,
                UserCourse.course_id == course.id,
            )
        )
        if user_course is None:
            continue

        record = db.scalar(
            select(LearningRecord)
            .where(
                LearningRecord.user_id == user_id,
                LearningRecord.course_id == course.id,
            )
            .order_by(LearningRecord.id.desc())
        )
        if record is None:
            record = LearningRecord(user_id=user_id, course_id=course.id)
            db.add(record)

        progress = user_course.progress or Decimal("0.00")
        is_completed = user_course.status == "completed" or progress >= Decimal("100")
        is_learning = user_course.status == "learning" or progress > Decimal("0")

        if is_completed:
            completion_status = "completed"
            learning_time_seconds = 7200
            test_score = Decimal("92.00")
        elif is_learning:
            completion_status = "learning"
            learning_time_seconds = 3600
            test_score = Decimal("78.00")
        else:
            completion_status = "not_started"
            learning_time_seconds = 0
            test_score = None

        record.learning_time_seconds = learning_time_seconds
        record.completion_status = completion_status
        record.progress = progress
        record.current_slide_no = user_course.current_slide_no
        record.test_score = test_score
        record.weak_points = _demo_weak_points(course)
        record.completed_at = now if is_completed else None
        record.updated_at = now


def _demo_weak_points(course: Course) -> list[str]:
    topic = course.topic or course.title
    if "RAG" in topic:
        return ["向量检索", "召回评估"]
    if "Vue" in topic:
        return ["接口字段映射", "状态同步"]
    if "学习记录" in topic:
        return ["记录聚合", "薄弱点归因"]
    return ["实践迁移"]


if __name__ == "__main__":
    main()
